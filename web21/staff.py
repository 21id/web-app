"""Accounts of the 21ID team, for people without a School 21 login.

`account_type` is a label and grants nothing: administrators are only those in
GLOBAL_ADMIN_IDS.
"""

import re
from datetime import datetime, timedelta
from typing import Annotated, Literal
from uuid import uuid4

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError

from . import sessions
from .admin_students import cancel_requests, refresh_communities, revoke_factors
from .administration import (
    Reason,
    audit,
    global_role,
    oid,
    operator,
    problem,
    student_search,
)
from .sessions import now

router = APIRouter(prefix="/api/admin/staff")
PAGE = 40
INVITE_LIFETIME = timedelta(days=7)
AccountType = Literal["adm", "sup"]
# The underscore keeps a handle apart from every School 21 login, which is letters only.
HANDLE = re.compile(r"(adm|sup)_[a-z0-9]{2,20}")
# An erased account leaves a record without a date, so nobody can take its handle.
LIVE = {"created_at": {"$exists": True}}


class Create(Reason):
    account_type: AccountType
    handle: str = Field(max_length=24)
    name: str = Field(min_length=1, max_length=60)
    surname: str = Field("", max_length=60)


class Change(Reason):
    name: str | None = Field(None, min_length=1, max_length=60)
    surname: str | None = Field(None, max_length=60)


class Invite(Reason):
    unlink: bool = False


class Item(BaseModel):
    id: str
    nickname: str
    account_type: AccountType
    name: str
    surname: str
    verified: bool
    telegram_linked: bool
    invite_expires_at: datetime | None = None
    created_at: datetime | None = None


class Page(BaseModel):
    items: list[Item]
    next: str | None


class Link(BaseModel):
    """Shown once: the link is a credential and is never logged."""

    invite_url: str
    expires_at: datetime


class Created(Link):
    id: str
    nickname: str


async def indexes(db):
    # The bot creates the same index; without it two people could take one handle.
    db.user.create_index("nickname", unique=True)
    db.user.create_index(
        [("account_type", 1), ("_id", -1)],
        partialFilterExpression={"account_type": {"$exists": True}},
    )


def writer(request):
    state, actor = operator(request)
    sessions.require_recent(request)
    return state, actor


def account(db, key):
    user = db.user.find_one({"_id": oid(key)})
    if not user:
        raise HTTPException(404, "Unknown record")
    if not user.get("account_type"):
        raise problem(409, "not_staff", "This is not a staff account.")
    if "created_at" not in user:
        raise HTTPException(404, "Unknown record")
    return user


def view(user):
    verified = bool(user.get("is_verified"))
    item = {
        "id": str(user["_id"]),
        "nickname": user["nickname"],
        "account_type": user["account_type"],
        "name": user.get("name") or "",
        "surname": user.get("surname") or "",
        "verified": verified,
        "telegram_linked": bool(user.get("telegram_id")),
    }
    # The bot leaves the date behind when the link is used.
    if not verified and user.get("invite_otp"):
        item["invite_expires_at"] = user["invite_expires_at"]
    if user.get("created_at"):
        item["created_at"] = user["created_at"]
    return item


def new_invite():
    # Hexadecimal: other links of the bot are told apart by prefixes such as "j_".
    return {
        "invite_otp": uuid4().hex,
        "invite_expires_at": now() + INVITE_LIFETIME,
    }


def link(state, invite):
    return {
        "invite_url": f"https://t.me/{state.settings.bot_username}"
        f"?start={invite['invite_otp']}",
        "expires_at": invite["invite_expires_at"],
    }


@router.get("", response_model=Page, response_model_exclude_unset=True)
def listing(
    request: Request,
    q: str = Query("", max_length=64),
    kind: Annotated[AccountType | None, Query(alias="type")] = None,
    after: str = Query("", max_length=24),
):
    state, actor = operator(request)
    query: dict = {"account_type": kind or {"$in": ["adm", "sup"]}, **LIVE}
    if after:
        query["_id"] = {"$lt": oid(after)}
    if q.strip():
        query = {"$and": [query, student_search(state.db, q)]}
    rows = list(state.db.user.find(query).sort("_id", -1).limit(PAGE + 1))
    page = rows[:PAGE]
    audit(state, actor, "staff.list", "staff")
    return {
        "items": [view(user) for user in page],
        "next": str(page[-1]["_id"]) if len(rows) > PAGE else None,
    }


