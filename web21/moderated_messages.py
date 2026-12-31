"""Thanks and greetings an app queues for an administrator to approve.

The web side only inserts a pending row and counts guesses; the bot decides,
delivers and owns every later state. A recipient never learns who wrote a secret
message except by guessing: no answer, error or log here may carry the author.
"""

import asyncio
import base64
import binascii
import hashlib
import json
import re
import unicodedata
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from . import app_stats, delegated_messages, directory, school
from .administration import audit
from .app_notifications import REFUSED_LIMIT, REFUSED_WINDOW
from .broadcast_rules import pick
from .developers import Problem
from .onboarding import check_budget, spend_budget
from .photos import (
    MESSAGE_BASE64,
    encoded_image,
    fits_message_caption,
    photo_url,
    store_message_image,
)
from .sessions import now

DAILY = 5
GUESSES = 3
TREE_TEXT = 200
IMAGE_TTL = 30 * 24 * 3600
OFFICIAL_TEXT = 850
# One card to everyone at a time, from the moment it waits for the moderator.
OFFICIAL_BUSY = ("pending", "approved", "sending")
REPEAT_AFTER = timedelta(hours=24)
# The bot's headers above the text, in the longest of its languages.
HEADERS = {
    True: max(
        (
            "💌 {sender} wrote to you in {app}:",
            "💌 {sender} пишет вам в {app}:",
            "💌 {sender} ба шумо дар {app} навишт:",
            "💌 {sender} sizga {app} ilovasida yozdi:",
        ),
        key=len,
    ),
    False: max(
        (
            "💌 Someone wrote to you in {app}:",
            "💌 Кто-то пишет вам в {app}:",
            "💌 Касе ба шумо дар {app} навишт:",
            "💌 Kimdir sizga {app} ilovasida yozdi:",
        ),
        key=len,
    ),
}
OFFICIAL_HEADER = max(
    (
        "{sender} · sent by the 21ID administration",
        "{sender} · отправлено администрацией 21ID",
        "{sender} · 21ID маъмурияти юборди",
        "{sender} · 21ID maʼmuriyati yubordi",
        "{sender} · аз ҷониби маъмурияти 21ID фиристода шуд",
    ),
    key=len,
)


async def indexes(db):
    db.moderated_messages.create_index(
        [("app_id", 1), ("author_id", 1), ("idempotency_key", 1)], unique=True
    )
    db.moderated_messages.create_index(
        [("app_id", 1), ("author_id", 1), ("created_at", -1), ("_id", -1)]
    )
    # The wall of an app.
    db.moderated_messages.create_index(
        [("app_id", 1), ("audience.type", 1), ("decided_at", -1), ("_id", -1)]
    )
    # The moderators' list of an app.
    db.moderated_messages.create_index([("app_id", 1), ("created_at", -1), ("_id", -1)])
    db.moderated_deliveries.create_index(
        [("message_id", 1), ("user_id", 1)], unique=True
    )
    db.moderated_deliveries.create_index(
        [("user_id", 1), ("finished_at", -1), ("message_id", -1)]
    )
    db.moderated_quotas.create_index("expires_at", expireAfterSeconds=0)
    db.message_images.create_index("created_at", expireAfterSeconds=IMAGE_TTL)
    # One card to everyone is sent at a time.
    db.moderated_messages.create_index(
        [("app_id", 1)],
        name="one_official_send",
        unique=True,
        partialFilterExpression={
            "audience.type": "all",
            "status": {"$in": list(OFFICIAL_BUSY)},
        },
    )


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Audience(Strict):
    type: Literal["user", "tribe", "wave", "tree"]
    value: str | None = Field(None, min_length=1, max_length=80)

    @model_validator(mode="after")
    def named(self):
        if (self.value is None) != (self.type == "tree"):
            raise ValueError("Name a user, tribe or wave; the tree has no value")
        return self


