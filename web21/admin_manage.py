"""Changes administrators make to a student, and the bot's campaign switch."""

import json
import re
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Query, Request
from pydantic import AwareDatetime, Field
from redis.exceptions import RedisError

from . import face, mini_apps, sessions
from .admin_students import student
from .administration import (
    Input,
    Reason,
    audit,
    global_role,
    operator,
    problem,
)
from .app_logins import forget_everywhere
from .apps import CONSENTS
from .cards import is_staff, not_a_student
from .developers import Problem
from .onboarding import busy, limited
from .sessions import now

router = APIRouter(prefix="/api/admin")
Why = Query(min_length=4, max_length=240)


def target(request, key, *, destructive=False):
    """(state, actor, student) for a change; administrator accounts are refused."""
    state, actor = operator(request)
    user = student(state.db, key)
    if global_role(state, user["_id"]):
        raise problem(
            403,
            "administrator_account",
            "Manage administrator identities through deployment settings",
        )
    if destructive:
        sessions.require_recent(request)
    return state, actor, user


def tell(db, uid, *changes):
    """The bot tells the student what an administrator changed."""
    db.web_delivery_outbox.insert_one(
        {
            "_id": str(uuid4()),
            "kind": "admin_change",
            "subject": uid,
            "changes": list(changes),
            "status": "pending",
            "created_at": now(),
        }
    )


def done(state, actor, user, action, reason, *notify, **details):
    uid = user["_id"]
    audit(state, actor, action, uid, subject=uid, reason=reason, **details)
    if notify:
        tell(state.db, uid, *notify)


@router.delete("/students/{key}/sessions/{session_id}", status_code=204)
def end_session(key: str, session_id: str, request: Request, reason: str = Why):
    state, actor, user = target(request, key, destructive=True)
    member = "members." + str(user["_id"])
    devices = state.db.web_devices
    if devices.find_one({"_id": session_id, member: {"$exists": True}}, {"_id": 1}):
        forget_everywhere(state, user)
    if not devices.update_one(
        {"_id": session_id, member: {"$exists": True}}, {"$unset": {member: ""}}
    ).modified_count:
        raise Problem(404, "session_not_found", "Session not found")
    devices.delete_one({"_id": session_id, "members": {}})
    done(state, actor, user, "student.session.end", reason, "sessions")


@router.post("/students/{key}/sessions/end-all", status_code=204)
def end_sessions(key: str, payload: Reason, request: Request):
    state, actor, user = target(request, key, destructive=True)
    sessions.end_all(state, user)
    done(state, actor, user, "student.sessions.end_all", payload.reason, "sessions")


@router.delete("/students/{key}/passkeys/{passkey_id}", status_code=204)
def remove_passkey(key: str, passkey_id: str, request: Request, reason: str = Why):
    state, actor, user = target(request, key, destructive=True)
    db = state.db
    uid = str(user["_id"])
    if not db.auth_passkeys.find_one(
        {"_id": passkey_id, "subject": uid, "revoked_at": None}, {"_id": 1}
    ):
        raise Problem(404, "passkey_not_found", "Passkey not found")
    from .hardware import call

    call(
        state,
        "passkey/revoke",
        origin=request,
        actor=actor,
        subject=uid,
        id=passkey_id,
    )
    forget_everywhere(state, user)
    db.web_devices.update_many(
        {"members." + uid: "passkey:" + passkey_id}, {"$unset": {"members." + uid: ""}}
    )
    db.web_devices.delete_many({"members": {}})
    done(state, actor, user, "student.passkey.remove", reason, "passkey")


@router.delete("/students/{key}/factors", status_code=204)
def remove_factors(key: str, request: Request, reason: str = Why):
    """Every passkey and ID card at once: auth-api cannot revoke a single card."""
    state, actor, user = target(request, key, destructive=True)
    uid = str(user["_id"])
    from .hardware import call

    call(state, "factors/revoke", origin=request, actor=actor, subject=uid)
    forget_everywhere(state, user)
    member = "members." + uid
    state.db.web_devices.update_many(
        {member: {"$regex": "^(passkey|id_card):"}}, {"$unset": {member: ""}}
    )
    state.db.web_devices.delete_many({"members": {}})
    done(state, actor, user, "student.factors.remove", reason, "passkey", "id_card")


