"""Widgets of mini-apps on the main screen: registration, review, data and marketplace.

The page of a widget runs in a closed frame served by the app host. Its data always comes
through here, so the frame needs no network and an app gets only what the student allowed.
"""

import json
import re
import secrets
import time
from datetime import timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pymongo.errors import DuplicateKeyError
from redis.exceptions import RedisError

from . import (
    compatibility,
    developers,
    mini_apps,
    mini_launch,
    mini_runtime,
    widget_state,
)
from .administration import (
    Input,
    action_unavailable,
    audit,
    next_offset,
    offset,
    operator,
    problem,
    reason_required,
    revision_changed,
)
from .developers import Problem
from .onboarding import digest
from .review_items import difference, note
from .sessions import current, now

router = APIRouter(prefix="/api")
internal = APIRouter(
    prefix="/api/internal/mini", dependencies=[Depends(mini_runtime.runtime)]
)
PUBLIC = "/api/public/widgets"
Lang = mini_apps.Lang
Size = Literal["small", "wide", "large"]
SCOPE = r"^[A-Za-z0-9:._-]{1,80}$"
DATA_PATH = r"^/api/[A-Za-z0-9/_.-]{1,200}$"
# No widget asks its server more often than this, whoever presses refresh.
FLOOR = 60
KEEP = timedelta(hours=24)
# The lock outlives a failure, so a broken server is not asked by every reload.
LOCK_SECONDS = 20
CALLS_PER_MINUTE = 300
SESSION = timedelta(seconds=60)
PREVIEW = 3600


async def indexes(db):
    db.web_widgets.create_index([("app_id", 1), ("key", 1)], unique=True)
    db.web_widgets.create_index([("status", 1), ("submitted_at", 1)])
    db.web_widget_data.create_index("expires_at", expireAfterSeconds=0)
    db.web_widget_data.create_index([("user_id", 1), ("app_id", 1)])


# Registration by the app host


def texts(value, limit):
    if not value.get("en") or any(
        not text.strip() or len(text) > limit for text in value.values()
    ):
        raise ValueError(f"English text is required, at most {limit} characters")
    return value


class Manifest(BaseModel):
    """What the host checked already; checked again because this is what gets reviewed."""

    model_config = ConfigDict(extra="forbid")
    key: str = Field(pattern=r"^[a-z0-9-]{2,32}$")
    title: dict[Lang, str]
    description: dict[Lang, str]
    entry: str = Field(pattern=r"^[A-Za-z0-9_-][A-Za-z0-9/_.-]{0,200}\.html$")
    sizes: list[Size] = Field(min_length=1, max_length=3)
    refresh_seconds: int = Field(ge=0, le=86400)
    scopes: list[str] = Field(max_length=32)
    data: str | None = Field(None, pattern=DATA_PATH)
    open: str | None = Field(None, pattern=r'^/[^\s\\<>"#]{0,200}$')
    demo: Any
    hash: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("entry", "data", "open")
    @classmethod
    def _path(cls, value):
        """Stays where it says: no way up and no other host."""
        if value and (".." in value or "//" in value):
            raise ValueError("Use a plain path")
        return value

    @field_validator("title")
    @classmethod
    def _title(cls, value):
        return texts(value, 60)

    @field_validator("description")
    @classmethod
    def _description(cls, value):
        return texts(value, 200)

    @field_validator("refresh_seconds")
    @classmethod
    def _refresh(cls, value):
        if 0 < value < FLOOR:
            raise ValueError("At least a minute, or 0")
        return value

    @field_validator("scopes")
    @classmethod
    def _scopes(cls, value):
        if any(not re.fullmatch(SCOPE, scope) for scope in value):
            raise ValueError("Invalid permission")
        return value

    @field_validator("demo")
    @classmethod
    def _demo(cls, value):
        if value is None or len(json.dumps(value).encode()) > 64 * 1024:
            raise ValueError("Demo data is required and must be small")
        return value


class Registration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    app_id: UUID
    deployment: int = Field(ge=1)
    widgets: list[Manifest] = Field(max_length=6)

    @field_validator("widgets")
    @classmethod
    def _unique(cls, value):
        if len({widget.key for widget in value}) != len(value):
            raise ValueError("Every widget needs its own key")
        return value