class Submit(Strict):
    idempotency_key: UUID
    audience: Audience
    text: str = Field(min_length=1, max_length=600)
    signed: bool
    image: str | None = Field(None, max_length=MESSAGE_BASE64)

    @field_validator("text")
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError("Write something")
        return value

    @model_validator(mode="after")
    def short_on_the_tree(self):
        if self.audience.type == "tree" and len(self.text) > TREE_TEXT:
            raise ValueError("Text on the tree is too long")
        return self


class Listing(Strict):
    after: str | None = Field(None, max_length=200)


class Guess(Strict):
    id: UUID
    nickname: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")


def audience_query(audience, author_id):
    """Who of a user or wave audience the bot would deliver to, before opt-outs."""
    kind, value = audience["type"], audience["value"]
    condition = {"nickname" if kind == "user" else "wave_name": value}
    return {"$and": [{"is_verified": True, "_id": {"$ne": author_id}}, condition]}


def spend_daily(db, app_id, author_id):
    """One of today's submissions; the counter cannot be overrun by parallel calls."""
    stamp = now()
    key = f"{app_id}:{stamp:%Y-%m-%d}:{author_id}"
    try:
        db.moderated_quotas.update_one(
            {"_id": key, "count": {"$lt": DAILY}},
            {
                "$inc": {"count": 1},
                "$setOnInsert": {"expires_at": stamp + timedelta(days=2)},
            },
            upsert=True,
        )
    except DuplicateKeyError:
        # The row exists and is full, or another first call created it just now.
        if not db.moderated_quotas.update_one(
            {"_id": key, "count": {"$lt": DAILY}}, {"$inc": {"count": 1}}
        ).matched_count:
            raise Problem(
                429, "limit_per_sender", "Daily message limit reached"
            ) from None
    return key


def coalition_names(state, campus):
    """The tribes School 21 lists for a campus, kept for an hour."""
    key = "moderated-tribes:" + campus
    if (cached := state.redis.get(key)) is not None:
        return json.loads(cached)
    try:
        data = school.fetch(
            state, f"/v1/campuses/{campus}/coalitions", {"limit": 100, "offset": 0}
        )
    except HTTPException as error:
        if error.status_code != 404:
            raise
        data = None
    names = [str(c.get("name", "")).strip() for c in (data or {}).get("coalitions", [])]
    state.redis.set(key, json.dumps(names), ex=3600)
    return names


def tribe_exists(state, name):
    """Whether any source knows the tribe, by the name the bot matches exactly.

    Stored data answers first. School 21 failing is a temporary error, not "unknown".
    """
    db = state.db
    if db.web_school_tribe_memberships.find_one(
        {"tribe_name": name}, {"_id": 1}
    ) or db.web_tribes.find_one({"name": name}, {"_id": 1}):
        return True
    failure = None
    for campus in db.user.distinct("campus.uuid", {"is_verified": True}):
        if not campus:
            continue
        try:
            if name in coalition_names(state, campus):
                return True
        except HTTPException as error:
            failure = error
    if failure:
        raise failure
    return False


def require_audience(state, app_id, user, audience):
    """`audience_empty`, limited: it tells whether a nickname is a verified student."""
    # By nickname, so that registering again does not reset it.
    key = f"moderated-miss:{app_id}:{user['nickname']}"

    def spent():
        return Problem(
            429,
            "rate_limited",
            "Too many empty audiences. Try again later.",
            headers={"Retry-After": str(REFUSED_WINDOW)},
            retry_after=REFUSED_WINDOW,
        )

    try:
        # Before the lookup, so the answer then says nothing about the audience.
        check_budget(state, key, REFUSED_LIMIT)
    except HTTPException:
        raise spent() from None
    # A tribe only has to exist: the bot finds its members when it delivers, also
    # in School 21's lists, so an empty membership cache here proves nothing.
    if (
        tribe_exists(state, audience["value"])
        if audience["type"] == "tribe"
        else state.db.user.find_one(audience_query(audience, user["_id"]), {"_id": 1})
    ):
        return
    if spend_budget(state, key, REFUSED_WINDOW) > REFUSED_LIMIT:
        raise spent()
    raise Problem(404, "audience_empty", "Nobody would receive this")


