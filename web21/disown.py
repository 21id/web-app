"""Undo what a sign-in did after the student said in the bot "This was not me".

The bot queues the job and removes portal sessions at once; this takes back the rest.
A `full` job comes from the student's own Telegram: what appeared since that sign-in is
removed, and every session and all access to apps and the command line end. Any other
job takes back only what that one session added. A job that fails is tried again until
it is done, and the bot reports only a finished one. Every step can safely run twice.
"""

import asyncio
import logging
from datetime import timedelta

from . import account_deletion, face
from .app_logins import forget_everywhere
from .sessions import end_all, now

log = logging.getLogger(__name__)
# Seconds between looks for a new job, and the longest wait before trying again.
PAUSE = 5
LONGEST_WAIT = 600


async def indexes(db):
    db.web_signin_revocations.create_index([("status", 1), ("next_attempt_at", 1)])


def undo(state, job):
    db = state.db
    uid, since, full = job["subject"], job["since"], job["full"]

    def done(code):
        # Stored at once, so a later retry still reports it.
        db.web_signin_revocations.update_one(
            {"_id": job["_id"]}, {"$addToSet": {"changes": code}}
        )

    user = db.user.find_one({"_id": uid})
    if not user or db.account_deletions.find_one(
        {"subject": uid, "status": {"$ne": "scheduled"}}, {"_id": 1}
    ):
        # Erased or being erased: never say that things were put back.
        done("deletion_started")
        return
    # What this session is on record as having done.
    here = {"actor_id": uid, "at": {"$gte": since}}
    if not full:
        here["device_id"] = job["session"]

    def recorded(action):
        return db.security_events.find_one({**here, "action": action}, {"_id": 1})

    # Connected during that sign-in; an account that already had Telegram keeps it.
    if (
        job["had_telegram"] is None
        and user.get("telegram_id") is not None
        and (full or recorded("auth.recovery.telegram_link"))
    ):
        db.user.update_one(
            {"_id": uid},
            {"$unset": {"telegram_id": "", "telegram_username": ""}},
        )
        done("telegram")
    added = {"subject": str(uid), "created_at": {"$gte": since}}
    if not full:
        added["portal_session"] = job["session"]
    if passkeys := [row["_id"] for row in db.auth_passkeys.find(added, {"_id": 1})]:
        if db.auth_passkeys.update_many(
            {"_id": {"$in": passkeys}, "revoked_at": None},
            {"$set": {"revoked_at": now()}},
        ).modified_count:
            done("passkey")
        # Sessions opened with such a key go with it.
        member = "members." + str(uid)
        db.web_devices.update_many(
            {member: {"$in": ["passkey:" + key for key in passkeys]}},
            {"$unset": {member: ""}},
        )
    if db.web_profiles.find_one({"_id": uid, "face_consent_at": {"$gte": since}}) and (
        full or recorded("face.enroll")
    ):
        face.revoke(db, user)
        done("face")
    keys = [
        event["meta"]["key_id"]
        for event in db.security_events.find({**here, "action": "app.key.create"})
    ]
    if db.app_api_keys.update_many(
        {"_id": {"$in": keys}, "revoked_at": None}, {"$set": {"revoked_at": now()}}
    ).modified_count:
        done("keys")
    if full:
        for code in account_deletion.undo_since(state, uid, since):
            done(code)
        # Last, so that whatever was made with a removed credential ends too.
        end_all(state, user, apps=True)
        done("sessions")
        return
    if recorded("account.deletion.request") or recorded("app.handover.offer"):
        for code in account_deletion.undo_since(
            state, uid, since, session=job["session"]
        ):
            done(code)
    forget_everywhere(state, user)
    member = "members." + str(uid)
    db.web_devices.update_one({"_id": job["session"]}, {"$unset": {member: ""}})
    db.web_devices.delete_many({"members": {}})


def run_due(state):
    rows = state.db.web_signin_revocations
    while job := rows.find_one_and_update(
        {"status": "pending", "next_attempt_at": {"$lte": now()}},
        {"$set": {"next_attempt_at": now() + timedelta(seconds=LONGEST_WAIT)}},
    ):
        try:
            undo(state, job)
        except Exception:
            log.exception("A sign-in was not undone yet")
            wait = min(PAUSE * 2 ** job["attempts"], LONGEST_WAIT)
            rows.update_one(
                {"_id": job["_id"]},
                {
                    "$set": {"next_attempt_at": now() + timedelta(seconds=wait)},
                    "$inc": {"attempts": 1},
                },
            )
        else:
            rows.update_one(
                {"_id": job["_id"]},
                {"$set": {"status": "done", "next_attempt_at": now()}},
            )


async def loop(state, stopped):
    while not stopped.is_set():
        try:
            await asyncio.to_thread(run_due, state)
        except Exception:
            log.exception("Undoing sign-ins failed")
        try:
            await asyncio.wait_for(stopped.wait(), timeout=PAUSE)
        except TimeoutError:
            pass
