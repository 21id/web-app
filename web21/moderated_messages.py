"""Thanks and greetings an app queues for an administrator to approve.

The web side only inserts a pending row and counts guesses; the bot decides,
delivers and owns every later state. A recipient never learns who wrote a secret
message except by guessing: no answer, error or log here may carry the author.
"""

import base64
import binascii
import hashlib
import json
import re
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

from . import delegated_messages, directory, school
from .administration import audit
from .app_notifications import REFUSED_LIMIT, REFUSED_WINDOW
from .developers import Problem
from .onboarding import check_budget, spend_budget
from .photos import photo_url
from .sessions import now

DAILY = 5
GUESSES = 3
TREE_TEXT = 200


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
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def edited(row):
    """Marks a text a moderator changed, as it stands under a student's name."""
    return {"edited": True} if row.get("edited") else {}


def submit(state, app_id, user, params: Submit):
    db = state.db
    author = user["_id"]
    content = params.model_dump(mode="json", exclude_none=True)
    key = content.pop("idempotency_key")
    if content["audience"]["type"] == "user":
        content["audience"]["value"] = content["audience"]["value"].lower()
    query = {"app_id": app_id, "author_id": author, "idempotency_key": key}

    def replay(row):
        if (row.get("fingerprint") or fingerprint(row)) != fingerprint(content):
            raise Problem(409, "idempotency_conflict", "Idempotency key already used")
        # The first answer, whatever the administrator has decided since.
        return {"id": row["_id"], "status": "pending"}

    if existing := db.moderated_messages.find_one(query):
        return replay(existing)
    if delegated_messages.paused(db, author):
        raise Problem(403, "sender_paused", "Your messages are paused for review")
    # The tree has no recipients to find.
    if content["audience"]["type"] != "tree":
        require_audience(state, app_id, user, content["audience"])
    quota = spend_daily(db, app_id, author)
    message_id = str(uuid4())
    try:
        db.moderated_messages.insert_one(
            {
                "_id": message_id,
                **query,
                **content,
                "author_nickname": user["nickname"],
                "status": "pending",
                "created_at": now(),
            }
        )
    except DuplicateKeyError:
        db.moderated_quotas.update_one({"_id": quota}, {"$inc": {"count": -1}})
        return replay(db.moderated_messages.find_one(query))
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
                        "message.audience.type": {"$ne": "tree"},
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
    return {
        "items": items,
        "next": encode_cursor(page[-1]["finished_at"], page[-1]["message_id"])
        if len(rows) > PAGE
        else None,
    }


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
            "audience.type": {"$ne": "tree"},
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
        "author": {"nickname": row["author_nickname"]},
        **{name: row[name] for name in ("audience", "text", "signed", "status")},
        "edited": bool(row.get("edited")),
        "revision": row.get("revision", 0),
        "created_at": row["created_at"],
    }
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
    change = {
        "status": params.decision,
        "decided_at": now(),
        "decided_by": user["_id"],
    }
    if params.decision == "rejected" and (reason := params.reason.strip()):
        change["reason"] = reason
    updated = moderate(state, app_id, params, ("pending",), change, deciding=True)
    action = (
        "moderated.approve" if params.decision == "approved" else "moderated.reject"
    )
    audit(state, user["_id"], action, updated["_id"], app_id=app_id)
    return admin_item(updated)


def admin_update(state, app_id, user, params: AdminUpdate):
    row = state.db.moderated_messages.find_one(
        {"_id": str(params.id), "app_id": app_id}, {"audience": 1}
    )
    if row and row["audience"]["type"] == "tree" and len(params.text) > TREE_TEXT:
        raise Problem(422, "invalid_params", "Check text")
    updated = moderate(
        state, app_id, params, EDITABLE, {"text": params.text, "edited": True}
    )
    audit(state, user["_id"], "moderated.update", updated["_id"], app_id=app_id)
    return admin_item(updated)


def admin_delete(state, app_id, user, params: AdminDelete):
    """Keeps the row, without its text: the author sees that it was removed."""
    removable = ("pending", "rejected", "sent", "failed")
    updated = moderate(
        state, app_id, params, removable, {"status": "removed", "text": ""}
    )
    audit(state, user["_id"], "moderated.delete", updated["_id"], app_id=app_id)
    return {"ok": True}