def fingerprint(row):
    """What was submitted; kept on a row once a moderator changes it."""
    content = {name: row[name] for name in ("audience", "text", "signed")}
    if "image_sha" in row:
        content["image_sha"] = row["image_sha"]
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def edited(row):
    """Marks a text a moderator changed, as it stands under a student's name."""
    return {"edited": True} if row.get("edited") else {}


def record(db, app_id, outcome):
    asyncio.run(app_stats.count(db, app_id, "moderated", outcome))


def fits_header(db, app_id, nickname, signed, text):
    app = db.web_apps.find_one({"_id": app_id}, {"name": 1}) or {}
    header = HEADERS[signed].format(
        sender=nickname, app=" ".join(str(app.get("name") or "21ID").split())
    )
    fits_message_caption(header, text)


def submit(state, app_id, user, params: Submit):
    db = state.db
    author = user["_id"]
    content = params.model_dump(mode="json", exclude_none=True)
    key = content.pop("idempotency_key")
    encoded = content.pop("image", None)
    if content["audience"]["type"] == "user":
        content["audience"]["value"] = content["audience"]["value"].lower()
    query = {"app_id": app_id, "author_id": author, "idempotency_key": key}
    hashed = dict(content)
    if encoded:
        hashed["image_sha"] = hashlib.sha256(encoded.encode()).hexdigest()

    def replay(row):
        if (row.get("fingerprint") or fingerprint(row)) != fingerprint(hashed):
            raise Problem(409, "idempotency_conflict", "Idempotency key already used")
        # The first answer, whatever the administrator has decided since.
        return {"id": row["_id"], "status": "pending"}

    if existing := db.moderated_messages.find_one(query):
        return replay(existing)
    message_id = str(uuid4())
    quota = None
    try:
        if delegated_messages.paused(db, author):
            raise Problem(403, "sender_paused", "Your messages are paused for review")
        if encoded:
            fits_header(
                db, app_id, user["nickname"], content["signed"], content["text"]
            )
        # The tree has no recipients to find.
        if content["audience"]["type"] != "tree":
            require_audience(state, app_id, user, content["audience"])
        # Before decoding, so that a spent quota costs no work.
        quota = spend_daily(db, app_id, author)
        picture = encoded_image(encoded) if encoded else None
    except HTTPException as error:
        if quota:
            db.moderated_quotas.update_one({"_id": quota}, {"$inc": {"count": -1}})
        # A source that is down refused nothing.
        if error.status_code < 500:
            record(db, app_id, "refused")
        raise
    extra = {}
    if picture:
        # Before the row, which the bot may pick up at once.
        store_message_image(db, message_id, app_id, *picture)
        extra = {"image": picture[1], "fingerprint": fingerprint(hashed)}
    try:
        db.moderated_messages.insert_one(
            {
                "_id": message_id,
                **query,
                **content,
                **extra,
                "author_nickname": user["nickname"],
                "status": "pending",
                "created_at": now(),
            }
        )
    except DuplicateKeyError:
        db.moderated_quotas.update_one({"_id": quota}, {"$inc": {"count": -1}})
        db.message_images.delete_one({"_id": message_id})
        return replay(db.moderated_messages.find_one(query))
    record(db, app_id, "accepted")
    return {"id": message_id, "status": "pending"}


def encode_cursor(stamp, key):
    return base64.urlsafe_b64encode(
        json.dumps([stamp.isoformat(), key]).encode()
    ).decode()


def before(cursor, stamp_field, key_field):
    """Rows older than the cursor, in (time, id) order."""
    try:
        stamp, key = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        stamp = datetime.fromisoformat(stamp)
        if not isinstance(key, str) or not stamp.tzinfo:
            raise ValueError
    except ValueError, TypeError, binascii.Error:
        raise Problem(422, "invalid_params", "Check after") from None
    return {
        "$or": [
            {stamp_field: {"$lt": stamp}},
            {stamp_field: stamp, key_field: {"$lt": key}},
        ]
    }


