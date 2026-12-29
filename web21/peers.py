"""Student-safe community projections."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from .communities import STAFF, member_of, presented, visible_query
from .sessions import current

router = APIRouter(prefix="/api/peers")


class Published(BaseModel):
    visibility: Literal["public", "private"]
    link: Literal["open", "request", "none"] = Field(
        description="`open`: this student can read it at `/api/communities/{id}/link`"
    )
    url: str | None = Field(None, description="Link of a public community")
    logo_url: str | None = None


class Chat(Published):
    id: str
    title: str
    campuses: list[str] | None = None


class Membership(Published):
    id: str
    title: str
    joined_at: datetime | None = None


FIELDS = dict.fromkeys(
    (
        "community_id",
        "title",
        "description",
        "category",
        "visibility",
        "telegram_link",
        "logo",
        *STAFF,
    ),
    1,
)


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
    state = request.app.state
    db = state.db
    mine = member_of(db, uid)
    result = []
    for membership in db.community_membership.find(
        {"user_id": uid, "is_current": True}
    ):
        row = db.chat.find_one({"community_id": membership["community_id"]}, FIELDS)
        if row:
            result.append(
                Membership(
                    id=row["community_id"],
                    title=row.get("title") or "Telegram group",
                    joined_at=membership.get("joined_at"),
                    **presented(state, uid, row, mine),
                )
            )
    return result


@router.get("/useful", response_model=list[Category], response_model_exclude_none=True)
def useful(request: Request):
    uid = current(request)[2]["_id"]
    state = request.app.state
    db = state.db
    mine = member_of(db, uid)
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
        visible_query(state, uid, mine),
        FIELDS,
        # Creation order, whichever index the filter uses.
        sort=[("_id", 1)],
    ):
        key = row["community_id"]
        chat = Chat(
            id=key,
            title=row.get("title") or "Telegram group",
            campuses=sorted(campuses[key]) if key in campuses else None,
            **presented(state, uid, row, mine),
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
