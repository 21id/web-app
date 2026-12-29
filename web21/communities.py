"""Community permissions are checked on each read and mutation.

`visibility` is the only publication switch. The older `is_public`, `listed`,
`public_url` and `join_link` stay stored for a rollback and are no longer read.
"""

import re
import secrets
from collections import Counter
from datetime import timedelta
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import Field

from .administration import (
    Input,
    Manager,
    audit,
    changes,
    events,
    global_role,
    names,
    next_offset,
    offset,
    operator,
    person,
    revision,
    set_manager,
)
from .onboarding import digest, limited
from .sessions import now

router = APIRouter(prefix="/api/admin/communities")
USERNAME = re.compile(r"https://t\.me/[A-Za-z][A-Za-z0-9_]{4,31}")
INVITE = re.compile(r"https://t\.me/(?:\+|joinchat/)[A-Za-z0-9_-]{16,64}")
STAFF = ("owner_id", "manager_ids", "telegram_manager_ids")
# What an owner decides on; an edit must send back the revision it was based on.
PUBLISHED = ("visibility", "telegram_link")


def link_kind(value) -> Literal["username", "invite"] | None:
    """`username` links are public; anyone holding an `invite` can join."""
    if not isinstance(value, str):
        return None
    if INVITE.fullmatch(value):
        return "invite"
    if USERNAME.fullmatch(value) and value.rsplit("/", 1)[-1].lower() != "joinchat":
        return "username"
    return None


def public_permalink(value):
    return value if link_kind(value) == "username" else None


def member_of(db, uid):
    return set(
        db.community_membership.distinct(
            "community_id", {"user_id": uid, "is_current": True}
        )
    )


def visible_query(state, uid, mine):
    """Communities this student may find. A row without `visibility` is private."""
    query: dict = {"community_id": {"$type": "string", "$ne": ""}}
    if not global_role(state, uid):
        query["$or"] = [
            {"visibility": "public"},
            {"community_id": {"$in": list(mine)}},
            *({field: uid} for field in STAFF),
        ]
    return query


def inside(state, uid, row, mine):
    """Members and staff. Being a global administrator does not make one of them."""
    return row["community_id"] in mine or bool(role(state, uid, row, assigned=True))


def presented(state, uid, row, mine):
    """The published part of a community; a private link is reduced to its state."""
    public = row.get("visibility") == "public"
    link = row.get("telegram_link")
    url = public_permalink(link) if public else None
    return {
        "visibility": "public" if public else "private",
        "link": "none"
        if not link
        else "open"
        if url or inside(state, uid, row, mine)
        else "request",
        "url": url,
        "logo_url": row.get("logo"),
    }


def role(state, actor, row, *, assigned=False):
    if not assigned and global_role(state, actor):
        return "admin"
    if row.get("owner_id") == actor:
        return "owner"
    if actor in row.get("manager_ids", []) or actor in row.get(
        "telegram_manager_ids", []
    ):
        return "manager"
    return ""


def may_restrict(state, actor, row):
    """Delete-only Telegram administrators must not steer bans or the join check."""
    return role(state, actor, row) in ("admin", "owner") or any(
        actor in row.get(k, []) for k in ("manager_ids", "telegram_restrict_ids")
    )


def get(request, key, owner=False, *, scope=None):
    state, actor = operator(request, required=scope == "global")
    row = state.db.chat.find_one({"community_id": key})
    access = role(state, actor, row or {}, assigned=scope == "assigned")
    if not row or not access or (owner and access == "manager"):
        raise HTTPException(403, "Community permission required")
    return state, actor, row


class Draft(Input):
    title: str = Field(min_length=1, max_length=100)


@router.post("")
def create(payload: Draft, request: Request):
    state, actor = operator(request, required=False)
    if not current_linked(state, actor):
        raise HTTPException(409, "Link your Telegram account first")
    limited(state, "community:" + str(actor), 10)
    key = str(uuid4())
    state.db.community_drafts.insert_one(
        {
            "_id": key,
            "owner_id": actor,
            "title": payload.title,
            "created_at": now(),
            "expires_at": now() + timedelta(hours=1),
        }
    )
    audit(state, actor, "community.create", key)
    return attach(key, request)


def current_linked(state, actor):
    return state.db.user.find_one({"_id": actor, "telegram_id": {"$type": "number"}})