PAGE = 20
MINE = ("audience", "text", "signed", "status", "created_at")
MINE_OPTIONAL = ("reason", "decided_at", "recipients", "delivered")


def optional(row):
    """The fields a row may lack. Counts of one reader would show a block or opt-out."""
    hidden = ("recipients", "delivered") if row["audience"]["type"] == "user" else ()
    return {
        name: row[name]
        for name in MINE_OPTIONAL
        if name not in hidden and row.get(name) is not None
    }


def mine(state, app_id, user, params: Listing):
    query: dict = {"app_id": app_id, "author_id": user["_id"]}
    if params.after:
        query |= before(params.after, "created_at", "_id")
    rows = list(
        state.db.moderated_messages.find(query)
        .sort([("created_at", -1), ("_id", -1)])
        .limit(PAGE + 1)
    )
    page = rows[:PAGE]
    return {
        "items": [
            {
                "id": row["_id"],
                **{name: row[name] for name in MINE},
                **optional(row),
                **edited(row),
            }
            for row in page
        ],
        "next": encode_cursor(page[-1]["created_at"], page[-1]["_id"])
        if len(rows) > PAGE
        else None,
    }


def authors(state, ids):
    """What a recipient may see of revealed authors, by user id."""
    users = {
        u["_id"]: u
        for u in state.db.user.find(
            {"_id": {"$in": ids}, "is_verified": True},
            directory.STUDENT_FIELDS,
        )
    }
    photos = {
        row["_id"]: row["photo"]
        for row in state.db.web_profiles.find(
            {"_id": {"$in": ids}, "photo": {"$type": "string"}}, {"photo": 1}
        )
    }
    return users, photos


def shown_author(state, message, users, photos):
    user = users.get(message["author_id"])
    return {
        "nickname": user["nickname"] if user else message["author_nickname"],
        "photo_url": photo_url(state, photos.get(message["author_id"])),
    }


def knows_author(message, delivery):
    return message["signed"] or delivery.get("guessed_at") is not None


def hint_for(user, wrong):
    """The author's campus after one wrong guess, their wave after two or more."""
    if not user or not wrong:
        return None
    return (
        (user.get("campus") or {}).get("short_name")
        if wrong == 1
        else user.get("wave_name") or None
    )


def received(state, app_id, user, params: Listing):
    db = state.db
    query: dict = {"user_id": user["_id"], "status": "sent"}
    if params.after:
        query |= before(params.after, "finished_at", "message_id")
    # Deliveries do not name the app, so they are joined before the page is cut.
    rows = list(
        db.moderated_deliveries.aggregate(
            [
                {"$match": query},
                {"$sort": {"finished_at": -1, "message_id": -1}},
                {
                    "$lookup": {
                        "from": "moderated_messages",
                        "localField": "message_id",
                        "foreignField": "_id",
                        "as": "message",
                    }
                },
                {"$unwind": "$message"},
                {
                    "$match": {
                        "message.app_id": app_id,
                        "message.audience.type": {"$nin": ["tree", "all"]},
                        "message.status": {"$ne": "removed"},
                    }
                },
                {"$limit": PAGE + 1},
            ]
        )
    )
    page = rows[:PAGE]
    users, photos = authors(state, [r["message"]["author_id"] for r in page])
    items = []
    for row in page:
        message = row["message"]
        guesses = row.get("guesses", 0)
        known = knows_author(message, row)
        item = {
            "id": message["_id"],
            "audience_type": message["audience"]["type"],
            "text": message["text"],
            "received_at": row["finished_at"],
            "signed": message["signed"],
            "guesses_left": max(0, GUESSES - guesses),
            **edited(message),
        }
        if known:
            item["author"] = shown_author(state, message, users, photos)
        elif hint := hint_for(users.get(message["author_id"]), guesses):
            item["hint"] = hint
        items.append(item)
    result = {
        "items": items,
        "next": encode_cursor(page[-1]["finished_at"], page[-1]["message_id"])
        if len(rows) > PAGE
        else None,
    }
    if not params.after:
        result["official"] = official(db, app_id, user.get("language") or "en")
    return result