@internal.post("/widgets", status_code=204)
def register(payload: Registration, request: Request):
    """The widgets of a new deployment. What students see changes only by a review."""
    db = request.app.state.db
    app = mini_apps.mini_app(db, payload.app_id)
    if not app:
        raise Problem(404, "app_not_found", "Application not found")
    for widget in payload.widgets:
        store(db, app["_id"], payload.deployment, widget)
    keys = [widget.key for widget in payload.widgets]
    gone = {
        "app_id": app["_id"],
        "key": {"$nin": keys},
        "deployment": {"$lt": payload.deployment},
    }
    # The owner took them out. A layout may still name an approved one, so it is kept.
    db.web_widgets.delete_many({**gone, "live": {"$exists": False}})
    db.web_widgets.update_many(gone, {"$set": {"retired": True, "status": "draft"}})


def store(db, app_id, deployment, widget: Manifest):
    content = widget.model_dump(exclude={"hash"})
    fresh = {
        "content": content,
        "hash": widget.hash,
        "deployment": deployment,
        "updated_at": now(),
    }
    key = {"app_id": app_id, "key": widget.key}
    row = db.web_widgets.find_one(key)
    if not row:
        try:
            db.web_widgets.insert_one(
                {"_id": str(uuid4()), **key, **fresh, "status": "draft"}
            )
        except DuplicateKeyError:
            raise Problem(409, "revision_changed", "Deploy again") from None
        return
    if row["deployment"] >= deployment:
        return
    update: dict = {"$set": fresh, "$unset": {"retired": ""}}
    live = row.get("live")
    if live and live["hash"] == widget.hash:
        # The same bytes in a newer version: nothing to review, and the old one is free.
        update["$set"] |= {"live.deployment": deployment, "status": "approved"}
        update["$unset"]["review_reason"] = ""
    elif row["hash"] != widget.hash:
        update["$set"]["status"] = "draft"
        update["$unset"]["review_reason"] = ""
    db.web_widgets.update_one(
        {"_id": row["_id"], "deployment": row["deployment"]}, update
    )


# What each side sees


def pick(values, lang):
    return values.get(lang) or values["en"]


def frame_url(state, app, deployment, key, *, preview=False):
    """The page to put into a frame. Unapproved versions need the signed address."""
    base = mini_apps.app_url(state.settings, {**app["mini"], "source": "hosted"})
    ref = str(deployment)
    if preview:
        expires = int(now().timestamp()) + PREVIEW
        ref += "." + mini_runtime.preview_token(
            state.settings.mini_runtime_token, app["_id"] + "|widget", expires
        )
    return f"{base}_21id/widget/{ref}/{key}"


def card(state, app, row, content, deployment, lang, *, preview=False):
    return {
        "id": row["_id"],
        "key": row["key"],
        "app": {
            "id": app["_id"],
            "name": app["name"],
            "icon_url": mini_apps.icon(app),
            "slug": app["mini"]["slug"],
        },
        "title": pick(content["title"], lang),
        "description": pick(content["description"], lang),
        "sizes": content["sizes"],
        "refresh_seconds": content["refresh_seconds"],
        "has_data": bool(content.get("data")),
        "open": content.get("open"),
        "frame_url": frame_url(state, app, deployment, row["key"], preview=preview),
    }


def allowed_apps(db, rows):
    ids = list({row["app_id"] for row in rows})
    return {app["_id"]: app for app in db.web_apps.find({"_id": {"$in": ids}})}


_catalogs: dict[str, tuple[float, dict]] = {}


def scope_texts(state, lang):
    """Anyone may open the marketplace, so auth-api is asked once a minute at most."""
    stamp, rows = _catalogs.get(lang, (0.0, {}))
    if time.monotonic() - stamp > 60 or not rows:
        try:
            rows = developers.catalog(state, lang)
        except HTTPException:
            return rows  # The old names, or the plain ids.
        _catalogs[lang] = (time.monotonic(), rows)
    return rows


def public_origins(settings):
    return (settings.mini_public_origin, f"https://{settings.mini_hosting_domain}")