@router.post("/{key}/attach")
def attach(key: str, request: Request):
    state, actor = operator(request, required=False)
    if not state.db.community_drafts.find_one(
        {"_id": key, "owner_id": actor, "expires_at": {"$gt": now()}}
    ):
        raise HTTPException(404, "Create a community first")
    token = "c_" + secrets.token_urlsafe(24)
    limited(state, "community-attach:" + key, 5)
    state.db.community_attach.delete_many({"community_id": key})
    state.db.community_attach.insert_one(
        {
            "_id": digest(token),
            "community_id": key,
            "user_id": actor,
            "expires_at": now() + timedelta(minutes=10),
        }
    )
    return {
        "url": f"https://t.me/{state.settings.bot_username}?startgroup={token}&admin=invite_users+delete_messages+restrict_members+promote_members+manage_topics"
    }


@router.get("")
def listing(
    request: Request,
    scope: Literal["assigned", "global"] | None = None,
    q: str = Query("", max_length=100),
    after: str = "",
    limit: int = Query(100, ge=1, le=100),
):
    state, actor = operator(request, required=scope == "global")
    db = state.db
    query = (
        {}
        if scope != "assigned" and global_role(state, actor)
        else {"$or": [{k: actor} for k in STAFF]}
    )
    query = {**query, "community_id": {"$type": "string", "$ne": ""}}
    if q.strip():
        query["title"] = {"$regex": re.escape(q.strip()), "$options": "i"}
    start = offset(after)
    found = list(
        db.chat.find(query)
        .sort([("title", 1), ("_id", 1)])
        .skip(start)
        .limit(limit + 1)
    )
    rows = [
        {
            "id": r["community_id"],
            "title": r.get("title") or "Telegram group",
            "role": role(state, actor, r, assigned=scope == "assigned"),
            "visibility": r.get("visibility", "private"),
            "logo_url": r.get("logo"),
        }
        for r in found[:limit]
    ]
    former = [
        {
            "id": m["community_id"],
            "title": (db.chat.find_one({"community_id": m["community_id"]}) or {}).get(
                "title"
            )
            or "Former community",
            "opt_in": m.get("announcements_opt_in", False),
        }
        for m in db.community_membership.find({"user_id": actor, "is_current": False})
    ]
    drafts = [
        dict(id=r["_id"], title=r["title"])
        for r in db.community_drafts.find(
            {"owner_id": actor, "expires_at": {"$gt": now()}}
        )
    ]
    return dict(
        rows=rows,
        former=former,
        drafts=drafts,
        next=next_offset(start, limit, found),
    )


class Subscription(Input):
    enabled: bool


@router.post("/{key}/subscription")
def subscribe(key: str, payload: Subscription, request: Request):
    state, actor = operator(request, required=False)
    if not state.db.community_membership.update_one(
        {"community_id": key, "user_id": actor, "is_current": False},
        {"$set": {"announcements_opt_in": payload.enabled}},
    ).matched_count:
        raise HTTPException(404, "No former membership")
    audit(state, actor, "community.subscription", key, enabled=payload.enabled)


def audience(db, key, former):
    query = {"community_id": key, "is_current": not former}
    if former:
        query["announcements_opt_in"] = True
    ids = db.community_membership.distinct("user_id", query)
    return db.user.count_documents(
        {"_id": {"$in": ids}, "is_verified": True, "telegram_id": {"$type": "number"}}
    )


class Rules(Input):
    anti_bots: bool = False
    anti_spam: bool = False
    delete_service_messages: bool = False
    captcha: bool = False
    captcha_timeout: int = Field(120, ge=30, le=600)
    warn_limit: int = Field(3, ge=1, le=20)
    warn_action: Literal["mute", "kick", "ban"] = "mute"


class Policy(Draft):
    description: str = Field("", max_length=1000)
    id_topic_id: int | None = Field(None, gt=0)
    intensive_allowed: bool = False
    core_allowed: bool = True
    is_configured: bool = True
    category: str = Field("", max_length=80)
    moderation: Rules = Rules()