def official(db, app_id, lang):
    """Cards to everyone, read from the messages: late joiners see them too."""
    rows = (
        db.moderated_messages.find(
            {
                "app_id": app_id,
                "audience.type": "all",
                "audience.value": {"$ne": "test"},
                "status": {"$in": ["sending", "sent"]},
            }
        )
        .sort([("decided_at", -1), ("_id", -1)])
        .limit(PAGE)
    )
    # Never the author: the card speaks for the administration.
    return [
        {
            "id": row["_id"],
            "audience_type": "all",
            "from_name": row["from_name"],
            "official": True,
            "text": pick(row["texts"], lang),
            "received_at": row["decided_at"],
            "signed": True,
            "guesses_left": 0,
        }
        for row in rows
    ]


def wall(state, app_id, user, params: Listing):
    """Approved tree messages, for every student of the app."""
    query: dict = {
        "app_id": app_id,
        "audience.type": "tree",
        # Approved, whether or not the bot has closed it yet.
        "status": {"$in": ["approved", "sending", "sent"]},
    }
    if params.after:
        query |= before(params.after, "decided_at", "_id")
    rows = list(
        state.db.moderated_messages.find(query)
        .sort([("decided_at", -1), ("_id", -1)])
        .limit(PAGE + 1)
    )
    page = rows[:PAGE]
    # Unsigned authors are not even looked up.
    users, photos = authors(state, [r["author_id"] for r in page if r["signed"]])
    items = []
    for row in page:
        item = {
            "id": row["_id"],
            "text": row["text"],
            "signed": row["signed"],
            "approved_at": row["decided_at"],
            **edited(row),
        }
        if row["signed"]:
            item["author"] = shown_author(state, row, users, photos)
        items.append(item)
    return {
        "items": items,
        "next": encode_cursor(page[-1]["decided_at"], page[-1]["_id"])
        if len(rows) > PAGE
        else None,
    }


def guess(state, app_id, user, params: Guess):
    db = state.db
    missing = Problem(404, "message_not_found", "Message not found")
    key = str(params.id)
    delivery_query = {"message_id": key, "user_id": user["_id"], "status": "sent"}
    message = db.moderated_messages.find_one(
        {
            "_id": key,
            "app_id": app_id,
            "audience.type": {"$nin": ["tree", "all"]},
            "status": {"$ne": "removed"},
        }
    )
    delivery = message and db.moderated_deliveries.find_one(delivery_query)
    if not delivery:
        # One answer for unknown, another app's and not addressed to this student.
        raise missing
    users, photos = authors(state, [message["author_id"]])
    author = users.get(message["author_id"])

    def answer(row, correct):
        left = max(0, GUESSES - row.get("guesses", 0))
        result = {"correct": correct, "guesses_left": left}
        if correct or knows_author(message, row):
            result["author"] = shown_author(state, message, users, photos)
        elif hint := hint_for(author, row.get("guesses", 0)):
            result["hint"] = hint
        return result

    right = (
        params.nickname.lower()
        == (author["nickname"] if author else message["author_nickname"]).lower()
    )
    # Nothing left to find out: answered without spending a guess.
    if knows_author(message, delivery):
        return answer(delivery, right)
    update: dict = {"$inc": {"guesses": 1}}
    if right:
        update["$set"] = {"guessed_at": now()}
    row = db.moderated_deliveries.find_one_and_update(
        {
            **delivery_query,
            "guesses": {"$not": {"$gte": GUESSES}},
            "guessed_at": None,
        },
        update,
        return_document=ReturnDocument.AFTER,
    )
    if row:
        return answer(row, right)
    # A parallel call spent the last guess, or found the author: nothing is judged.
    row = db.moderated_deliveries.find_one(delivery_query)
    return answer(row, right and knows_author(message, row))


# Moderators. The gateway checks the app's grant and the global administrator.

Status = Literal[
    "pending", "approved", "rejected", "sending", "sent", "failed", "removed"
]
# The bot is working from these: a change could be lost or half delivered.
BUSY = ("approved", "sending")
EDITABLE = ("pending", "sent")


