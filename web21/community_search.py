"""Community search, links, visibility and logos, and student suggestions."""

import base64
import json
from datetime import timedelta
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Path, Query, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

from .administration import Input, audit, matching, operator, problem, revision
from .communities import (
    PUBLISHED,
    inside,
    link_kind,
    member_of,
    presented,
    public_permalink,
    role,
    visible_query,
)
from .developers import image
from .directory import throttle
from .onboarding import limited
from .peers import FIELDS, Published, translations
from .photos import clean_photo
from .sessions import current, now

router = APIRouter(prefix="/api")
COMMUNITIES = "/communities"
# A logo is stored at LOGO_PREFIX + name and shown at LOGOS + name.
LOGOS = "/api/icons/communities/"
LOGO_PREFIX = "profiles/icons/communities/"
PAGE = 20
DAILY_SUGGESTIONS = 5


class Community(Published):
    id: str
    title: str
    description: str
    category: str | None = None
    names: dict[str, str] | None = None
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


def listed_communities(state, uid):
    """Same visibility as the useful-chats list, with group labels attached."""
    db = state.db
    mine = member_of(db, uid)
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
    for row in db.chat.find(visible_query(state, uid, mine), FIELDS):
        key = row["community_id"]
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
                "campuses": sorted(campuses.get(key, [])),
                **presented(state, uid, row, mine),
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


@router.get(COMMUNITIES + "/search", response_model=Page)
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
    for item, labels in listed_communities(state, uid):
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


@router.post(COMMUNITIES + "/suggestions", status_code=201)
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


def not_found():
    return problem(404, "community_not_found", "Community not found.")


def visible(state, uid, key):
    """The community and the student's memberships; hidden ones look unknown."""
    mine = member_of(state.db, uid)
    row = state.db.chat.find_one(
        {"$and": [{"community_id": key}, visible_query(state, uid, mine)]}
    )
    if not row:
        raise not_found()
    return row, mine


def editable(request, key, *, managers=False):
    state, actor = operator(request, required=False)
    row, _ = visible(state, actor, key)
    access = role(state, actor, row)
    if not access or (access == "manager" and not managers):
        raise problem(
            403, "community_permission_required", "Only the owner can change this."
        )
    return state, actor, row


class Link(BaseModel):
    url: str


class Settings(Published):
    """What a community publishes now; `revision` goes into the next change."""

    has_link: bool
    revision: str


def published(state, actor, row):
    return Settings(
        **presented(state, actor, row, member_of(state.db, actor)),
        has_link=bool(row.get("telegram_link")),
        revision=revision(row, PUBLISHED),
    )


@router.get(COMMUNITIES + "/{key}/link", response_model=Link)
def link(key: str, request: Request):
    """The only answer that carries a private Telegram link."""
    state = request.app.state
    uid = current(request)[2]["_id"]
    row, mine = visible(state, uid, key)
    url = row.get("telegram_link")
    if not url:
        raise not_found()
    if not (
        inside(state, uid, row, mine)
        or (row.get("visibility") == "public" and public_permalink(url))
    ):
        raise problem(
            403, "community_link_restricted", "Only members can open this link."
        )
    return Link(url=url)


class Visibility(Input):
    visibility: Literal["public", "private"]
    revision: str = Field(max_length=64)


class TelegramLink(Input):
    # Validated in the handler: a refusal must name its reason, not the link.
    url: str | None
    revision: str = Field(max_length=64)


def publish(state, actor, row, seen, values):
    """Save a new visibility or link unless either changed since it was read."""
    if seen != revision(row, PUBLISHED):
        raise stale()
    after = {**row, **values}
    if (
        after.get("visibility") == "public"
        and link_kind(after.get("telegram_link")) == "invite"
    ):
        raise problem(
            422,
            "private_link_on_public",
            "A public community needs a public Telegram link.",
        )
    if not state.db.chat.update_one(
        {"_id": row["_id"], **matching(row, PUBLISHED)}, {"$set": values}
    ).matched_count:
        raise stale()
    return published(state, actor, after)


def stale():
    return problem(
        409, "stale_revision", "This changed after you opened it. Reload and check."
    )


@router.post(COMMUNITIES + "/{key}/visibility", response_model=Settings)
def set_visibility(key: str, payload: Visibility, request: Request):
    state, actor, row = editable(request, key)
    result = publish(
        state, actor, row, payload.revision, {"visibility": payload.visibility}
    )
    audit(
        state,
        actor,
        "community.visibility",
        key,
        before_visibility=row.get("visibility", "private"),
        after_visibility=payload.visibility,
    )
    return result


@router.put(COMMUNITIES + "/{key}/telegram-link", response_model=Settings)
def set_telegram_link(key: str, payload: TelegramLink, request: Request):
    state, actor, row = editable(request, key)
    kind = link_kind(payload.url)
    if payload.url is not None and kind is None:
        raise problem(
            422,
            "invalid_telegram_link",
            "Use a link like https://t.me/name or https://t.me/+invite.",
        )
    result = publish(
        state, actor, row, payload.revision, {"telegram_link": payload.url}
    )
    # The kind only: audit entries must not hold a private link.
    audit(state, actor, "community.telegram_link", key, link=kind or "none")
    return result


def replace_logo(state, actor, row, name):
    """Point the community to a stored logo, or to none, and drop the old file."""
    logo = LOGOS + name if name else None
    old = state.db.chat.find_one_and_update(
        {"_id": row["_id"]}, {"$set": {"logo": logo}}
    )
    if old and old.get("logo"):
        state.s3.delete_object(
            Bucket=state.settings.s3_bucket,
            Key=LOGO_PREFIX + old["logo"].removeprefix(LOGOS),
        )
    audit(state, actor, "community.logo", row["community_id"], removed=not name)
    return published(state, actor, {**row, "logo": logo})


@router.put(COMMUNITIES + "/{key}/logo", response_model=Settings)
def set_logo(key: str, request: Request, file: UploadFile):
    state, actor, row = editable(request, key, managers=True)
    limited(state, "community-logo:" + str(actor), 3)
    name = f"{uuid4()}.jpg"
    state.s3.put_object(
        Bucket=state.settings.s3_bucket,
        Key=LOGO_PREFIX + name,
        ContentType="image/jpeg",
        Body=clean_photo(file.file.read(5 * 1024 * 1024 + 1)),
    )
    return replace_logo(state, actor, row, name)


@router.delete(COMMUNITIES + "/{key}/logo", response_model=Settings)
def remove_logo(key: str, request: Request):
    return replace_logo(*editable(request, key, managers=True), None)


@router.get("/icons/communities/{name}")
def load_logo(request: Request, name: str = Path(pattern=r"^[A-Za-z0-9-]{1,64}\.jpg$")):
    state = request.app.state
    # An image request cannot name its account, so any signed-in one counts.
    accounts = current(request)[1].values()
    if not any(
        state.db.chat.find_one(
            {
                "$and": [
                    {"logo": LOGOS + name},
                    visible_query(state, user["_id"], member_of(state.db, user["_id"])),
                ]
            },
            {"_id": 1},
        )
        for user in accounts
    ):
        raise problem(404, "logo_not_found", "Logo not found.")
    return image(state, LOGO_PREFIX + name)