@router.post("/students/{key}/face/remove", status_code=204)
def remove_face(key: str, payload: Reason, request: Request):
    state, actor, user = target(request, key, destructive=True)
    forget_everywhere(state, user)
    face.revoke(state.db, user)
    done(state, actor, user, "student.face.remove", payload.reason, "face")


@router.delete("/students/{key}/grants/{client}", status_code=204)
def revoke_grant(key: str, client: str, request: Request, reason: str = Why):
    state, actor, user = target(request, key, destructive=True)
    uid = user["_id"]
    try:
        response = state.hydra.delete(
            CONSENTS, params={"subject": str(uid), "client": client}
        )
        if not response.is_success and response.status_code != 404:
            response.raise_for_status()
    except httpx.HTTPError:
        raise Problem(502, "oauth_unavailable", "Cannot revoke OAuth access") from None
    state.db.web_disconnected.replace_one(
        {"_id": f"{uid}:{client}"}, {"at": now()}, upsert=True
    )
    mini_apps.disconnect(state.db, uid, client)
    done(state, actor, user, "student.grant.revoke", reason, client_id=client)


@router.delete("/students/{key}/mini-consents/{app_id}", status_code=204)
def revoke_consent(key: str, app_id: UUID, request: Request, reason: str = Why):
    state, actor, user = target(request, key, destructive=True)
    if not mini_apps.disconnect(state.db, user["_id"], str(app_id)):
        raise Problem(404, "consent_not_found", "Consent not found")
    done(state, actor, user, "student.consent.revoke", reason, app_id=str(app_id))


class ProfileChange(Input):
    reason: str = Field(min_length=4, max_length=240)
    name: str | None = Field(None, max_length=80)
    surname: str | None = Field(None, max_length=80)
    phone_number: str | None = Field(None, pattern=r"^(?:\+?[0-9 ()-]{5,25})?$")
    language: Literal["en", "ru", "uz", "uz_new", "tg"] | None = None


@router.patch("/students/{key}/profile", status_code=204)
def edit_profile(key: str, payload: ProfileChange, request: Request):
    """Campus, wave and parallel change only through 'Update from platform'."""
    state, actor, user = target(request, key)
    values = payload.model_dump(exclude={"reason"}, exclude_none=True)
    if not values:
        raise problem(422, "nothing_to_change", "Nothing to change")
    language = values.pop("language", None)
    if language:
        state.db.user.update_one({"_id": user["_id"]}, {"$set": {"language": language}})
    if values:
        state.db.web_profiles.update_one(
            {"_id": user["_id"]}, {"$set": values}, upsert=True
        )
    fields = sorted([*values, *(["language"] if language else [])])
    changed = ["phone" if f == "phone_number" else f for f in fields]
    done(
        state,
        actor,
        user,
        "student.profile.update",
        payload.reason,
        *changed,
        fields=fields,
    )


@router.delete("/students/{key}/photo", status_code=204)
def remove_photo(key: str, request: Request, reason: str = Why):
    state, actor, user = target(request, key, destructive=True)
    old = state.db.web_profiles.find_one_and_update(
        {"_id": user["_id"], "photo": {"$exists": True}}, {"$unset": {"photo": ""}}
    )
    if not old:
        raise Problem(404, "photo_not_found", "No photo")
    state.s3.delete_object(Bucket=state.settings.s3_bucket, Key=old["photo"])
    done(state, actor, user, "student.photo.remove", reason, "photo")


class Sharing(Input):
    reason: str = Field(min_length=4, max_length=240)
    telegram: Literal["nobody"] | None = None
    phone: Literal["nobody"] | None = None
    other: Literal["nobody"] | None = None


@router.patch("/students/{key}/sharing", status_code=204)
def restrict_sharing(key: str, payload: Sharing, request: Request):
    """Only towards more privacy: the type admits nothing but "nobody"."""
    state, actor, user = target(request, key)
    values = payload.model_dump(exclude={"reason"}, exclude_none=True)
    if not values:
        raise problem(422, "nothing_to_change", "Nothing to change")
    state.db.web_profiles.update_one(
        {"_id": user["_id"]},
        {"$set": {"contact_sharing." + k: v for k, v in values.items()}},
        upsert=True,
    )
    done(
        state,
        actor,
        user,
        "student.sharing.restrict",
        payload.reason,
        fields=sorted(values),
    )


class Pause(Input):
    reason: str = Field(min_length=4, max_length=240)
    direction: Literal["send", "receive"]
    # None clears the pause.
    until: AwareDatetime | None