class AdminListing(Listing):
    status: Status | None = None
    q: str = Field("", max_length=80)


class AdminDelete(Strict):
    id: UUID
    revision: int = Field(ge=0)


class AdminDecide(AdminDelete):
    decision: Literal["approved", "rejected"]
    # Shown to the author with a rejection; never audited.
    reason: str = Field("", max_length=200)


class AdminUpdate(AdminDelete):
    text: str = Field(min_length=1, max_length=600)

    @field_validator("text")
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError("Write something")
        return value


def admin_item(row):
    item = {
        "id": row["_id"],
        **{name: row[name] for name in ("audience", "text", "signed", "status")},
        "edited": bool(row.get("edited")),
        "revision": row.get("revision", 0),
        "created_at": row["created_at"],
    }
    # A card to everyone keeps no author once that account is deleted.
    if row.get("author_nickname"):
        item["author"] = {"nickname": row["author_nickname"]}
    if row["audience"]["type"] == "all":
        item |= {"from_name": row["from_name"], "official": True}
    if row.get("image"):
        item["has_image"] = True
    if row.get("sent_at"):
        item["sent_at"] = row["sent_at"]
    return item


def admin_list(state, app_id, user, params: AdminListing):
    conditions: list = [{"app_id": app_id}]
    if params.status:
        conditions.append({"status": params.status})
    if term := params.q.strip():
        match = {"$regex": re.escape(term), "$options": "i"}
        conditions.append({"$or": [{"author_nickname": match}, {"text": match}]})
    if params.after:
        conditions.append(before(params.after, "created_at", "_id"))
    rows = list(
        state.db.moderated_messages.find({"$and": conditions})
        .sort([("created_at", -1), ("_id", -1)])
        .limit(PAGE + 1)
    )
    page = rows[:PAGE]
    # The search text may quote a message, so it is not recorded.
    audit(state, user["_id"], "moderated.list", app_id, status=params.status)
    return {
        "items": [admin_item(row) for row in page],
        "next": encode_cursor(page[-1]["created_at"], page[-1]["_id"])
        if len(rows) > PAGE
        else None,
    }


