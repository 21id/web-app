"""Student-safe community projections."""

import re
from datetime import datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel

from .sessions import current

router = APIRouter(prefix="/api/peers")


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
    group_id: str | None = None
    names: dict[str, str] | None = None
    kind: str | None = None


OTHER = Category(
    category="Other communities",
    chats=[],
    group_id="other-communities",
    kind="other",
    names={
        "en": "Other communities",
        "ru": "Другие сообщества",
        "uz": "Boshqa hamjamiyatlar",
    },
)


def translations(group):
    value = group.get("names")
    if not isinstance(value, dict):
        return None
    result = {
        lang: value[lang].strip()
        for lang in ("en", "ru", "uz")
        if isinstance(value.get(lang), str) and value[lang].strip()
    }
    return result or None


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
    uid = current(request)[2]["_id"]
    db = request.app.state.db
    mine = {
        m.get("community_id")
        for m in db.community_membership.find({"user_id": uid, "is_current": True})
    }
    memberships = {}
    campuses = {}
    definitions = {}
    for group in db.web_community_groups.find():
        name = group.get("name")
        if not (isinstance(name, str) and name.strip()):
            continue
        gid = str(group["_id"])
        kind = group.get("kind")
        definitions[gid] = Category(
            category=name,
            chats=[],
            group_id=gid,
            names=translations(group),
            kind=kind if isinstance(kind, str) else None,
        )
        for key in group.get("community_ids", []):
            memberships.setdefault(key, set()).add(gid)
            if kind == "campus":
                campuses.setdefault(key, set()).add(name)
    groups = {}
    for row in db.chat.find(
        {"listed": {"$ne": False}},
        {
            "community_id": 1,
            "title": 1,
            "category": 1,
            "public_url": 1,
            "listed": 1,
        },
        # Creation order, whichever index the filter uses.
        sort=[("_id", 1)],
    ):
        key = row.get("community_id")
        url = public_permalink(row.get("public_url"))
        listed = row.get("listed")
        if not key or not (listed is True or (listed is None and (url or key in mine))):
            continue
        chat = Chat(
            id=key,
            title=row.get("title") or "Telegram group",
            url=url,
            campuses=sorted(campuses[key]) if key in campuses else None,
        )
        if key in memberships:
            targets = [(gid, definitions[gid]) for gid in memberships[key]]
        else:
            category = row.get("category")
            if isinstance(category, str) and category.strip():
                targets = [(None, Category(category=category, chats=[]))]
            else:
                targets = [(OTHER.group_id, OTHER)]
        for gid, definition in targets:
            groups.setdefault((definition.category, gid or ""), (definition, []))[
                1
            ].append(chat)
    return [
        definition.model_copy(update={"chats": chats})
        for _, (definition, chats) in sorted(groups.items(), key=lambda item: item[0])
    ]
