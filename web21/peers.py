"""Opt-in exact peer lookup and student-safe community projections."""

import re
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, StrictBool

from .onboarding import limited
from .public_profile import get_settings
from .sessions import current

router = APIRouter(prefix="/api/peers")


class Visibility(BaseModel):
    model_config = ConfigDict(extra="forbid")
    visible: StrictBool = False


class Peer(BaseModel):
    nickname: str
    profile_url: str | None = None


def public_permalink(value):
    if (
        isinstance(value, str)
        and re.fullmatch(r"https://t\.me/[A-Za-z][A-Za-z0-9_]{4,31}", value)
        and value.rsplit("/", 1)[-1].lower() != "joinchat"
    ):
        return value
    return None


class Chat(BaseModel):
    id: str
    title: str
    url: str | None = None
    campuses: list[str] | None = None


class Membership(BaseModel):
    id: str
    title: str
    joined_at: datetime | None = None


class Category(BaseModel):
    category: str
    chats: list[Chat]


@router.get("/visibility", response_model=Visibility)
def visibility(request: Request):
    uid = current(request)[2]["_id"]
    row = request.app.state.db.web_peer_visibility.find_one({"_id": uid}) or {}
    return Visibility(visible=row.get("visible") is True)


@router.patch("/visibility", response_model=Visibility)
def update_visibility(payload: Visibility, request: Request):
    uid = current(request)[2]["_id"]
    request.app.state.db.web_peer_visibility.update_one(
        {"_id": uid}, {"$set": {"visible": payload.visible}}, upsert=True
    )
    return payload


@router.get("", response_model=list[Peer])
def lookup(request: Request, q: str = Query(min_length=1, max_length=33)):
    user = current(request)[2]
    state = request.app.state
    limited(state, "peer-search:" + str(user["_id"]), 2)
    field = "telegram_username" if q.startswith("@") else "nickname"
    value = q[1:] if q.startswith("@") else q
    pattern = (
        r"[a-zA-Z0-9_]{1,32}" if field == "telegram_username" else r"[a-zA-Z]{1,8}"
    )
    if not re.fullmatch(pattern, value):
        raise HTTPException(422, "Use an exact school login or @username")
    db = state.db
    # Limit disclosure even if legacy records contain duplicate usernames.
    matches = db.user.find(
        {
            field: {"$regex": "^" + re.escape(value) + "$", "$options": "i"},
            "is_verified": True,
        },
        {"_id": 1, "nickname": 1},
    )
    results = []
    for row in matches:
        if not db.web_peer_visibility.find_one({"_id": row["_id"], "visible": True}):
            continue
        nickname = row.get("nickname")
        if not nickname or not re.fullmatch(r"[a-zA-Z]{1,8}", nickname):
            continue
        results.append(
            Peer(
                nickname=nickname,
                profile_url=f"/@{nickname}"
                if get_settings(db, row["_id"]).enabled
                else None,
            )
        )
        if len(results) == 1:
            break
    return results


@router.get("/chats", response_model=list[Membership])
def chats(request: Request):
    uid = current(request)[2]["_id"]
    db = request.app.state.db
    result = []
    for membership in db.community_membership.find(
        {"user_id": uid, "is_current": True}
    ):
        row = db.chat.find_one(
            {"community_id": membership["community_id"]},
            {"community_id": 1, "title": 1},
        )
        if row:
            result.append(
                Membership(
                    id=row["community_id"],
                    title=row.get("title") or "Telegram group",
                    joined_at=membership.get("joined_at"),
                )
            )
    return result


@router.get("/useful", response_model=list[Category], response_model_exclude_none=True)
def useful(request: Request):
    current(request)
    db = request.app.state.db
    memberships = {}
    campuses = {}
    for group in db.web_community_groups.find():
        name = group.get("name")
        if isinstance(name, str) and name.strip():
            for key in group.get("community_ids", []):
                memberships.setdefault(key, set()).add(name)
                if group.get("kind") == "campus":
                    campuses.setdefault(key, set()).add(name)
    groups = {}
    for row in db.chat.find(
        {"listed": True},
        {"community_id": 1, "title": 1, "category": 1, "public_url": 1},
    ):
        key = row.get("community_id")
        if not key:
            continue
        categories = memberships.get(key)
        if not categories:
            category = row.get("category")
            if not isinstance(category, str) or not category.strip():
                continue
            categories = (category,)
        chat = Chat(
            id=key,
            title=row.get("title") or "Telegram group",
            url=public_permalink(row.get("public_url")),
            campuses=sorted(campuses[key]) if key in campuses else None,
        )
        for category in categories:
            groups.setdefault(category, []).append(chat)
    return [Category(category=key, chats=groups[key]) for key in sorted(groups)]