@router.get("/{key}")
def detail(
    key: str, request: Request, scope: Literal["assigned", "global"] | None = None
):
    state, actor, row = get(request, key, scope=scope)
    db = state.db
    ids = db.community_membership.distinct(
        "user_id", {"community_id": key, "is_current": True}
    )
    campus = Counter(
        (u.get("campus") or {}).get("short_name") or "Unknown"
        for u in db.user.find({"$or": [{"_id": {"$in": ids}}, {"communities": key}]})
    )
    settings = {k: row[k] for k in Policy.model_fields if row.get(k) is not None}
    settings.setdefault("title", "Telegram group")
    history = []
    for col in [
        db.community_moderation,
        db.community_announcement,
        db.community_membership_event,
    ]:
        for r in col.find({"community_id": key}).sort("created_at", -1).limit(25):
            event = events([r])[0]
            event.setdefault("action", r.get("audience", "membership"))
            if r.get("user_id"):
                event["target"] = ", ".join(names(db, [r["user_id"]]))
            history.append(event)
    audit(state, actor, "community.view", key)
    return dict(
        role=role(state, actor, row, assigned=scope == "assigned"),
        settings=Policy.model_validate(settings),
        **presented(state, actor, row, member_of(db, actor)),
        has_link=bool(row.get("telegram_link")),
        revision=revision(row, PUBLISHED),
        managers=names(db, row.get("manager_ids", [])),
        automatic=names(db, row.get("telegram_manager_ids", [])),
        campus=campus,
        current=audience(db, key, False),
        former=audience(db, key, True),
        history=history,
    )


@router.post("/{key}/manager")
def manager(key: str, payload: Manager, request: Request):
    state, actor, row = get(request, key, True)
    set_manager(state, actor, state.db.chat, row, payload)


@router.post("/{key}/settings")
def configure(key: str, payload: Policy, request: Request):
    state, actor, row = get(request, key)
    values = payload.model_dump()
    if role(state, actor, row) == "manager":
        values = {"moderation": values["moderation"]}
    if not may_restrict(state, actor, row):
        stored = Rules.model_validate(row.get("moderation", {})).model_dump()
        if any(
            values["moderation"][k] != stored[k]
            for k in stored
            if k.startswith(("captcha", "warn_"))
        ):
            raise HTTPException(403, "Restrict members permission required")
    if not global_role(state, actor):
        values.pop("category", None)
    state.db.chat.update_one({"_id": row["_id"]}, {"$set": values})
    # Free text and rule objects are recorded as changed, not copied.
    plain = {k: v for k, v in values.items() if isinstance(v, (bool, int))}
    audit(
        state,
        actor,
        "community.settings",
        key,
        fields=sorted(k for k, v in values.items() if row.get(k) != v),
        **changes(row, plain),
    )


class Moderation(Input):
    nickname: str = Field(pattern=r"^@?[a-zA-Z0-9_]{1,32}$")
    action: Literal["warn", "ban", "unban", "mute", "unmute", "promote", "demote"]
    duration_seconds: int = Field(3600, ge=60, le=31536000)
    reason: str = Field(min_length=2, max_length=250)
    permissions: list[
        Literal[
            "can_delete_messages",
            "can_restrict_members",
            "can_invite_users",
            "can_pin_messages",
            "can_manage_topics",
        ]
    ] = []


@router.post("/{key}/moderate")
def moderate(key: str, payload: Moderation, request: Request):
    state, actor, row = get(request, key, payload.action in ("promote", "demote"))
    uid = person(state.db, payload.nickname)
    target = role(state, uid, row)
    if (
        uid == actor
        or target in ("admin", "owner")
        or (target and role(state, actor, row) == "manager")
    ):
        raise HTTPException(403, "Cannot moderate this member")
    if payload.action not in ("unban", "unmute") and not (
        state.db.community_membership.find_one(
            {"community_id": key, "user_id": uid, "is_current": True}
        )
        or state.db.user.find_one({"_id": uid, "communities": key})
    ):
        raise HTTPException(409, "Student is not an active member")
    limited(state, "mod:" + str(actor), 2)
    state.db.community_moderation.insert_one(
        dict(
            community_id=key,
            user_id=uid,
            actor_id=actor,
            actor_is_admin=global_role(state, actor),
            status="pending",
            created_at=now(),
            **payload.model_dump(exclude={"nickname"}),
        )
    )
    audit(state, actor, "community." + payload.action, key, subject=uid)


class Announcement(Input):
    text: str = Field(min_length=1, max_length=3000)
    audience: Literal["current", "former"]
    confirmed_count: int = Field(gt=0)


@router.post("/{key}/announce")
def announce(key: str, payload: Announcement, request: Request):
    state, actor, _ = get(request, key)
    if audience(state.db, key, payload.audience == "former") != payload.confirmed_count:
        raise HTTPException(409, "Recipient count changed. Refresh and confirm again.")
    limited(state, "announcement:" + key, 300)
    state.db.community_announcement.insert_one(
        dict(
            community_id=key,
            actor_id=actor,
            actor_is_admin=global_role(state, actor),
            status="pending",
            created_at=now(),
            **payload.model_dump(),
        )
    )
    audit(state, actor, "community.announce", key, count=payload.confirmed_count)