def public_headers(request, response):
    """Readable by 21id.uz and the directory, without credentials."""
    origin = request.headers.get("Origin")
    if origin in public_origins(request.app.state.settings):
        response.headers["Access-Control-Allow-Origin"] = origin
    response.headers.add_vary_header("Origin")


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WidgetApp(Answer):
    id: str = Field(description="App id")
    name: str = Field(description="App name")
    icon_url: str = Field(description="Icon address, empty without an icon")
    slug: str = Field(description="Short name")


class WidgetScope(Answer):
    id: str = Field(description="Permission id")
    title: str = Field(description="Title in the chosen language")
    description: str = Field(description="What it allows")
    sensitive: bool = Field(description="Highlighted when asked")


class PublicWidget(Answer):
    id: str = Field(description="Widget id")
    key: str = Field(description="Short name inside the app")
    app: WidgetApp = Field(description="App it belongs to")
    title: str = Field(description="Title in the chosen language")
    description: str = Field(description="What it shows")
    sizes: list[Size] = Field(description="Sizes it supports")
    refresh_seconds: int = Field(description="Refresh interval, 0 when manual")
    has_data: bool = Field(description="Shows data of the student")
    open: str | None = Field(description="Page of the app it opens, or null")
    frame_url: str = Field(description="Page for a sandboxed frame")
    scopes: list[WidgetScope] = Field(description="Permissions it uses")
    demo: Any = Field(description="Invented data for the preview")


class PublicWidgets(Answer):
    items: list[PublicWidget] = Field(description="Approved widgets of listed apps")


EXAMPLE = {
    "items": [
        {
            "id": "5f0c1f0e-6f0b-4b8e-9a55-0a3f0b5f7c11",
            "key": "rooms",
            "app": {
                "id": "0b0f8a52-3a37-4f0b-8f0e-3d3a5f1c9d21",
                "name": "Room Planner",
                "icon_url": "",
                "slug": "rooms",
            },
            "title": "Free rooms",
            "description": "Study rooms that are free now.",
            "sizes": ["small", "wide"],
            "refresh_seconds": 300,
            "has_data": True,
            "open": "/rooms",
            "frame_url": "https://rooms.apps.example.org/_21id/widget/3/rooms",
            "scopes": [
                {
                    "id": "openid",
                    "title": "Sign in",
                    "description": "Your 21ID account",
                    "sensitive": False,
                }
            ],
            "demo": {"free": 4},
        }
    ]
}


@router.get(
    "/public/widgets",
    responses={
        200: {
            "model": PublicWidgets,
            "description": "Success",
            "content": {"application/json": {"example": EXAMPLE}},
        }
    },
)
def marketplace(request: Request, lang: Lang = "en"):
    """Every approved widget with its demo data. Nothing here leads to an app's server."""
    state = request.app.state
    rows = list(state.db.web_widgets.find(widget_state.visible(state.db)))
    apps = allowed_apps(state.db, rows)
    names = scope_texts(state, lang) if rows else {}
    issuer = state.settings.mini_issuer
    items = []
    for row in rows:
        app, live = apps[row["app_id"]], row["live"]
        item = card(state, app, row, live["content"], live["deployment"], lang)
        if item["app"]["icon_url"]:
            item["app"]["icon_url"] = issuer + item["app"]["icon_url"]
        item["scopes"] = [
            mini_apps.describe(names, scope, lang)
            for scope in live["content"]["scopes"]
        ]
        items.append({**item, "demo": live["content"]["demo"]})
    items.sort(key=lambda i: (i["app"]["name"].lower(), i["title"].lower()))
    return {"items": items}


# The owner


def managed(state, app, row, lang):
    return {
        **card(state, app, row, row["content"], row["deployment"], lang, preview=True),
        "scopes": row["content"]["scopes"],
        "demo": row["content"]["demo"],
        "status": row["status"],
        "submitted_at": row.get("submitted_at"),
        "reviewed_at": row.get("reviewed_at"),
        "review_reason": row.get("review_reason", ""),
        "live": bool(row.get("live")) and not row.get("retired"),
        "hidden": bool(row.get("hidden")),
        "hidden_reason": row.get("hidden_reason", ""),
        "retired": bool(row.get("retired")),
        "deployment": row["deployment"],
        "revision": row["hash"][:32],
    }


