"""Messages to campuses and waves. The web writes documents; the bot delivers them."""

from hashlib import sha256
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile
from pydantic import Field, field_validator, model_validator
from pymongo.errors import DuplicateKeyError

from . import sessions
from .administration import (
    Input,
    audit,
    next_offset,
    offset,
    operator,
    problem,
    revision_changed,
)
from .apps import https_url
from .broadcast_rules import LANGS, buttons_of, campus_names, reach
from .developers import Problem
from .onboarding import limited
from .photos import MESSAGE_UPLOAD_BYTES, message_image
from .sessions import now

router = APIRouter(prefix="/api/admin/broadcasts")
Lang = Literal["en", "ru", "uz", "uz_new", "tg"]
MAX_TEXT = 3500
MAX_DEFAULTS = 20
# Why a message must reach everyone, asked when an essential one is sent.
ESSENTIAL_REASON = 10
DeliveryClass = Literal["optional", "essential"]
# Telegram's limit for a photo caption, in UTF-16 units.
MAX_CAPTION = 1024
CONTENT = ("texts", "buttons", "audience", "delivery_class")
# A mini-app button signs the student in, so only 21ID pages may receive one.
WEB_APP_HOST = "app.21id.uz"
WEB_APP_DOMAIN = ".21app.uz"


async def indexes(db):
    db.broadcasts.create_index([("created_at", -1)])
    db.broadcasts.create_index([("status", 1), ("created_at", -1)])
    db.broadcasts.create_index([("is_default", 1), ("position", 1)])
    # Only one broadcast is sending at a time.
    db.broadcasts.create_index(
        "sending", unique=True, partialFilterExpression={"sending": True}
    )
    db.broadcast_deliveries.create_index([("broadcast_id", 1), ("status", 1)])
    db.broadcast_deliveries.create_index([("status", 1), ("created_at", 1)])
    db.broadcast_deliveries.create_index([("user_id", 1), ("created_at", -1)])
    db.broadcast_tests.create_index([("status", 1), ("created_at", 1)])
    db.broadcast_dismissals.create_index("user_id")
    db.user.create_index([("campus.short_name", 1), ("wave_name", 1)])
    db.user.create_index([("is_verified", 1), ("verified_at", -1)])


class Button(Input):
    type: Literal["url", "web_app"]
    labels: dict[Lang, str] = Field(min_length=1)
    url: str = Field(max_length=1024)
    style: Literal["primary", "success", "danger"] | None = None
    icon_custom_emoji_id: str | None = Field(None, pattern=r"^[0-9]{1,32}$")

    @field_validator("url")
    @classmethod
    def secure(cls, value):
        https_url(value)
        return value

    @field_validator("labels")
    @classmethod
    def short(cls, value):
        if any(not 1 <= len(v.strip()) <= 64 for v in value.values()):
            raise ValueError("Button labels need 1 to 64 characters")
        return value

    @model_validator(mode="after")
    def own_host(self):
        if self.type == "web_app":
            parts = urlsplit(self.url)
            host = parts.hostname or ""
            if parts.port or not (
                host == WEB_APP_HOST or host.endswith(WEB_APP_DOMAIN)
            ):
                raise ValueError("A mini-app button must open a 21ID address")
        return self


Buttons = Annotated[
    list[Annotated[list[Button], Field(min_length=1, max_length=2)]],
    Field(max_length=4),
]


def stored(rows):
    return [[button.model_dump(exclude_none=True) for button in row] for row in rows]


class Audience(Input):
    campuses: list[str] = Field(default_factory=list, max_length=100)
    waves: list[str] = Field(default_factory=list, max_length=200)
    parallels: list[Literal["core", "intensive"]] = Field(
        default_factory=list, max_length=2
    )


class Draft(Input):
    title: str = Field(min_length=1, max_length=120)
    texts: dict[Lang, str]
    buttons: Buttons = Field(default_factory=list)
    audience: Audience = Field(default_factory=Audience)
    delivery_class: DeliveryClass = "optional"


class Change(Input):
    revision: int
    title: str | None = Field(None, min_length=1, max_length=120)
    texts: dict[Lang, str] | None = None
    buttons: Buttons | None = None
    audience: Audience | None = None
    delivery_class: DeliveryClass | None = None