def moderate(state, app_id, params, allowed, change, *, deciding=False):
    """Apply a moderator's change to the revision they saw, unless the bot holds it."""
    messages = state.db.moderated_messages
    query = {"_id": str(params.id), "app_id": app_id}
    row = messages.find_one(query)
    if not row:
        raise Problem(404, "message_not_found", "Message not found")

    def check(current):
        # A decision is taken once, here or on the bot's buttons.
        if deciding and current["status"] not in allowed:
            raise Problem(409, "already_decided", "This message was already decided")
        if current["status"] in BUSY:
            raise Problem(409, "busy", "The message is being delivered")
        if current.get("revision", 0) != params.revision:
            raise Problem(409, "revision_changed", "This changed. Reload and check.")
        if current["status"] not in allowed:
            raise Problem(409, "not_editable", "This message cannot be changed")

    check(row)
    updated = messages.find_one_and_update(
        {
            **query,
            "status": row["status"],
            "revision": row.get("revision"),
        },
        {
            "$set": {
                **change,
                "revision": params.revision + 1,
                "fingerprint": row.get("fingerprint") or fingerprint(row),
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    if not updated:
        # The bot or another moderator got there first.
        check(messages.find_one(query) or row)
        raise Problem(409, "revision_changed", "This changed. Reload and check.")
    return updated


def admin_decide(state, app_id, user, params: AdminDecide):
    """Approve or reject a pending message; the bot delivers and tells the author."""
    # App code acts with the administrator's session: only Telegram may release
    # a card to everyone.
    if state.db.moderated_messages.find_one(
        {"_id": str(params.id), "app_id": app_id, "audience.type": "all"}, {"_id": 1}
    ):
        raise Problem(409, "telegram_only", "Confirm this card in Telegram")
    change = {
        "status": params.decision,
        "decided_at": now(),
        "decided_by": user["_id"],
    }
    if params.decision == "rejected" and (reason := params.reason.strip()):
        change["reason"] = reason
    updated = moderate(state, app_id, params, ("pending",), change, deciding=True)
    if params.decision == "rejected":
        state.db.message_images.delete_one({"_id": updated["_id"]})
        state.db.moderated_messages.update_one(
            {"_id": updated["_id"]}, {"$unset": {"image": ""}}
        )
        updated.pop("image", None)
    action = (
        "moderated.approve" if params.decision == "approved" else "moderated.reject"
    )
    audit(state, user["_id"], action, updated["_id"], app_id=app_id)
    return admin_item(updated)


def admin_update(state, app_id, user, params: AdminUpdate):
    row = state.db.moderated_messages.find_one(
        {"_id": str(params.id), "app_id": app_id}
    )
    if row and row["audience"]["type"] == "all":
        raise Problem(409, "not_editable", "This message cannot be changed")
    if row and row["audience"]["type"] == "tree" and len(params.text) > TREE_TEXT:
        raise Problem(422, "invalid_params", "Check text")
    if row and row.get("image"):
        fits_header(
            state.db, app_id, row["author_nickname"], row["signed"], params.text
        )
    updated = moderate(
        state, app_id, params, EDITABLE, {"text": params.text, "edited": True}
    )
    audit(state, user["_id"], "moderated.update", updated["_id"], app_id=app_id)
    return admin_item(updated)


def admin_delete(state, app_id, user, params: AdminDelete):
    """Keeps the row, without its text: the author sees that it was removed.

    A card to everyone may be removed while the bot sends it: that stops the rest.
    """
    change = {"status": "removed", "text": ""}
    key = str(params.id)
    row = state.db.moderated_messages.find_one_and_update(
        {
            "_id": key,
            "app_id": app_id,
            "audience.type": "all",
            "revision": params.revision,
            "status": {"$ne": "removed"},
        },
        {
            "$set": {**change, "revision": params.revision + 1},
            "$unset": {"texts": "", "image": "", "telegram_file_id": ""},
        },
        return_document=ReturnDocument.AFTER,
    )
    if not row:
        removable = ("pending", "rejected", "sent", "failed")
        row = moderate(state, app_id, params, removable, change)
        state.db.moderated_messages.update_one(
            {"_id": key}, {"$unset": {"image": "", "telegram_file_id": ""}}
        )
    state.db.message_images.delete_one({"_id": key})
    audit(state, user["_id"], "moderated.delete", row["_id"], app_id=app_id)
    return {"ok": True}


class AdminImage(Strict):
    id: UUID


def admin_image(state, app_id, user, params: AdminImage):
    """The picture a moderator decides on."""
    key = str(params.id)
    picture = state.db.message_images.find_one({"_id": key, "app_id": app_id})
    if not picture:
        raise Problem(404, "image_not_found", "This message has no image")
    audit(state, user["_id"], "moderated.image", key, app_id=app_id)
    return {"image": base64.b64encode(picture["data"]).decode()}


class Texts(Strict):
    en: str = Field(min_length=1, max_length=OFFICIAL_TEXT)
    ru: str | None = Field(None, min_length=1, max_length=OFFICIAL_TEXT)
    uz: str | None = Field(None, min_length=1, max_length=OFFICIAL_TEXT)
    uz_new: str | None = Field(None, min_length=1, max_length=OFFICIAL_TEXT)
    tg: str | None = Field(None, min_length=1, max_length=OFFICIAL_TEXT)

    @field_validator("*")
    @classmethod
    def not_blank(cls, value):
        if value is not None and not value.strip():
            raise ValueError("Write something")
        return value


class AdminBroadcast(Strict):
    idempotency_key: UUID
    from_name: str = Field(min_length=1, max_length=40)
    texts: Texts
    image: str = Field(min_length=1, max_length=MESSAGE_BASE64)
    test: bool = False
    # Send again a card that already went out in the last day.
    repeat: bool = False

    @field_validator("from_name")
    @classmethod
    def single_line(cls, value):
        # No line breaks or direction marks that could hide the platform's header.
        if not value.strip() or any(
            unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in value
        ):
            raise ValueError("Write one line")
        return value.strip()


def reach(db):
    """About how many get it in Telegram; a test shows the same number beforehand."""
    return db.user.count_documents(
        {
            "is_verified": True,
            "telegram_id": {"$type": "number"},
            "bot_blocked_at": None,
            "$or": [
                {"app_messages": True},
                {"app_messages": None, "app_invites_opt_in": {"$ne": False}},
            ],
        }
    )


def admin_broadcast(state, app_id, user, params: AdminBroadcast):
    """One card to everyone, which the moderator confirms in Telegram.

    A test goes to the administrator alone, at once.
    """
    db = state.db
    author = user["_id"]
    key = str(params.idempotency_key)
    texts = params.texts.model_dump(exclude_none=True)
    hashed = hashlib.sha256(
        json.dumps(
            [params.from_name, texts, params.image, params.test], sort_keys=True
        ).encode()
    ).hexdigest()
    content = hashlib.sha256(
        json.dumps([params.from_name, texts, params.image], sort_keys=True).encode()
    ).hexdigest()
    query = {"app_id": app_id, "author_id": author, "idempotency_key": key}
    status = "approved" if params.test else "pending"

    def answer(message_id):
        return {
            "id": message_id,
            "status": status,
            "recipients_estimate": reach(db),
        }

    def replay(row):
        if row.get("fingerprint") != hashed:
            raise Problem(409, "idempotency_conflict", "Idempotency key already used")
        return answer(row["_id"])

    def busy():
        return Problem(409, "already_sending", "Wait until the current card is sent")

    if existing := db.moderated_messages.find_one(query):
        return replay(existing)
    moderator = getattr(state.settings, "moderation_admin_id", "").strip().lstrip("-")
    if not moderator.isdigit() or not int(moderator):
        raise Problem(
            409, "moderation_unavailable", "No moderator is set: nothing will be sent"
        )
    for text in texts.values():
        fits_message_caption(OFFICIAL_HEADER.format(sender=params.from_name), text)
    if db.moderated_messages.find_one(
        {
            "app_id": app_id,
            "audience.type": "all",
            "status": {"$in": list(OFFICIAL_BUSY)},
        },
        {"_id": 1},
    ):
        raise busy()
    if not (params.test or params.repeat) and db.moderated_messages.find_one(
        {
            "app_id": app_id,
            "audience.type": "all",
            "audience.value": {"$ne": "test"},
            "content_sha256": content,
            "status": {"$in": ["sending", "sent", "removed"]},
            "decided_at": {"$gt": now() - REPEAT_AFTER},
        },
        {"_id": 1},
    ):
        raise Problem(409, "already_sent", "This card was sent in the last 24 hours")
    data, image = encoded_image(params.image)
    message_id = str(uuid4())
    store_message_image(db, message_id, app_id, data, image)
    stamp = now()
    try:
        db.moderated_messages.insert_one(
            {
                "_id": message_id,
                **query,
                "author_nickname": user["nickname"],
                "audience": {"type": "all"}
                | ({"value": "test"} if params.test else {}),
                "from_name": params.from_name,
                "texts": texts,
                "text": texts["en"],
                "signed": True,
                "image": image,
                "fingerprint": hashed,
                "content_sha256": content,
                "status": status,
                **({"decided_at": stamp, "decided_by": author} if params.test else {}),
                # Nobody is told that their own card was approved.
                "author_notified_at": stamp,
                "created_at": stamp,
                "revision": 0,
            }
        )
    except DuplicateKeyError:
        db.message_images.delete_one({"_id": message_id})
        if existing := db.moderated_messages.find_one(query):
            return replay(existing)
        raise busy() from None
    audit(
        state,
        author,
        "moderated.broadcast",
        message_id,
        app_id=app_id,
        sha256=image["sha256"],
        test=params.test,
    )
    return answer(message_id)
