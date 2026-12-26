"""Student profiles, peer actions, contact sharing and blocks."""

from datetime import timedelta
from typing import Annotated, Literal
from uuid import uuid4

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from pymongo.errors import DuplicateKeyError
from redis.exceptions import RedisError

from . import security_events
from .delegated_messages import paused
from .directory import published_name, searchable, student, throttle, tribes_of
from .public_profile import Module, get_settings
from .sessions import current, now

router = APIRouter(prefix="/api")
DEFAULT_SHARING = {"telegram": "students", "phone": "nobody", "other": "nobody"}
DAILY_ACTIONS = 20
DAY = timedelta(days=1)
MAX_BLOCKS = 500
Audience = Literal["students", "nobody"]
Nickname = Annotated[str, Field(pattern=r"^[a-zA-Z]{1,8}$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class OtherContact(Input):
    label: Annotated[str, StringConstraints(min_length=1, max_length=40)]
    value: Annotated[str, StringConstraints(min_length=1, max_length=120)]


class Sharing(Input):
    telegram: Audience | None = None
    phone: Audience | None = None
    other: Audience | None = None


class ContactsChange(Input):
    phone: str | None = Field(None, pattern=r"^(?:\+?[0-9 ()-]{5,25})?$")
    other: list[OtherContact] | None = Field(None, max_length=5)
    sharing: Sharing | None = None


class SharingView(BaseModel):
    telegram: Audience
    phone: Audience
    other: Audience


class Contacts(BaseModel):
    telegram: str | None
    phone: str | None
    other: list[OtherContact]
    sharing: SharingView


class VisibleContacts(BaseModel):
    telegram: str | None = None
    phone: str | None = None
    other: list[OtherContact] = []


class Profile(BaseModel):
    nickname: str
    name: str | None
    photo_url: str | None
    campus: str | None
    wave: str | None
    parallel: str | None
    tribe: str | None
    contacts: VisibleContacts
    profile_modules: list[Module]
    can_notify: bool
    can_request_contact: bool


class Action(Input):
    kind: Literal["notify", "request_contact", "share_contact"]
    community_id: str | None = Field(None, min_length=1, max_length=120)


class ActionResult(BaseModel):
    id: str
    status: str


class NewBlock(Input):
    nickname: Nickname | None = None
    app_id: str | None = Field(None, min_length=1, max_length=120)

    @model_validator(mode="after")
    def one_target(self):
        if bool(self.nickname) == bool(self.app_id):
            raise ValueError("Choose a student or an application")
        return self


class Block(BaseModel):
    id: str
    kind: Literal["user", "app"]
    blocked_id: str
    name: str
    created_at: str
    # Sandbox grants carry this id instead of blocked_id.
    test_client_id: str | None = None


def problem(status, code, message):
    return HTTPException(status, {"code": code, "message": message})


def contacts(db, user):
    """The owner's own contacts and who may see each of them."""
    profile = db.web_profiles.find_one({"_id": user["_id"]}) or {}
    saved = profile.get("contacts") or {}
    return {
        "telegram": user.get("telegram_username") or None,
        # web_profiles.phone_number is the single phone source.
        "phone": profile.get("phone_number", user.get("phone_number")) or None,
        "other": saved.get("other") or [],
        "sharing": DEFAULT_SHARING | (profile.get("contact_sharing") or {}),
    }


def visible_contacts(db, user):
    own = contacts(db, user)
    return {
        key: own[key]
        for key, audience in own["sharing"].items()
        if audience == "students"
    }


def blocked(db, owner, sender):
    return bool(
        db.user_blocks.find_one(
            {"user_id": owner, "blocked_kind": "user", "blocked_id": sender},
            {"_id": 1},
        )
    )


def reachable(user):
    """The bot can only deliver to a linked account that has not blocked it."""
    return bool(user.get("telegram_id")) and not user.get("bot_blocked_at")


def find_student(db, nickname, viewer=None):
    """A searchable student, or one who recently asked the viewer for their contacts."""
    user = db.user.find_one({"nickname": nickname.lower(), "is_verified": True})
    if user and (
        db.user.find_one({"_id": user["_id"], **searchable()}, {"_id": 1})
        or viewer
        and db.peer_actions.find_one(
            {
                "from_user_id": user["_id"],
                "to_user_id": viewer,
                "kind": "request_contact",
                "status": "done",
                "created_at": {"$gt": now() - timedelta(days=7)},
            },
            {"_id": 1},
        )
    ):
        return user
    raise problem(404, "student_not_found", "Student not found")


@router.get("/students/{nickname}", response_model=Profile)
def profile(nickname: str, request: Request):
    viewer = current(request)[2]["_id"]
    state = request.app.state
    db = state.db
    throttle(state, f"student:{viewer}", 1)
    user = find_student(db, nickname, viewer=viewer)
    uid = user["_id"]
    hidden = blocked(db, uid, viewer)
    open_to_actions = (
        uid != viewer
        and not hidden
        and not blocked(db, viewer, uid)
        and reachable(user)
    )
    settings = get_settings(db, uid)
    stored = db.web_profiles.find_one({"_id": uid}, {"photo": 1}) or {}
    return {
        **student(state, user, tribes_of(db, [user]).get(uid), stored.get("photo")),
        "name": published_name(db, user),
        "contacts": {} if hidden else visible_contacts(db, user),
        "profile_modules": settings.modules if settings.enabled else [],
        "can_notify": open_to_actions,
        "can_request_contact": open_to_actions,
    }


def record_within_limit(state, row):
    """Store an action unless the daily limit is used up.

    The slot is reserved before counting, under the key the bot uses, so web and
    bot requests at the same moment cannot share the last one.
    """
    db = state.db
    uid = row["from_user_id"]
    quota = f"rl:peer-quota:{uid}"
    try:
        with state.redis.pipeline() as pipe:
            reserved, _ = pipe.incr(quota).expire(quota, 60).execute()
    except RedisError:
        raise problem(503, "unavailable", "Try again in a moment.") from None
    try:
        recent = {"from_user_id": uid, "created_at": {"$gt": now() - DAY}}
        repeat = {**recent, "to_user_id": row["to_user_id"], "kind": row["kind"]}
        if db.peer_actions.count_documents(
            recent
        ) + reserved > DAILY_ACTIONS or db.peer_actions.find_one(repeat, {"_id": 1}):
            raise problem(
                429, "limit_reached", "Daily limit reached. Try again tomorrow."
            )
        db.peer_actions.insert_one(row)
    finally:
        state.redis.decr(quota)


@router.post(
    "/students/{nickname}/actions", status_code=202, response_model=ActionResult
)
def act(nickname: str, payload: Action, request: Request):
    sender = current(request)[2]
    uid = sender["_id"]
    state = request.app.state
    db = state.db
    share = payload.kind == "share_contact"
    target = find_student(db, nickname, viewer=uid if share else None)
    other = target["_id"]
    if other == uid:
        raise problem(422, "self_action", "You can't do this to yourself.")
    if paused(db, uid, None):
        raise problem(
            403,
            "sender_paused",
            "Your messages are paused while an admin checks reports.",
        )
    if blocked(db, other, uid) or blocked(db, uid, other) or not reachable(target):
        raise problem(
            403, "action_unavailable", "This action isn't available for this student."
        )
    if share:
        own = contacts(db, sender)
        if not (own["telegram"] or own["phone"] or own["other"]):
            raise problem(409, "nothing_to_share", "Add a contact first.")
    if payload.community_id and not db.community_membership.find_one(
        {"community_id": payload.community_id, "user_id": uid, "is_current": True}
    ):
        raise problem(422, "not_member", "You're not in this community.")
    throttle(state, f"peer-action:{uid}", 2)
    row = {
        "_id": str(uuid4()),
        "kind": payload.kind,
        "from_user_id": uid,
        "to_user_id": other,
        "community_id": payload.community_id,
        "status": "pending",
        "created_at": now(),
        "finished_at": None,
        "error_code": None,
    }
    record_within_limit(state, row)
    security_events.write(
        db,
        action="message.send",
        actor_id=uid,
        subject_id=other,
        request=request,
        meta={"kind": payload.kind},
    )
    return {"id": row["_id"], "status": row["status"]}


@router.get("/me/contacts", response_model=Contacts)
def my_contacts(request: Request):
    user = current(request)[2]
    return contacts(request.app.state.db, user)


@router.patch("/me/contacts", response_model=Contacts)
def change_contacts(payload: ContactsChange, request: Request):
    user = current(request)[2]
    uid = user["_id"]
    db = request.app.state.db
    values = {}
    if "phone" in payload.model_fields_set:
        values["phone_number"] = payload.phone or ""
    if payload.other is not None:
        values["contacts.other"] = [item.model_dump() for item in payload.other]
    if payload.sharing is not None:
        for key, audience in payload.sharing.model_dump(exclude_none=True).items():
            values["contact_sharing." + key] = audience
    if values:
        db.web_profiles.update_one({"_id": uid}, {"$set": values}, upsert=True)
        security_events.write(
            db,
            action="profile.contacts.update",
            actor_id=uid,
            subject_id=uid,
            request=request,
        )
    return contacts(db, user)


def block_view(db, row):
    target = row["blocked_id"]
    if row["blocked_kind"] == "user":
        found = db.user.find_one({"_id": target}, {"nickname": 1})
        name = (found or {}).get("nickname")
    else:
        found = db.web_apps.find_one({"_id": target}, {"name": 1, "test_client_id": 1})
        name = (found or {}).get("name")
    return {
        "id": str(row["_id"]),
        "kind": row["blocked_kind"],
        "blocked_id": str(target),
        "name": name or str(target),
        # MongoDB keeps milliseconds; a fresh row must read like a stored one.
        "created_at": row["created_at"].isoformat(timespec="milliseconds"),
        "test_client_id": (found or {}).get("test_client_id"),
    }


@router.get("/me/blocks")
def blocks(request: Request) -> dict[str, list[Block]]:
    uid = current(request)[2]["_id"]
    db = request.app.state.db
    rows = db.user_blocks.find({"user_id": uid}).sort("created_at", -1)
    return {"items": [block_view(db, row) for row in rows.limit(MAX_BLOCKS)]}


@router.post("/me/blocks", status_code=201, response_model=Block)
def block(payload: NewBlock, request: Request):
    uid = current(request)[2]["_id"]
    db = request.app.state.db
    if payload.nickname:
        kind = "user"
        found = db.user.find_one(
            {"nickname": payload.nickname.lower(), "is_verified": True}, {"_id": 1}
        )
        if not found:
            raise problem(404, "student_not_found", "Student not found")
        if found["_id"] == uid:
            raise problem(422, "self_action", "You can't do this to yourself.")
    else:
        kind = "app"
        found = db.web_apps.find_one(
            {"$or": [{"_id": payload.app_id}, {"test_client_id": payload.app_id}]},
            {"_id": 1},
        )
        if not found:
            raise problem(404, "app_not_found", "Application not found")
    query = {"user_id": uid, "blocked_kind": kind, "blocked_id": found["_id"]}
    row = db.user_blocks.find_one(query)
    if not row:
        if db.user_blocks.count_documents({"user_id": uid}) >= MAX_BLOCKS:
            raise problem(409, "block_limit", "Too many blocks.")
        row = {"_id": str(uuid4()), **query, "created_at": now()}
        try:
            db.user_blocks.insert_one(row)
        except DuplicateKeyError:
            row = db.user_blocks.find_one(query)
        security_events.write(
            db,
            action="profile.block.add",
            actor_id=uid,
            # The blocked student must never see this in their own history.
            subject_id=uid,
            request=request,
            meta={"kind": kind},
        )
    return block_view(db, row)


@router.delete("/me/blocks/{key}", status_code=204)
def unblock(key: str, request: Request):
    uid = current(request)[2]["_id"]
    db = request.app.state.db
    # Rows written by the bot may use ObjectId ids.
    ids = [key, ObjectId(key)] if ObjectId.is_valid(key) else [key]
    if not db.user_blocks.delete_one(
        {"_id": {"$in": ids}, "user_id": uid}
    ).deleted_count:
        raise problem(404, "block_not_found", "Block not found.")
    security_events.write(
        db,
        action="profile.block.remove",
        actor_id=uid,
        subject_id=uid,
        request=request,
    )
    return Response(status_code=204)