def essential_welcome():
    return problem(
        422,
        "essential_default",
        "A message for new students cannot be essential",
    )


def class_of(row):
    return row.get("delivery_class") or "optional"


def clean_texts(texts):
    result = {k: v.strip() for k, v in texts.items() if v.strip()}
    if not result or any(len(v) > MAX_TEXT for v in result.values()):
        raise Problem(422, "invalid_text", "Write 1 to 3500 characters")
    return {k: result[k] for k in LANGS if k in result}


def fits_caption(texts):
    if any(len(v.encode("utf-16-le")) // 2 > MAX_CAPTION for v in texts.values()):
        raise Problem(
            422, "caption_too_long", "With an image, write at most 1024 characters"
        )


def editable(row, request):
    """What was sent stays as sent; a default message changes for later students."""
    if row["status"] != "draft" and (
        not row["is_default"] or row["status"] in ("sending", "archived")
    ):
        raise problem(409, "already_sent", "A sent message cannot change")
    if row["is_default"]:
        sessions.require_recent(request)


def revise(db, row, revision, update):
    """Apply a change to the message exactly as the admin saw it."""
    update["$inc"] = {"revision": 1}
    if not db.broadcasts.update_one(
        {
            "_id": row["_id"],
            "revision": revision,
            "status": row["status"],
            # Turning a default on does not bump the revision.
            "is_default": row["is_default"],
        },
        update,
    ).matched_count:
        raise revision_changed()


def clean_audience(db, audience: Audience):
    campuses, unknown = campus_names(db, audience.campuses)
    if unknown:
        raise Problem(422, "unknown_campus", "No students of this campus yet")
    return {
        "campuses": campuses,
        "waves": sorted(set(audience.waves)),
        "parallels": sorted(set(audience.parallels)),
    }


def view(row, names):
    return {
        "id": row["_id"],
        **{
            k: row.get(k)
            for k in (
                "title",
                "texts",
                "audience",
                "is_default",
                "default_since",
                "position",
                "status",
                "created_at",
                "started_at",
                "finished_at",
                "revision",
                "counts",
            )
        },
        "buttons": buttons_of(row),
        "image": row.get("image"),
        "delivery_class": class_of(row),
        "created_by": names.get(row["created_by"], ""),
    }


def present(db, rows):
    names = {
        u["_id"]: u.get("nickname", "")
        for u in db.user.find(
            {"_id": {"$in": [r["created_by"] for r in rows]}}, {"nickname": 1}
        )
    }
    return [view(r, names) for r in rows]


def broadcast(db, key):
    row = db.broadcasts.find_one({"_id": str(key)})
    if not row:
        raise Problem(404, "broadcast_not_found", "Message not found")
    return row


def one(db, key):
    return present(db, [broadcast(db, key)])[0]


@router.get("")
def listing(
    request: Request,
    status: Literal["draft", "sending", "sent", "canceled", "archived"] | None = None,
    after: str = "",
    limit: int = Query(40, ge=1, le=100),
):
    state, _ = operator(request)
    db = state.db
    start = offset(after)
    rows = list(
        db.broadcasts.find({"status": status} if status else {})
        .sort([("created_at", -1), ("_id", 1)])
        .skip(start)
        .limit(limit + 1)
    )
    return {
        "items": present(db, rows[:limit]),
        "next": next_offset(start, limit, rows),
    }


@router.post("", status_code=201)
def create(payload: Draft, request: Request):
    state, actor = operator(request)
    db = state.db
    key = str(uuid4())
    db.broadcasts.insert_one(
        {
            "_id": key,
            "title": payload.title,
            "texts": clean_texts(payload.texts),
            "buttons": stored(payload.buttons),
            "image": None,
            "audience": clean_audience(db, payload.audience),
            "delivery_class": payload.delivery_class,
            "is_default": False,
            "default_since": None,
            "position": None,
            "status": "draft",
            "created_by": actor,
            "created_at": now(),
            "started_at": None,
            "finished_at": None,
            "canceled_at": None,
            "revision": 1,
            "counts": {"total": 0, "delivered": 0, "failed": 0, "blocked": 0},
        }
    )
    audit(state, actor, "broadcast.create", key)
    return one(db, key)


@router.get("/{key}")
def get(key: UUID, request: Request):
    state, _ = operator(request)
    return one(state.db, key)


@router.patch("/{key}")
def change(key: UUID, payload: Change, request: Request):
    state, actor = operator(request)
    db = state.db
    row = broadcast(db, key)
    values: dict = {}
    if payload.title is not None:
        values["title"] = payload.title
    if payload.texts is not None:
        values["texts"] = clean_texts(payload.texts)
    if payload.buttons is not None:
        values["buttons"] = stored(payload.buttons)
    if payload.audience is not None:
        values["audience"] = clean_audience(db, payload.audience)
    if payload.delivery_class is not None:
        if payload.delivery_class == "essential" and row["is_default"]:
            raise essential_welcome()
        values["delivery_class"] = payload.delivery_class
    if set(values) & set(CONTENT):
        editable(row, request)
    if "texts" in values and row.get("image"):
        fits_caption(values["texts"])
    update: dict = {"$set": values}
    # Saving a message from before button rows moves it to them.
    if row.get("button") and (row["status"] == "draft" or "buttons" in values):
        values.setdefault("buttons", buttons_of(row))
        update["$unset"] = {"button": ""}
    revise(db, row, payload.revision, update)
    audit(state, actor, "broadcast.update", key, fields=sorted(values))
    return one(db, key)


@router.delete("/{key}", status_code=204)
def delete(key: UUID, request: Request):
    state, actor = operator(request)
    if not state.db.broadcasts.delete_one(
        {"_id": str(key), "status": "draft", "is_default": False}
    ).deleted_count:
        broadcast(state.db, key)
        raise problem(409, "not_a_draft", "Only unused drafts can be deleted")
    state.db.broadcast_images.delete_one({"_id": str(key)})
    audit(state, actor, "broadcast.delete", key)


@router.put("/{key}/image")
def put_image(
    key: UUID,
    request: Request,
    file: Annotated[UploadFile, File()],
    revision: Annotated[int, Form()],
):
    state, actor = operator(request)
    db = state.db
    row = broadcast(db, key)
    editable(row, request)
    fits_caption(row["texts"])
    data, width, height = message_image(file.file.read(MESSAGE_UPLOAD_BYTES + 1))
    image = {"sha256": sha256(data).hexdigest(), "width": width, "height": height}
    # The revision is claimed first, so a stale request never replaces the picture.
    revise(db, row, revision, {"$set": {"image": image}})
    db.broadcast_images.replace_one(
        {"_id": row["_id"]},
        {"data": data, **image, "created_at": now()},
        upsert=True,
    )
    audit(state, actor, "broadcast.image", key, sha256=image["sha256"])
    return one(db, key)


@router.get("/{key}/image", response_class=Response)
def get_image(key: UUID, request: Request):
    state, _ = operator(request)
    stored_image = state.db.broadcast_images.find_one({"_id": str(key)})
    if not stored_image:
        raise problem(404, "image_not_found", "This message has no image")
    return Response(
        bytes(stored_image["data"]),
        media_type="image/jpeg",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
    )


@router.delete("/{key}/image")
def delete_image(key: UUID, revision: int, request: Request):
    state, actor = operator(request)
    db = state.db
    row = broadcast(db, key)
    editable(row, request)
    revise(db, row, revision, {"$set": {"image": None}})
    db.broadcast_images.delete_one({"_id": row["_id"]})
    audit(state, actor, "broadcast.image_delete", key)
    return one(db, key)


class CountRequest(Input):
    audience: Audience | None = None
    delivery_class: DeliveryClass | None = None


@router.post("/{key}/audience-count")
def audience_count(key: UUID, request: Request, payload: CountRequest | None = None):
    """The stored audience, or the one being edited on screen."""
    state, _ = operator(request)
    db = state.db
    row = broadcast(db, key)
    audience = (
        clean_audience(db, payload.audience)
        if payload and payload.audience
        else row["audience"]
    )
    chosen = (payload and payload.delivery_class) or class_of(row)
    return {**reach(db, audience, chosen == "essential"), "audience": audience}


@router.post("/{key}/test", status_code=202)
def test(key: UUID, request: Request):
    """'Send to me first'."""
    state, actor = operator(request)
    row = broadcast(state.db, key)
    limited(state, "broadcast-test:" + str(actor), 5)
    test_id = str(uuid4())
    state.db.broadcast_tests.insert_one(
        {
            "_id": test_id,
            "broadcast_id": row["_id"],
            "user_id": actor,
            "status": "pending",
            "created_at": now(),
        }
    )
    audit(state, actor, "broadcast.test", key)
    return {"id": test_id}


class Send(Input):
    revision: int
    reason: str | None = Field(None, max_length=240)


@router.post("/{key}/send")
def send(key: UUID, payload: Send, request: Request):
    state, actor = operator(request)
    sessions.require_recent(request)
    db = state.db
    row = broadcast(db, key)
    essential = class_of(row) == "essential"
    reason = payload.reason or ""
    if essential and len(reason) < ESSENTIAL_REASON:
        raise problem(
            422,
            "essential_reason_required",
            "Write why everyone must get this, at least 10 characters.",
        )
    try:
        sent = db.broadcasts.update_one(
            {"_id": str(key), "status": "draft", "revision": payload.revision},
            {"$set": {"status": "sending", "sending": True, "started_at": now()}},
        ).matched_count
    except DuplicateKeyError:
        raise problem(
            409, "another_sending", "Wait until the current message is sent"
        ) from None
    if not sent:
        if broadcast(db, key)["status"] != "draft":
            raise problem(409, "already_sent", "This message was already sent")
        raise revision_changed()
    audit(
        state,
        actor,
        "broadcast.send",
        key,
        delivery_class=class_of(row),
        **({"reason": reason} if essential else {}),
    )
    return one(db, key)


@router.post("/{key}/cancel")
def cancel(key: UUID, request: Request):
    state, actor = operator(request)
    db = state.db
    stamp = now()
    if not db.broadcasts.update_one(
        {"_id": str(key), "status": "sending"},
        {
            "$set": {"status": "canceled", "canceled_at": stamp},
            "$unset": {"sending": ""},
        },
    ).matched_count:
        broadcast(db, key)
        raise problem(409, "not_sending", "This message is not being sent")
    db.broadcast_deliveries.update_many(
        {"broadcast_id": str(key), "status": "pending"},
        {"$set": {"status": "failed", "error_code": "canceled", "finished_at": stamp}},
    )
    audit(state, actor, "broadcast.cancel", key)
    return one(db, key)


class Default(Input):
    is_default: bool
    position: int | None = Field(None, ge=0, le=1000)


@router.patch("/{key}/default")
def set_default(key: UUID, payload: Default, request: Request):
    state, actor = operator(request)
    db = state.db
    row = broadcast(db, key)
    if row["status"] == "archived":
        raise problem(409, "archived", "This message is archived")
    values: dict = {"is_default": payload.is_default}
    if payload.is_default:
        if class_of(row) == "essential":
            raise essential_welcome()
        if not row["is_default"]:
            sessions.require_recent(request)
            if db.broadcasts.count_documents({"is_default": True}) >= MAX_DEFAULTS:
                raise problem(409, "too_many_defaults", "Turn another one off first")
            values["default_since"] = now()
        if payload.position is not None:
            values["position"] = payload.position
        elif row.get("position") is None:
            last = db.broadcasts.find_one({"is_default": True}, sort=[("position", -1)])
            values["position"] = (last["position"] + 1) if last else 0
    else:
        values["default_since"] = None
    db.broadcasts.update_one({"_id": row["_id"]}, {"$set": values})
    audit(state, actor, "broadcast.default", key, is_default=payload.is_default)
    return one(db, key)


@router.post("/{key}/archive")
def archive(key: UUID, request: Request):
    state, actor = operator(request)
    db = state.db
    if not db.broadcasts.update_one(
        {"_id": str(key), "status": {"$ne": "sending"}},
        {"$set": {"status": "archived", "is_default": False, "default_since": None}},
    ).matched_count:
        broadcast(db, key)
        raise problem(409, "sending", "Cancel the sending first")
    audit(state, actor, "broadcast.archive", key)
    return one(db, key)