@router.get("/apps/{key}/widgets")
def own_widgets(key: UUID, request: Request, lang: Lang = "en"):
    state = request.app.state
    app = developers.own(request, key)
    rows = state.db.web_widgets.find({"app_id": app["_id"]}).sort("key", 1)
    return {"items": [managed(state, app, row, lang) for row in rows]}


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(max_length=64)


def reviewed(content):
    """What a reviewer reads, without the demo data, which may be long."""
    return {k: v for k, v in (content or {}).items() if k != "demo"}


def check_scopes(app, content):
    extra = set(content["scopes"]) - set(app["mini"]["scopes"]) - {"openid"}
    if extra:
        raise problem(
            422,
            "widget_scope_not_approved",
            "Add these permissions to the mini-app first: " + ", ".join(sorted(extra)),
        )


@router.post("/apps/{key}/widgets/{name}/submit")
def submit(
    key: UUID, name: str, payload: Submission, request: Request, lang: Lang = "en"
):
    state = request.app.state
    app = developers.own(request, key)
    row = state.db.web_widgets.find_one({"app_id": app["_id"], "key": name})
    if not row:
        raise Problem(404, "widget_not_found", "Widget not found")
    if app["status"] in ("suspended", "rejected"):
        raise Problem(409, "app_inactive", "This app is not active")
    if payload.revision != row["hash"][:32]:
        raise revision_changed()
    if row["status"] not in ("draft", "rejected") or row.get("retired"):
        raise Problem(409, "nothing_to_submit", "There is nothing new to review")
    check_scopes(app, row["content"])
    if not state.db.web_widgets.update_one(
        {"_id": row["_id"], "hash": row["hash"], "status": row["status"]},
        {
            "$set": {"status": "pending", "submitted_at": now()},
            "$unset": {"review_reason": ""},
        },
    ).matched_count:
        raise revision_changed()
    developers.audit(request, "app.widget.submit", app["_id"], widget=name)
    note(
        state.db,
        developers.actor(request),
        "widget.submit",
        row["_id"],
        app_id=app["_id"],
        **difference(
            reviewed((row.get("live") or {}).get("content")), reviewed(row["content"])
        ),
    )
    # The host must keep this version from now on.
    mini_apps.notify_host(state)
    return managed(state, app, state.db.web_widgets.find_one({"_id": row["_id"]}), lang)


# Administrators


def decisions(app, row):
    result = []
    if row["status"] == "pending":
        result += ["approve", "reject"] if mini_apps.listed(app) else ["reject"]
    if row.get("live"):
        result.append("show" if row.get("hidden") else "hide")
    return result


@router.get("/admin/widgets")
def review_list(
    request: Request,
    status: Literal["pending", "approved", "rejected", "draft"] | None = None,
    app: UUID | None = None,
    after: str = "",
    limit: int = Query(40, ge=1, le=100),
    lang: Lang = "en",
):
    state, actor = operator(request)
    db = state.db
    query = {
        **({"status": status} if status else {}),
        **({"app_id": str(app)} if app else {}),
    }
    start = offset(after)
    order = [("submitted_at", 1), ("_id", 1)]
    rows = list(db.web_widgets.find(query).sort(order).skip(start).limit(limit + 1))
    apps = allowed_apps(db, rows)
    audit(state, actor, "widgets.list", "widgets")
    items = []
    for row in rows[:limit]:
        parent = apps.get(row["app_id"])
        if parent and parent.get("mini"):
            live = row.get("live")
            items.append(
                {
                    **managed(state, parent, row, lang),
                    "content": row["content"],
                    "actions": decisions(parent, row),
                    "live_frame_url": frame_url(
                        state, parent, live["deployment"], row["key"], preview=True
                    )
                    if live
                    else None,
                }
            )
    return {
        "items": items,
        "next": next_offset(start, limit, rows),
        "total": db.web_widgets.count_documents(query),
    }


class Decision(Input):
    decision: Literal["approve", "reject", "hide", "show"]
    reason: str = Field("", max_length=500)
    revision: str = Field("", max_length=64)


