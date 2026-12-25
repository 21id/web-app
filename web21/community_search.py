"""Community search and student suggestions."""

import base64
import json
from datetime import timedelta
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

from .directory import throttle
from .peers import public_permalink, translations
from .sessions import current, now

router = APIRouter(prefix="/api/communities")
PAGE = 20
DAILY_SUGGESTIONS = 5


class Community(BaseModel):
    id: str
    title: str
    description: str
    category: str | None = None
    names: dict[str, str] | None = None
    url: str | None = None
    campuses: list[str]


class Page(BaseModel):
    items: list[Community]
    next: str | None = None


class Suggestion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=100)
    link: HttpUrl
    note: str = Field("", max_length=1000)

    @field_validator("link")
    @classmethod
    def https_only(cls, value: HttpUrl):
        if value.scheme != "https" or value.username or value.password:
            raise ValueError("Use an HTTPS link without credentials")
        return value


def listed_communities(db, uid):
    """Same visibility as the useful-chats list, with group labels attached."""
    mine = set(
        db.community_membership.distinct(
            "community_id", {"user_id": uid, "is_current": True}
        )
    )
    categories, campuses = {}, {}
    for group in db.web_community_groups.find().sort("name", 1):
        name = group.get("name")
        if not (isinstance(name, str) and name.strip()):
            continue
        for key in group.get("community_ids", []):
            if group.get("kind") == "campus":
                campuses.setdefault(key, []).append(name)
            else:
                categories.setdefault(key, []).append((name, translations(group)))
    fields = dict.fromkeys(
        ("community_id", "title", "category", "description", "public_url", "listed"), 1
    )
    for row in db.chat.find({"listed": {"$ne": False}}, fields):
        key = row.get("community_id")
        url = public_permalink(row.get("public_url"))
        listed = row.get("listed")
        if not key or not (listed is True or (listed is None and (url or key in mine))):
            continue
        labels = categories.get(key, [])
        if not labels and (category := (row.get("category") or "").strip()):
            labels = [(category, None)]
        yield (
            {
                "id": key,
                "title": row.get("title") or "Telegram group",
                "description": row.get("description") or "",
                "category": labels[0][0] if labels else None,
                "names": labels[0][1] if labels else None,
                "url": url,
                "campuses": sorted(campuses.get(key, [])),
            },
            labels,
        )


def order(item):
    return [item["title"].casefold(), item["id"]]


def encode_cursor(item):
    return base64.urlsafe_b64encode(json.dumps(order(item)).encode()).decode()


def decode_cursor(cursor):
    try:
        title, key = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        if isinstance(title, str) and isinstance(key, str):
            return [title, key]
    except ValueError, TypeError:
        pass
    raise HTTPException(422, {"code": "invalid_cursor", "message": "Refresh the list."})


@router.get("/search", response_model=Page)
def search(
    request: Request,
    q: str = Query("", max_length=80),
    category: str | None = Query(None, max_length=100),
    campus: str | None = Query(None, max_length=100),
    after: str | None = Query(None, max_length=600),
):
    uid = current(request)[2]["_id"]
    state = request.app.state
    throttle(state, f"community-search:{uid}", 1)
    words = q.casefold().split()
    position = decode_cursor(after) if after else None
    found = []
    for item, labels in listed_communities(state.db, uid):
        if position and order(item) <= position:
            continue
        if category and category not in (name for name, _ in labels):
            continue
        if campus and campus not in item["campuses"]:
            continue
        text = " ".join(
            [item["title"], item["description"]]
            + [
                value
                for name, names in labels
                for value in (name, *(names or {}).values())
            ]
        ).casefold()
        if all(word in text for word in words):
            found.append(item)
    found.sort(key=order)
    more = len(found) > PAGE
    return {
        "items": found[:PAGE],
        "next": encode_cursor(found[PAGE - 1]) if more else None,
    }


@router.post("/suggestions", status_code=201)
def suggest(payload: Suggestion, request: Request):
    uid = current(request)[2]["_id"]
    state = request.app.state
    db = state.db
    throttle(state, f"community-suggestion:{uid}", 10)
    recent = {"user_id": uid, "created_at": {"$gt": now() - timedelta(days=1)}}
    if db.community_suggestions.count_documents(recent) >= DAILY_SUGGESTIONS:
        raise HTTPException(
            429,
            {
                "code": "suggestion_limit",
                "message": "You've sent enough suggestions for today.",
            },
        )
    row = {
        "_id": str(uuid4()),
        "user_id": uid,
        **payload.model_dump(mode="json"),
        "status": "pending",
        "reviewed_by": None,
        "reason": None,
        "created_at": now(),
        "reviewed_at": None,
    }
    db.community_suggestions.insert_one(row)
    return {"id": row["_id"], "status": row["status"]}