@router.put("/students/{key}/notification-pause", status_code=204)
def pause(key: str, payload: Pause, request: Request):
    state, actor, user = target(request, key)
    field = f"notification_{payload.direction}_paused_until"
    until: datetime | None = payload.until
    if until and until <= now():
        raise problem(422, "invalid_date", "Choose a date in the future")
    state.db.user.update_one({"_id": user["_id"]}, {"$set": {field: until}})
    done(
        state,
        actor,
        user,
        "student.notifications." + ("pause" if until else "resume"),
        payload.reason,
        direction=payload.direction,
        until=until,
    )


@router.post("/students/{key}/adm", status_code=204)
def adm_number(key: str, payload: Reason, request: Request):
    """The card numbering flag of `web21.manage adm`."""
    state, actor, user = target(request, key)
    db = state.db
    if is_staff(user):
        raise not_a_student()
    if not user.get("is_verified") or db.web_cards.find_one({"_id": user["_id"]}):
        raise problem(409, "card_issued", "Only a student without a card")
    db.web_adm.update_one({"_id": user["_id"]}, {"$set": {"adm": True}}, upsert=True)
    done(state, actor, user, "student.adm", payload.reason)


class Note(Input):
    text: str = Field(min_length=1, max_length=1000)


@router.post("/students/{key}/notes", status_code=201)
def add_note(key: str, payload: Note, request: Request):
    """Admin-only; administrators may carry notes too."""
    state, actor = operator(request)
    uid = student(state.db, key)["_id"]
    note_id = str(uuid4())
    state.db.admin_notes.insert_one(
        {
            "_id": note_id,
            "subject": uid,
            "text": payload.text,
            "author": actor,
            "at": now(),
        }
    )
    # The text stays out of the history the student sees.
    audit(state, actor, "student.note.add", uid, subject=uid)
    return {"id": note_id}


# Invitation letters and sign-in codes. The bot sends letters; the web queues.

RESEND_SECONDS = 60


def private(request, key, *, disclosing=False):
    """(state, actor, student) for invitation data. What could sign somebody in
    is never shown for another administrator."""
    state, actor = operator(request)
    sessions.require_recent(request)
    user = student(state.db, key)
    if disclosing and user["_id"] != actor and global_role(state, user["_id"]):
        raise problem(
            403,
            "administrator_account",
            "Manage administrator identities through deployment settings",
        )
    return state, actor, user


def mail_of(user):
    owner = [{"user_id": user["_id"]}]
    if user.get("nickname"):
        owner.append({"nickname": user["nickname"]})
    return {"kind": "invitation", "$or": owner}


def unwritten(db, uid, letters):
    """Resends the bot has no letter for: still waiting, or failed before writing."""
    written = {r["request_id"] for r in letters if r.get("request_id")}
    requests = (
        db.invitation_requests.find(
            {"user_id": uid, "status": {"$in": ["queued", "sending", "failed"]}}
        )
        .sort("created_at", -1)
        .limit(50)
    )
    return [
        {
            "id": r["_id"],
            "has_letter": False,
            "subject": "21ID Invitation",
            "status": "failed" if r["status"] == "failed" else "queued",
            "error_code": r.get("error_code"),
            "created_at": r["created_at"],
            "sent_at": None,
        }
        for r in requests
        if r["_id"] not in written
    ]


@router.get("/students/{key}/invitation")
def invitation(key: str, request: Request):
    state, actor, user = private(request, key)
    rows = list(
        state.db.mail_messages.find(mail_of(user)).sort("created_at", -1).limit(50)
    )
    result: dict = {"status": "none"}
    if user.get("is_verified"):
        joined = any(v.get("method") == "invite" for v in user.get("verifications", []))
        if joined or rows:
            result["status"] = "accepted"
    elif user.get("invite_otp"):
        expires = user.get("invite_expires_at")
        result["status"] = "expired" if expires and expires <= now() else "active"
        if expires:
            result["expires_at"] = expires
    if inviter := next((r["inviter"] for r in rows if r.get("inviter")), None):
        result["inviter"] = inviter
    result["messages"] = [
        {
            "id": r["_id"],
            "has_letter": bool(r.get("html")),
            **{
                k: r.get(k)
                for k in (
                    "subject",
                    "status",
                    "error_code",
                    "created_at",
                    "sent_at",
                )
            },
        }
        for r in rows
    ]
    result["messages"] += unwritten(state.db, user["_id"], rows)
    result["messages"].sort(key=lambda m: m["created_at"], reverse=True)
    audit(state, actor, "student.invitation.view", user["_id"], subject=user["_id"])
    return result