@router.post("/admin/widgets/{key}/decision", status_code=204)
def decide(key: UUID, payload: Decision, request: Request):
    state, actor = operator(request)
    db = state.db
    row = db.web_widgets.find_one({"_id": str(key)})
    app = mini_apps.mini_app(db, row["app_id"]) if row else None
    if not row or not app:
        raise Problem(404, "widget_not_found", "Widget not found")
    decision = payload.decision
    if decision not in decisions(app, row):
        raise action_unavailable()
    if decision in ("reject", "hide") and len(payload.reason) < 4:
        raise reason_required()
    query = {"_id": row["_id"]}
    if decision in ("approve", "reject"):
        if payload.revision != row["hash"][:32]:
            raise revision_changed()
        query |= {k: row[k] for k in ("hash", "deployment", "status")}
    if decision == "approve":
        check_scopes(app, row["content"])
        live = {k: row[k] for k in ("content", "hash", "deployment")}
        update = {
            "$set": {"status": "approved", "live": live, "reviewed_at": now()},
            "$unset": {"review_reason": ""},
        }
        diff = difference(
            {
                "status": row["status"],
                **reviewed((row.get("live") or {}).get("content")),
            },
            {"status": "approved", **reviewed(row["content"])},
        )
    elif decision == "reject":
        update = {
            "$set": {
                "status": "rejected",
                "review_reason": payload.reason,
                "reviewed_at": now(),
            }
        }
        diff = difference({"status": row["status"]}, {"status": "rejected"})
    else:
        hidden = decision == "hide"
        update = {"$set": {"hidden": hidden, "hidden_reason": payload.reason}}
        diff = difference({"hidden": bool(row.get("hidden"))}, {"hidden": hidden})
    if not db.web_widgets.update_one(query, update).matched_count:
        raise revision_changed()
    audit(
        state,
        actor,
        "widget." + decision,
        row["_id"],
        subject=app["owner"],
        app_id=app["_id"],
        reason=payload.reason,
        **diff,
    )
    mini_apps.notify_host(state)


# Data


def failed():
    return Problem(502, "widget_backend_failed", "The widget's server did not answer")


def too_soon(seconds):
    return Problem(
        429,
        "widget_refresh_too_soon",
        "Please wait before trying again.",
        headers={"Retry-After": str(seconds)},
        retry_after=seconds,
    )


def ask_host(state, app_id, body):
    """The app host calls the app; only it knows containers and the egress rules."""
    settings = state.settings
    if not (settings.mini_host_url and settings.host_internal_token):
        raise failed()
    try:
        response = httpx.post(
            f"{settings.mini_host_url.rstrip('/')}/internal/apps/{app_id}/widget",
            headers={"Authorization": "Bearer " + settings.host_internal_token},
            json=body,
            # Longer than the app's own limit: its container may have to start.
            timeout=20,
        )
        answer = response.json()
        if response.is_success:
            return answer["data"]
        code = answer["error"]["code"]
    except httpx.HTTPError, ValueError, KeyError, TypeError:
        raise failed() from None
    if code == "widget_backend_timeout":
        raise Problem(504, code, "The widget's server did not answer in time")
    raise failed()


def live_widget(db, key):
    row = db.web_widgets.find_one(
        {"$and": [{"_id": str(key)}, widget_state.visible(db)]}
    )
    if not row:
        raise Problem(404, "widget_not_found", "Widget not found")
    return row, mini_apps.mini_app(db, row["app_id"])


def consent_state(db, app, content, user_id):
    """Like opening the app: every permission was answered, and the widget's were allowed."""
    needed = set(content["scopes"]) - mini_apps.NO_CONSENT
    if not content.get("data"):
        return "none"
    if not mini_apps.consent_scopes(app["mini"]) and not compatibility.has(
        app, "optional_sign_in"
    ):
        return "none"
    answered = mini_apps.agreed(
        app,
        db.mini_consents.find_one({"app_id": app["_id"], "user_id": user_id}),
    )
    allowed = needed <= mini_apps.allowed_scopes(db, app["_id"], user_id)
    return "granted" if answered and allowed else "required"


