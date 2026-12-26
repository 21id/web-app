"""Changes administrators make to a student, and the bot's campaign switch."""

from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Query, Request
from pydantic import AwareDatetime, Field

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
from .apps import CONSENTS
from .developers import Problem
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
    member = "members." + uid
    state.db.web_devices.update_many(
        {member: {"$regex": "^(passkey|id_card):"}}, {"$unset": {member: ""}}
    )
    state.db.web_devices.delete_many({"members": {}})
    done(state, actor, user, "student.factors.remove", reason, "passkey", "id_card")


@router.post("/students/{key}/face/remove", status_code=204)
def remove_face(key: str, payload: Reason, request: Request):
    state, actor, user = target(request, key, destructive=True)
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


class Search(Input):
    reason: str = Field(min_length=4, max_length=240)
    hidden: bool


@router.patch("/students/{key}/search", status_code=204)
def hide_from_search(key: str, payload: Search, request: Request):
    state, actor, user = target(request, key)
    state.db.user.update_one(
        {"_id": user["_id"]},
        {"$set": {"search_hidden": True}}
        if payload.hidden
        else {"$unset": {"search_hidden": ""}},
    )
    done(
        state,
        actor,
        user,
        "student.search.update",
        payload.reason,
        hidden=payload.hidden,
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


# The "search is on" notice campaign the bot sends (/search_notice).

ELIGIBLE = {
    "is_verified": True,
    "telegram_id": {"$type": "number"},
    "search_notice_sent_at": None,
    "search_enabled_at": None,
    "search_notice_claimed_at": None,
    "bot_blocked_at": None,
}


def campaign(db):
    row = db.bot_campaigns.find_one({"_id": "search_notice"})
    return {
        "status": row["status"] if row else "not_started",
        "sent": db.user.count_documents({"search_notice_sent_at": {"$ne": None}}),
        "pending": db.user.count_documents(ELIGIBLE),
        "blocked": db.user.count_documents(
            {
                "is_verified": True,
                "search_notice_sent_at": None,
                "bot_blocked_at": {"$ne": None},
            }
        ),
        "unconfirmed": db.user.count_documents(
            {"search_notice_claimed_at": {"$ne": None}}
        ),
    }


@router.get("/search-notice")
def search_notice(request: Request):
    state, _ = operator(request)
    return campaign(state.db)


class Switch(Input):
    action: Literal["start", "stop"]


@router.post("/search-notice")
def switch_search_notice(payload: Switch, request: Request):
    state, actor = operator(request)
    db = state.db
    if payload.action == "start":
        sessions.require_recent(request)
        db.user.update_many(
            {"search_notice_error": "rejected"},
            {"$unset": {"search_notice_claimed_at": "", "search_notice_error": ""}},
        )
        db.bot_campaigns.update_one(
            {"_id": "search_notice"},
            {"$set": {"status": "running", "started_at": now(), "started_by": actor}},
            upsert=True,
        )
    else:
        db.bot_campaigns.update_one(
            {"_id": "search_notice", "status": "running"},
            {"$set": {"status": "stopped"}},
        )
    audit(state, actor, "search_notice." + payload.action, "search_notice")
    return campaign(db)