@router.post("", status_code=201, response_model=Created)
def create(payload: Create, request: Request):
    state, actor = writer(request)
    match = HANDLE.fullmatch(payload.handle)
    if not match:
        raise problem(
            422,
            "handle_invalid",
            "Use adm_ or sup_ and 2 to 20 lowercase letters or digits.",
        )
    if match[1] != payload.account_type:
        raise problem(
            422, "handle_type_mismatch", "The handle must start with the account type."
        )
    invite = new_invite()
    uid = ObjectId()
    try:
        state.db.user.insert_one(
            {
                "_id": uid,
                "nickname": payload.handle,
                "account_type": payload.account_type,
                "name": payload.name,
                "surname": payload.surname,
                "campus": None,
                "is_verified": False,
                "verifications": [],
                "communities": [],
                "created_at": now(),
                "created_by": actor,
                **invite,
            }
        )
    except DuplicateKeyError:
        raise problem(409, "handle_taken", "This handle is already taken.") from None
    audit(
        state,
        actor,
        "staff.create",
        uid,
        subject=uid,
        account_type=payload.account_type,
        reason=payload.reason,
    )
    return {"id": str(uid), "nickname": payload.handle, **link(state, invite)}


@router.patch("/{key}", response_model=Item, response_model_exclude_unset=True)
def update(key: str, payload: Change, request: Request):
    state, actor = writer(request)
    user = account(state.db, key)
    values = payload.model_dump(exclude_none=True, exclude={"reason"})
    changed = {k: v for k, v in values.items() if (user.get(k) or "") != v}
    if changed:
        state.db.user.update_one({"_id": user["_id"]}, {"$set": changed})
        # Which fields, never the names themselves: the history holds no personal data.
        audit(
            state,
            actor,
            "staff.update",
            user["_id"],
            subject=user["_id"],
            fields=sorted(changed),
            reason=payload.reason,
        )
    return view({**user, **changed})


@router.post("/{key}/invite", response_model=Link)
def reissue(key: str, payload: Invite, request: Request):
    """A new link; the old one stops working. `unlink` is for a lost Telegram."""
    state, actor = writer(request)
    db = state.db
    user = account(db, key)
    uid = user["_id"]
    if payload.unlink:
        if global_role(state, uid):
            raise HTTPException(
                403, "Manage administrator identities through deployment settings"
            )
        audit(
            state,
            actor,
            "staff.request.unlink",
            uid,
            subject=uid,
            reason=payload.reason,
        )
        # Before the identity changes: a failure leaves the account as it was.
        sessions.end_all(state, user, apps=True)
        revoke_factors(state, user, request, actor)
    elif user.get("telegram_id") or user.get("is_verified"):
        # Someone already uses this account: their sessions and passkeys must end first.
        raise problem(
            409, "telegram_linked", "Telegram is linked. Unlink it to send a new link."
        )
    invite = new_invite()
    if not db.user.update_one(
        {
            "_id": uid,
            "telegram_id": user.get("telegram_id"),
            "invite_otp": user.get("invite_otp"),
        },
        {
            # The bot accepts a link, and checks its date, only while not verified.
            "$set": {**invite, "is_verified": False},
            "$unset": {
                "telegram_id": "",
                "telegram_username": "",
                "bot_blocked_at": "",
            },
        },
    ).matched_count:
        raise problem(409, "account_changed", "This account changed. Reload.")
    if payload.unlink:
        cancel_requests(db, user, ["auth", "migration"])
        refresh_communities(db, uid)
    audit(
        state,
        actor,
        "staff.invite",
        uid,
        subject=uid,
        unlink=payload.unlink,
        reason=payload.reason,
    )
    return link(state, invite)