@router.get("/students/{key}/invitation/letters/{message_id}")
def invitation_letter(key: str, message_id: str, request: Request):
    state, actor, user = private(request, key, disclosing=True)
    row = state.db.mail_messages.find_one({"_id": message_id, **mail_of(user)})
    if not row or not row.get("html"):
        raise problem(404, "letter_not_found", "Letter not found.")
    uid = user["_id"]
    audit(
        state,
        actor,
        "student.invitation.letter",
        uid,
        subject=uid,
        letter=message_id,
    )
    return {"subject": row.get("subject", ""), "html": row["html"]}


@router.post("/students/{key}/invitation/resend", status_code=202)
def resend_invitation(key: str, request: Request):
    state, actor, user = private(request, key)
    db = state.db
    uid = user["_id"]
    # Staff get a link from staff.py; the letter would go to a school address.
    if is_staff(user):
        raise not_a_student()
    if user.get("is_verified"):
        raise problem(409, "already_registered", "This student is already registered.")
    if db.invitation_requests.find_one(
        {
            "user_id": uid,
            "created_at": {"$gt": now() - timedelta(seconds=RESEND_SECONDS)},
        },
        {"_id": 1},
    ):
        raise busy(RESEND_SECONDS)
    # Two clicks at once both pass the check above.
    limited(state, f"invitation-resend:{uid}", RESEND_SECONDS)
    request_id = str(uuid4())
    db.invitation_requests.insert_one(
        {
            "_id": request_id,
            "user_id": uid,
            "nickname": user.get("nickname", ""),
            "requested_by": actor,
            "status": "queued",
            "created_at": now(),
        }
    )
    audit(state, actor, "student.invitation.resend", uid, subject=uid)
    return {"id": request_id, "status": "queued"}


def readable_codes(redis, user):
    """Codes the bot keeps in Redis, found by the subjects it files them under."""
    nickname = re.sub(r"([*?\[\]\\])", r"\\\1", user.get("nickname") or "")
    patterns = [("migration", f"verif:migration_otp:{user['_id']}:*")]
    if nickname:
        patterns += [
            ("registration", f"verif:email_otp:registration:*:{nickname}"),
            ("mass_invite", f"verif:email_otp:mi:*:{nickname}"),
        ]
    items = []
    for purpose, pattern in patterns:
        for name in redis.scan_iter(match=pattern, count=1000):
            raw, left = redis.get(name), redis.pttl(name)
            if not raw or left <= 0:
                continue
            items.append(
                {
                    "purpose": purpose,
                    "code": json.loads(raw)["challenge"]["code"],
                    "expires_at": now() + timedelta(milliseconds=left),
                }
            )
    return items


def hashed_codes(db, user):
    """Pending website and single sign-on codes: only their hashes are stored."""
    live = {"expires_at": {"$gt": now()}}
    found = [
        (
            "website_sign_in",
            db.web_logins.find(
                {
                    **live,
                    "nickname": user.get("nickname"),
                    "method": "email",
                    "state": "new",
                    "mac": {"$exists": True},
                },
                {"expires_at": 1},
            ),
        ),
        (
            "sso_sign_in",
            db.auth_attempt.find(
                {
                    **live,
                    "user_id": str(user["_id"]),
                    "method": {"$in": ["otp_telegram", "otp_email"]},
                    "status": "pending",
                },
                {"expires_at": 1},
            ),
        ),
    ]
    return [
        {"purpose": purpose, "expires_at": row["expires_at"], "hashed": True}
        for purpose, rows in found
        for row in rows
    ]


@router.post("/students/{key}/otp-codes/view")
def view_codes(key: str, request: Request):
    """A POST because showing a code is an audited disclosure."""
    state, actor, user = private(request, key, disclosing=True)
    try:
        items = readable_codes(state.redis, user)
    except RedisError:
        raise problem(
            503, "codes_unavailable", "Codes are unavailable. Try again in a moment."
        ) from None
    items += hashed_codes(state.db, user)
    uid = user["_id"]
    audit(
        state,
        actor,
        "student.otp.view",
        uid,
        subject=uid,
        purposes=sorted({item["purpose"] for item in items}),
    )
    return {"items": items}