def credential(state, app, content, key, user, lang):
    """(authorization, session id to remove): the widget's own permissions, for a minute."""
    db = state.db
    # Narrowed again: the app may have lost a permission since the widget was approved.
    declared = set(app["mini"]["scopes"]) | {"openid"}
    scopes = sorted({"openid", *content["scopes"]} & declared)
    if app["mini"]["source"] == "external":
        issued = int(now().timestamp())
        claims = {
            **mini_apps.claims_of(db, user, scopes),
            "iss": state.settings.mini_issuer,
            "aud": app["_id"],
            "iat": issued,
            "exp": issued + int(SESSION.total_seconds()),
            "jti": str(uuid4()),
            "sandbox": False,
            "lang": lang,
            "scopes": scopes,
            "widget": key,
        }
        return mini_launch.sign(state.settings, claims), None
    raw = "21mini_" + secrets.token_urlsafe(32)
    db.mini_sessions.insert_one(
        {
            "_id": digest(raw),
            "app_id": app["_id"],
            "user_id": user["_id"],
            "account": mini_apps.fingerprint(user),
            "scopes": scopes,
            "via": "launch",
            "lang": lang,
            "expires_at": now() + SESSION,
        }
    )
    return raw, digest(raw)


class Ask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    refresh: bool = False


def answer_of(stored, refresh_seconds):
    interval = max(refresh_seconds, FLOOR)
    return {
        "data": json.loads(stored["data"]),
        "at": stored["at"],
        "next_at": stored["at"] + timedelta(seconds=interval)
        if refresh_seconds
        else None,
    }


@router.post("/widgets/{key}/data")
def data(key: UUID, payload: Ask, request: Request, lang: Lang | None = None):
    """Data of one widget for the signed-in student, asked at most once a minute."""
    user = current(request)[2]
    state = request.app.state
    db = state.db
    row, app = live_widget(db, key)
    content = row["live"]["content"]
    if not content.get("data"):
        raise Problem(404, "widget_not_found", "This widget has no data")
    lang = lang or user.get("language") or "en"
    if consent_state(db, app, content, user["_id"]) == "required":
        raise mini_apps.consent_problem(state, app["mini"], lang)
    slot = f"{row['_id']}:{user['_id']}"
    stored = db.web_widget_data.find_one(
        {"_id": slot, "account": mini_apps.fingerprint(user), "path": content["data"]}
    )
    refresh = content["refresh_seconds"]
    if stored:
        age = (now() - stored["at"]).total_seconds()
        if stored["at"] <= now() - KEEP:
            stored = None
        elif payload.refresh and age < FLOOR:
            raise too_soon(max(1, int(FLOOR - age)))
        elif not payload.refresh and (not refresh or age < max(refresh, FLOOR)):
            return answer_of(stored, refresh)
    lock = "widget:busy:" + slot
    try:
        free = state.redis.set(lock, "1", nx=True, ex=LOCK_SECONDS)
    except RedisError:
        raise HTTPException(503, "Limits are unavailable") from None
    if not free or not mini_runtime.spend(
        state.redis, "widget:" + app["_id"], CALLS_PER_MINUTE
    ):
        if stored:
            return answer_of(stored, refresh)
        raise too_soon(LOCK_SECONDS)
    token, session = credential(state, app, content, row["key"], user, lang)
    try:
        value = ask_host(
            state,
            app["_id"],
            {
                "key": row["key"],
                "path": content["data"],
                "authorization": "Bearer " + token,
                "lang": lang,
            },
        )
    except HTTPException:
        if stored:
            return answer_of(stored, refresh)
        raise
    finally:
        if session:
            db.mini_sessions.delete_one({"_id": session})
    # Mongo keeps milliseconds: the same answer must look the same from the store.
    stamp = now()
    stamp = stamp.replace(microsecond=stamp.microsecond // 1000 * 1000)
    fresh = {
        "app_id": app["_id"],
        "user_id": user["_id"],
        "account": mini_apps.fingerprint(user),
        "path": content["data"],
        # Text, because an app may name fields in ways Mongo refuses.
        "data": json.dumps(value),
        "at": stamp,
        "expires_at": stamp + KEEP,
    }
    db.web_widget_data.replace_one({"_id": slot}, fresh, upsert=True)
    state.redis.delete(lock)
    return answer_of(fresh, refresh)
