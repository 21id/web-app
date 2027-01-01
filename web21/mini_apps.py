"""Mini-apps: settings, catalogue, launch, consent and reports (portal API)."""

import re
import secrets
from datetime import timedelta
from typing import Literal
from urllib.parse import unquote, urljoin, urlsplit
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from pymongo.errors import DuplicateKeyError

from . import api_schemas as shape
from . import app_visits, compatibility, developers, mini_launch, sync_clients
from .administration import global_role, revision
from .apps import Application, https_url, in_zone
from .developers import Problem
from .mini_state import end_mini
from .onboarding import limited
from .review_items import difference, note
from .sessions import current, now, revoke_consents
from .widget_state import live_counts

router = APIRouter(prefix="/api")
PUBLIC_APPS = "/api/public/apps"
# The directory's own host; it reads the list beside 21id.uz.
DIRECTORY_ORIGIN = "https://21app.uz"
Lang = Literal["en", "ru", "uz", "uz_new", "tg"]
SPECIAL_SCOPES = developers.SPECIAL_SCOPES
# Never requestable by an app: first-party, admin-granted, or meaningless here.
NOT_REQUESTABLE = SPECIAL_SCOPES | {"apps:manage", "offline_access"}
# What every launch carries (sub, nickname, campus, wave) needs no consent.
NO_CONSENT = frozenset({"openid", "s21:campus"})
NO_REASON = frozenset({"openid", "profile"})
CONTENT = ("source", "url", "slug", "scopes", "scope_reasons", "optional_scopes")
SLUG = r"[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])"
# Short names one app may ever hold, since none is released.
MAX_SLUGS = 5
RESERVED_SLUGS = frozenset(
    "21id admin api app auth cdn deploy docs host internal mail ns1 ns2 runner "
    "static www account accounts billing help id login logout oauth official pay "
    "portal secure security signin signup sso support verify directory widgets".split()
)
# Names that read as ours anywhere inside another name.
RESERVED_PARTS = ("21id", "21-id", "school21", "school-21")


async def indexes(db):
    for field in ("mini.slug", "mini.change.slug"):
        db.web_apps.create_index(
            field, unique=True, partialFilterExpression={field: {"$exists": True}}
        )
    db.mini_consents.create_index([("app_id", 1), ("user_id", 1)], unique=True)
    for collection in (db.mini_sessions, db.mini_launches):
        collection.create_index("expires_at", expireAfterSeconds=0)
        collection.create_index([("user_id", 1), ("app_id", 1)])
        collection.create_index("app_id")
    db.mini_reports.create_index(
        [("app_id", 1), ("user_id", 1)],
        unique=True,
        partialFilterExpression={"open": True},
    )
    db.mini_api_logs.create_index("at", expireAfterSeconds=30 * 86400)
    db.mini_api_logs.create_index([("app_id", 1), ("at", -1)])
    db.mini_domains.create_index([("app_id", 1), ("domain", 1)], unique=True)
    # Anyone may claim a name; only one claim can be the proven one.
    db.mini_domains.create_index(
        "verified_domain",
        unique=True,
        partialFilterExpression={"verified_domain": {"$exists": True}},
    )
    db.mini_slugs.create_index("app_id")
    backfill_slugs(db)


def backfill_slugs(db):
    """Reserve names that were used before reservations existed; safe to repeat."""
    for row in db.web_apps.find({"mini.slug": {"$exists": True}}, {"mini": 1}):
        for mini in (row["mini"], row["mini"].get("change")):
            if mini:
                reserve_slug(db, mini["slug"], row["_id"])


def reserve_slug(db, slug, app_id):
    """A short name belongs to the first app that used it, for good.

    The old origin may still be a registered callback or hold a service worker.
    """
    try:
        db.mini_slugs.update_one(
            {"_id": slug, "app_id": app_id},
            {"$setOnInsert": {"created_at": now()}},
            upsert=True,
        )
    except DuplicateKeyError:
        return False
    return True


def notify_host(state):
    """Ask the app host to reload its list now; it also polls every 30 seconds."""
    settings = state.settings
    url = getattr(settings, "mini_host_url", "")
    if not url:
        return
    try:
        httpx.post(
            url.rstrip("/") + "/internal/refresh",
            headers={"Authorization": "Bearer " + settings.mini_runtime_token},
            timeout=2,
        )
    except httpx.HTTPError:
        pass  # The next poll picks the change up.


def app_url(settings, mini):
    if mini["source"] == "external":
        return mini["url"]
    return f"https://{mini['slug']}.{settings.mini_hosting_domain}/"


def mini_app(db, app_id):
    row = db.web_apps.find_one({"_id": str(app_id)})
    return row if row and row.get("mini") else None


def insider(db, row, user_id):
    """Owner, manager or accepted tester: may open an app that is not listed."""
    return (
        user_id == row.get("owner")
        or user_id in row.get("manager_ids", [])
        or bool(
            db.web_test_invites.find_one(
                {"app_id": row["_id"], "subject": user_id, "status": "accepted"}
            )
        )
    )


def listed(row):
    mini = row["mini"]
    return (
        row["status"] == "approved"
        and mini["status"] == "approved"
        and not mini.get("hidden")
    )


def availability(db, row, user_id):
    """ "listed", "test" (insiders only) or None: who may open the app now."""
    if not row or row["status"] in ("suspended", "rejected"):
        return None
    if listed(row):
        return "listed"
    return "test" if insider(db, row, user_id) else None


def openable(request, app_id):
    """The signed-in student and an app they may open."""
    user = current(request)[2]
    db = request.app.state.db
    row = mini_app(db, app_id)
    mode = availability(db, row, user["_id"])
    if not mode:
        raise Problem(404, "app_not_found", "Application not found")
    return user, row, mode


def consent_scopes(mini):
    """Declared permissions the student is asked about."""
    return set(mini["scopes"]) - NO_CONSENT


def required_scopes(mini):
    """Those that come with the app; its manager marks single ones optional."""
    return consent_scopes(mini) - set(mini.get("optional_scopes") or ())


def answered(mini, row):
    """Nothing to ask: every permission was on screen and the required ones allowed."""
    allowed = NO_CONSENT | set(row["scopes"] if row else ())
    asked = set(row.get("asked") or row["scopes"]) if row else set()
    return required_scopes(mini) <= allowed and consent_scopes(mini) <= asked


def agreed(app, row):
    """The app may learn who the student is.

    One that opens without sign-in must have asked, also when it declares no permission.
    """
    return answered(app["mini"], row) and (
        bool(row) or not compatibility.has(app, "optional_sign_in")
    )


def consented(db, app_id, user_id):
    """What the student has answered for: allowed, or declined as optional."""
    row = db.mini_consents.find_one({"app_id": app_id, "user_id": user_id})
    return set(row.get("asked") or row["scopes"]) if row else set()


def allowed_scopes(db, app_id, user_id):
    """What the app may receive: the allowed permissions and the free ones."""
    row = db.mini_consents.find_one({"app_id": app_id, "user_id": user_id})
    return NO_CONSENT | set(row["scopes"] if row else ())


def describe(rows, scope, lang, reason=None):
    entry = rows.get(scope) or {}
    titles = entry.get("titles") or {}
    descriptions = entry.get("descriptions") or {}
    result = {
        "id": scope,
        "title": titles.get(lang) or titles.get("en") or scope,
        "description": descriptions.get(lang) or descriptions.get("en", ""),
        "sensitive": bool(entry.get("sensitive")),
    }
    if reason is not None:
        result["reason"] = reason
    return result


def asked_scopes(state, mini, lang):
    """The permissions as the consent screen shows them."""
    rows = developers.catalog(state, lang)
    reasons = mini.get("scope_reasons", {})
    required = required_scopes(mini)
    return [
        {
            **describe(rows, scope, lang, reasons.get(scope, "")),
            "locked": scope in required,
        }
        for scope in sorted(consent_scopes(mini))
    ]


def consent_problem(state, mini, lang):
    return Problem(
        409,
        "consent_required",
        "Allow access to open this app",
        scopes=asked_scopes(state, mini, lang),
    )


def claims_of(db, user, scopes):
    """The student, limited to what every launch carries plus consented claims."""
    claims = {
        "sub": str(user["_id"]),
        "nickname": user["nickname"],
        "campus": (user.get("campus") or {}).get("short_name"),
        "wave": user.get("wave_name"),
    }
    # Only for staff, who have no campus or wave. A label: it grants nothing.
    if user.get("account_type"):
        claims["account_type"] = user["account_type"]
    profile = db.web_profiles.find_one({"_id": user["_id"]}) or {}

    def value(field):
        return profile.get(field, user.get(field))

    extra = {
        "profile": {
            "login": user["nickname"],
            "preferred_username": user["nickname"],
            "name": value("name"),
            "given_name": value("name"),
            "surname": value("surname"),
            "family_name": value("surname"),
        },
        "email": {
            "email": value("personal_email"),
            "personal_email": value("personal_email"),
        },
        "phone": {
            "phone": value("phone_number"),
            "phone_number": value("phone_number"),
        },
        "telegram": {"telegram_id": user.get("telegram_id")},
    }
    for scope, fields in extra.items():
        if scope in scopes:
            claims.update({k: v for k, v in fields.items() if v not in (None, "")})
    # Campus and wave come without a question; `parallel` only once the student was asked.
    if {"s21:campus", "profile"} <= set(scopes) and user.get("parallel"):
        claims["parallel"] = user["parallel"]
    return claims


def fingerprint(user):
    """Changes when the account is recovered or relinked, ending its sessions."""
    return [user.get("telegram_id"), user.get("nickname")]


def granted_scopes(row, mode):
    """Declared scopes, and the admin grant only for the listed app."""
    special = row.get("special_scopes", []) if mode == "listed" else []
    return sorted({*(set(row["mini"]["scopes"]) - SPECIAL_SCOPES), *special})


# Settings of the owner


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    source: Literal["external", "hosted"]
    url: str = Field("", max_length=1024)
    slug: str = Field(max_length=40)
    scopes: list[str] = Field(max_length=32)
    scope_reasons: dict[str, str] = Field(default_factory=dict, max_length=32)
    # Permissions the student may decline; every other one comes with the app.
    optional_scopes: list[str] = Field(default_factory=list, max_length=32)


def content_of(mini):
    content = {key: mini.get(key) for key in CONTENT}
    content["optional_scopes"] = content["optional_scopes"] or []
    return content


def view(mini):
    """The live settings, and the edit of an approved app that awaits review."""
    if not mini:
        return None
    change = mini.get("change")
    return {
        **content_of(mini),
        "change": {**content_of(change), "revision": revision(change, CONTENT)}
        if change
        else None,
        "status": mini["status"],
        "submitted_at": (change or mini).get("submitted_at"),
        "reviewed_at": mini.get("reviewed_at"),
        "review_reason": mini.get("review_reason", ""),
        "hidden": bool(mini.get("hidden")),
        "hidden_reason": mini.get("hidden_reason", ""),
        "position": mini.get("position"),
        "revision": revision(mini, CONTENT),
    }


def settings_view(state, row, lang):
    rows = developers.catalog(state, lang)
    mini = row.get("mini")
    return {
        "mini": view(mini),
        "available_scopes": [
            {**describe(rows, key, lang), "locked": bool(rows[key].get("locked"))}
            for key in rows
            if key not in NOT_REQUESTABLE
        ],
        "special_scopes": row.get("special_scopes", []),
        "hosting_domain": state.settings.mini_hosting_domain,
        "hosts_on": app_url(state.settings, mini) if mini else "",
    }


def reserved_name(slug):
    return slug in RESERVED_SLUGS or any(part in slug for part in RESERVED_PARTS)


def check_config(state, payload: Config):
    def invalid(code, message):
        return Problem(422, code, message)

    if not re.fullmatch(SLUG, payload.slug):
        raise invalid("invalid_slug", "Choose another short name")
    if reserved_name(payload.slug):
        raise invalid("slug_reserved", "This short name is reserved")
    if payload.source == "external":
        try:
            https_url(payload.url)
        except ValueError:
            raise invalid("invalid_url", "Use an HTTPS address") from None
        host = (urlsplit(payload.url).hostname or "").rstrip(".")
        for zone in ("21id.uz", state.settings.mini_hosting_domain):
            if host == zone or host.endswith("." + zone):
                raise invalid("invalid_url", "This address is reserved")
    elif payload.url:
        raise invalid("invalid_url", "Hosted apps have no address to enter")
    scopes = {"openid", *payload.scopes}
    if scopes - (set(developers.catalog(state)) - NOT_REQUESTABLE):
        raise invalid("unknown_scope", "Unknown permission")
    reasons = {k: v.strip() for k, v in payload.scope_reasons.items() if v.strip()}
    if set(reasons) - NO_REASON != scopes - NO_REASON or any(
        len(v) > 300 for v in reasons.values()
    ):
        raise invalid("missing_reason", "Explain why you need each permission")
    rows = developers.catalog(state)
    optional = {
        s
        for s in scopes.intersection(payload.optional_scopes) - NO_CONSENT
        if not rows[s].get("locked")
    }
    return {
        **payload.model_dump(),
        "scopes": sorted(scopes),
        "scope_reasons": reasons,
        "optional_scopes": sorted(optional),
    }


# One request for an app and its mini-app


class NewMini(Config):
    submit: bool = True


class NewApplication(Application):
    """`Application` whose addresses a hosted mini-app may leave to the server."""

    url: str = Field("", max_length=1024)
    domain: str = Field("", max_length=253)
    redirect_uri: str = Field("", max_length=1024)
    mini: NewMini | None = None

    @model_validator(mode="after")
    def validate_request(self):
        return self  # `create` validates once the addresses are filled in.


def application(settings, payload: NewApplication):
    data = payload.model_dump(exclude={"mini"})
    addresses = ("url", "domain", "redirect_uri")
    mini = payload.mini
    if mini and mini.source == "hosted" and not any(data[k] for k in addresses):
        host = f"{mini.slug}.{settings.mini_hosting_domain}"
        address = f"https://{host}/"
        data.update(url=address, domain=host, redirect_uri=address)
    else:
        zone = getattr(settings, "mini_hosting_domain", "21app.uz")
        hosted = mini and mini.source == "hosted"
        own_host = f"{mini.slug}.{zone}" if hosted else None
        if data["domain"] != own_host and in_zone(data["domain"], zone):
            raise Problem(422, "invalid_url", "This address is reserved")
    if not all(data[k] for k in addresses):
        raise Problem(422, "app_address_required", "Enter the addresses of the app")
    try:
        return Application.model_validate(data)
    except ValidationError as error:
        raise RequestValidationError(
            [{**e, "loc": ("body", *e["loc"])} for e in error.errors()]
        ) from None


@router.post("/apps", status_code=201)
def create(payload: NewApplication, request: Request):
    uid = developers.actor(request)
    state = request.app.state
    apps = state.db.web_apps
    if apps.count_documents({"owner": uid, "status": "pending"}) >= 10:
        raise HTTPException(429, "Too many pending requests")
    content = None
    if mini := payload.mini:
        content = check_config(state, Config(**mini.model_dump(exclude={"submit"})))
    definition = application(state.settings, payload)
    developers.check_scopes(state, definition.scopes, sandbox=True)
    stamp = now()
    row = {
        "_id": str(uuid4()),
        "owner": uid,
        "client_id": "",
        "status": "pending",
        "test_client_id": str(uuid4()),
        "test_enabled": True,
        "created_at": stamp,
        "submitted_at": stamp,
        **definition.model_dump(),
    }
    if not content:
        developers.provision(state, row)
        apps.insert_one(row)
    else:
        row["mini"] = {
            **content,
            **(
                {"status": "pending", "submitted_at": stamp}
                if mini and mini.submit
                else {"status": "draft"}
            ),
        }
        taken = Problem(409, "slug_taken", "This short name is taken")
        if not reserve_slug(state.db, content["slug"], row["_id"]):
            raise taken
        saved = False
        try:
            developers.provision(state, row)
            apps.insert_one(row)
            saved = True
        except DuplicateKeyError:
            raise taken from None
        finally:
            if not saved:
                state.db.mini_slugs.delete_one(
                    {"_id": content["slug"], "app_id": row["_id"]}
                )
        notify_host(state)
    developers.audit(request, "app.create", row["_id"])
    note(
        state.db,
        uid,
        "app.submit",
        row["_id"],
        app_id=row["_id"],
        before={},
        after=definition.model_dump(),
    )
    mini = row.get("mini")
    if content and isinstance(mini, dict) and mini["status"] == "pending":
        noted(state.db, uid, row["_id"], {}, content)
    return developers.present(state, row)


def noted(db, uid, app_id, before, content):
    """What went to review, in the history of the app."""
    note(
        db,
        uid,
        "mini_app.submit",
        app_id,
        app_id=app_id,
        **difference(before, content),
    )


class Directory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hidden: bool


@router.patch("/apps/{key}/directory", status_code=204)
def set_directory(key: UUID, payload: Directory, request: Request):
    """The owner, a manager or an administrator takes an app off the public list."""
    state = request.app.state
    uid = developers.actor(request)
    query: dict = {"_id": str(key)}
    if not global_role(state, uid):
        query["$or"] = [{"owner": uid}, {"manager_ids": uid}]
    old = state.db.web_apps.find_one_and_update(
        query, {"$set": {"directory_hidden": payload.hidden}}
    )
    if not old:
        raise HTTPException(404, "Application not found")
    developers.audit(request, "app.directory", str(key), hidden=payload.hidden)
    note(
        state.db,
        uid,
        "app.directory",
        key,
        app_id=str(key),
        **difference(
            {"directory_hidden": bool(old.get("directory_hidden"))},
            {"directory_hidden": payload.hidden},
        ),
    )


@router.get("/apps/{key}/mini")
def get_settings(key: UUID, request: Request, lang: Lang = "en"):
    return settings_view(request.app.state, developers.own(request, key), lang)


@router.put("/apps/{key}/mini")
def save_settings(key: UUID, payload: Config, request: Request, lang: Lang = "en"):
    state = request.app.state
    row = developers.own(request, key)
    if row["status"] in ("suspended", "rejected"):
        raise Problem(409, "app_inactive", "This app is not active")
    content = check_config(state, payload)
    old = row.get("mini") or {}
    if content_of(old.get("change") or old) == content:
        return settings_view(state, row, lang)
    taken = Problem(409, "slug_taken", "This short name is taken")
    slug = content["slug"]
    reserved = state.db.mini_slugs
    if not reserved.find_one({"_id": slug, "app_id": row["_id"]}):
        if reserved.count_documents({"app_id": row["_id"]}) >= MAX_SLUGS:
            raise Problem(409, "slug_limit", "This app has used too many short names")
        if not reserve_slug(state.db, slug, row["_id"]):
            raise taken
    # An approved app stays live as reviewed; the edit waits beside it.
    live = old.get("status") == "approved"
    if not live:
        update: dict = {
            "$set": {
                **{"mini." + k: v for k, v in content.items()},
                "mini.status": "draft",
            },
            "$unset": {"mini.review_reason": ""},
        }
    elif content_of(old) == content:
        update = {"$unset": {"mini.change": "", "mini.review_reason": ""}}
    else:
        # Correcting an edit that already waits keeps its place in the queue.
        since = (old.get("change") or {}).get("submitted_at") or now()
        update = {
            "$set": {"mini.change": {**content, "submitted_at": since}},
            "$unset": {"mini.review_reason": ""},
        }
    try:
        # A decision made meanwhile changes where the edit belongs.
        if not state.db.web_apps.update_one(
            {"_id": row["_id"], "mini.status": old.get("status")}, update
        ).matched_count:
            raise Problem(409, "revision_changed", "This changed. Reload and check.")
    except DuplicateKeyError:
        raise taken from None
    if not live:
        # The test client follows the draft with the next sync round.
        sync_clients.mark(state.db, row["_id"])
    else:
        noted(state.db, developers.actor(request), row["_id"], content_of(old), content)
    developers.audit(request, "app.mini.update", row["_id"])
    notify_host(state)
    return settings_view(state, state.db.web_apps.find_one({"_id": row["_id"]}), lang)


@router.post("/apps/{key}/mini/submit")
def submit(key: UUID, request: Request, lang: Lang = "en"):
    state = request.app.state
    row = developers.own(request, key)
    # An edit of an approved app is in the queue as soon as it is saved.
    if (row.get("mini") or {}).get("change"):
        return settings_view(state, row, lang)
    old = state.db.web_apps.find_one_and_update(
        {"_id": row["_id"], "mini.status": {"$in": ["draft", "rejected"]}},
        {"$set": {"mini.status": "pending", "mini.submitted_at": now()}},
    )
    if not old:
        raise Problem(409, "nothing_to_submit", "There is nothing new to review")
    developers.audit(request, "app.mini.submit", row["_id"])
    noted(
        state.db,
        developers.actor(request),
        row["_id"],
        {},
        content_of(old["mini"]),
    )
    notify_host(state)
    return settings_view(state, state.db.web_apps.find_one({"_id": row["_id"]}), lang)


@router.get("/apps/{key}/mini/api-logs")
def api_logs(key: UUID, request: Request):
    row = developers.own(request, key)
    return {"items": log_rows(request.app.state.db, row["_id"])}


def log_rows(db, app_id):
    """Calls of an app, without the students who made them."""
    return [
        {k: r[k] for k in ("api", "method", "status", "ms", "at")}
        for r in db.mini_api_logs.find({"app_id": app_id}).sort("at", -1).limit(100)
    ]


# Catalogue


def icon(row):
    return "/api/icons/" + row["_id"] if row.get("icon") else ""


def item(settings, row):
    return {
        "id": row["_id"],
        "slug": row["mini"]["slug"],
        "name": row["name"],
        "icon_url": icon(row),
        "description": row.get("description", ""),
        "url": app_url(settings, row["mini"]),
        "position": row["mini"].get("position"),
    }


def ordered(rows):
    return sorted(
        rows,
        key=lambda r: (
            r["mini"].get("position") is None,
            r["mini"].get("position") or 0,
            r["name"].lower(),
        ),
    )


@router.get("/mini-apps")
def catalogue(request: Request):
    user = current(request)[2]
    uid = user["_id"]
    state = request.app.state
    db = state.db
    tested = db.web_test_invites.distinct(
        "app_id", {"subject": uid, "status": "accepted"}
    )
    rows = db.web_apps.find(
        {
            "mini": {"$exists": True},
            "status": {"$nin": ["suspended", "rejected"]},
            "$or": [
                {"status": "approved", "mini.status": "approved"},
                {"owner": uid},
                {"manager_ids": uid},
                {"_id": {"$in": tested}},
            ],
        }
    )
    grants = {r["app_id"]: r for r in db.mini_consents.find({"user_id": uid})}
    items = []
    for row in ordered(rows):
        mode = availability(db, row, uid)
        if not mode:
            continue
        consent = (
            "none"
            if not consent_scopes(row["mini"])
            and not compatibility.has(row, "optional_sign_in")
            else "granted"
            if agreed(row, grants.get(row["_id"]))
            else "required"
        )
        items.append(
            {**item(state.settings, row), "test": mode == "test", "consent": consent}
        )
    return {"items": items}


def public_authors(db, owners):
    """Nicknames of the owners whose profile is public."""
    public = db.web_public_profiles.distinct(
        "_id", {"_id": {"$in": owners}, "enabled": True}
    )
    return {
        u["_id"]: u["nickname"]
        for u in db.user.find(
            {"_id": {"$in": public}, "is_verified": True}, {"nickname": 1}
        )
    }


def public_headers(request, response):
    """CORS of the public app list: two exact origins, no credentials."""
    origin = request.headers.get("Origin")
    allowed = (request.app.state.settings.mini_public_origin, DIRECTORY_ORIGIN)
    if origin in allowed:
        response.headers["Access-Control-Allow-Origin"] = origin
    response.headers.add_vary_header("Origin")


def directory_entry(settings, row):
    """What anyone may see of an approved app, or None when nothing opens yet."""
    mini = row.get("mini")
    shown = bool(mini) and listed(row)
    if (
        mini
        and not shown
        and mini["source"] == "hosted"
        and row.get("domain") == f"{mini['slug']}.{settings.mini_hosting_domain}"
    ):
        return None  # Its only address is the unlisted mini-app.
    if row.get("login_url"):
        open_url, sign_in = row["login_url"], "direct"
    elif shown:
        open_url, sign_in = app_url(settings, mini), "direct"
    else:
        open_url, sign_in = row.get("url"), "site"
    if not open_url:
        return None
    return {
        "id": row["_id"],
        "name": row["name"],
        "description": row.get("description", ""),
        "icon_url": settings.mini_issuer + icon(row) if row.get("icon") else "",
        "has_mini": shown,
        "mini_slug": mini["slug"] if shown else None,
        "open_url": open_url,
        "sign_in": sign_in,
    }


@router.get("/public/apps", responses=shape.ok(shape.PublicApps))
def public_apps(request: Request):
    """Every approved app. Names and descriptions have one language, as written."""
    state = request.app.state
    db = state.db
    rows = sorted(
        db.web_apps.find({"status": "approved", "directory_hidden": {"$ne": True}}),
        key=lambda r: r["name"].lower(),
    )
    entries = [
        (row["owner"], entry)
        for row in rows
        if (entry := directory_entry(state.settings, row))
    ]
    authors = public_authors(db, [owner for owner, _ in entries])
    widgets = live_counts(db, [entry["id"] for _, entry in entries])
    return {
        "items": [
            {
                **entry,
                "author": authors.get(owner),
                "widgets": widgets.get(entry["id"], 0),
            }
            for owner, entry in entries
        ]
    }


@router.get("/public/mini-apps", responses=shape.ok(shape.PublicMiniApps))
def public_catalogue(request: Request):
    state = request.app.state
    db = state.db
    rows = ordered(
        db.web_apps.find(
            {
                "status": "approved",
                "mini.status": "approved",
                "mini.hidden": {"$ne": True},
            }
        )
    )
    names = public_authors(db, [r["owner"] for r in rows])
    items = []
    for row in rows:
        entry = item(state.settings, row)
        if entry["icon_url"]:
            entry["icon_url"] = state.settings.mini_issuer + entry["icon_url"]
        del entry["id"], entry["position"]
        items.append({**entry, "author": names.get(row["owner"])})
    return {"items": items}


@router.get("/public/mini-apps/{slug}", responses=shape.ok(shape.VisitorMiniApp))
def public_mini_app(slug: str, request: Request):
    """An app anyone may open in the portal. One that needs a sign-in to open is not named."""
    state = request.app.state
    row = state.db.web_apps.find_one({"mini.slug": slug})
    if (
        not row
        or not listed(row)
        or not compatibility.has(row, "optional_sign_in")
        or len(slug) > 40
    ):
        raise Problem(404, "app_not_found", "Application not found")
    return {
        k: v
        for k, v in item(state.settings, row).items()
        if k in shape.VisitorMiniApp.model_fields
    }


# Launch and consent


class Launch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lang: Lang | None = None
    # A page of the app, asked for by its widget.
    path: str | None = Field(None, max_length=200)
    # The open app asked to sign the student in. Others get the data when they open.
    sign_in: bool = False

    @field_validator("path")
    @classmethod
    def _path(cls, value):
        """Stays inside the app, also once the app decodes it."""
        for text in () if value is None else (value, unquote(value)):
            if not re.fullmatch(r'/[^\s\x00-\x1f\x7f\\<>"#]*', text) or (
                ".." in text or "//" in text
            ):
                raise ValueError("Use a plain path")
        return value


@router.post("/mini-apps/{key}/launch")
def launch(key: UUID, request: Request, payload: Launch | None = None):
    user, row, mode = openable(request, key)
    state = request.app.state
    mini = row["mini"]
    lang = (payload and payload.lang) or user.get("language") or "en"
    later = compatibility.has(row, "optional_sign_in")
    asked = bool(payload and payload.sign_in)
    step = "mini-signin" if later and asked else "mini-launch"
    limited(state, f"{step}:{user['_id']}:{row['_id']}", 1)
    grant = state.db.mini_consents.find_one(
        {"app_id": row["_id"], "user_id": user["_id"]}
    )
    if (later and not asked) or agreed(row, grant):
        if mode == "listed":
            app_visits.record(state, row, user["_id"])
    if later and not asked:
        # Nothing about the student: the app learns nothing until they agree.
        known = agreed(row, grant)
        return {
            "url": address(state, row, mode, payload and payload.path),
            "protocol": 2,
            "consent": "granted" if known else "required",
            # Ready for the consent sheet: fetched later, the wait would tell the app that
            # somebody is signed in.
            "scopes": [] if known else asked_scopes(state, mini, lang),
        }
    if not agreed(row, grant):
        raise consent_problem(state, mini, lang)
    allowed = allowed_scopes(state.db, row["_id"], user["_id"])
    declined = set(mini["scopes"]) - allowed
    scopes = [scope for scope in granted_scopes(row, mode) if scope not in declined]
    issued = int(now().timestamp())
    jti = str(uuid4())
    claims = {
        **claims_of(state.db, user, [s for s in mini["scopes"] if s in allowed]),
        "iss": state.settings.mini_issuer,
        "aud": row["_id"],
        "iat": issued,
        "exp": issued + mini_launch.LIFETIME,
        "jti": jti,
        "sandbox": mode == "test",
        "lang": lang,
        "scopes": scopes,
    }
    data = mini_launch.sign(state.settings, claims)
    state.db.mini_launches.insert_one(
        {
            "_id": jti,
            "app_id": row["_id"],
            "user_id": user["_id"],
            "account": fingerprint(user),
            "expires_at": now() + timedelta(seconds=mini_launch.LIFETIME),
        }
    )
    return {"url": address(state, row, mode, payload and payload.path), "data": data}


def address(state, row, mode, path=None):
    """Where the portal opens the app, with the key an unlisted one needs."""
    from . import mini_runtime

    mini = row["mini"]
    url = app_url(state.settings, mini)
    if path:
        url = urljoin(url, path)
    secret = state.settings.mini_runtime_token
    if mode == "test" and mini["source"] == "hosted" and secret:
        expires = int(now().timestamp()) + mini_runtime.PREVIEW_LIFETIME
        url += "&" if "?" in url else "?"
        url += "21id_preview=" + mini_runtime.preview_token(secret, row["_id"], expires)
    return url


class Consent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scopes: list[str] = Field(max_length=32)
    # Everything that was on screen. Without it, `scopes` must be the whole list.
    asked: list[str] | None = Field(None, max_length=32)


@router.post("/mini-apps/{key}/consent", status_code=204)
def allow(key: UUID, payload: Consent, request: Request, lang: Lang = "en"):
    user, row, _ = openable(request, key)
    state = request.app.state
    needed = consent_scopes(row["mini"])
    # The student agreed to what was on screen; a changed list is asked again.
    chosen = set(payload.scopes)
    asked = chosen if payload.asked is None else set(payload.asked)
    if asked != needed or not required_scopes(row["mini"]) <= chosen <= needed:
        raise consent_problem(state, row["mini"], lang)
    # Sessions opened under a wider answer must not outlive it.
    if not allowed_scopes(state.db, row["_id"], user["_id"]) <= chosen | NO_CONSENT:
        end_mini(state.db, user_id=user["_id"], app_id=row["_id"])
    state.db.mini_consents.update_one(
        {"app_id": row["_id"], "user_id": user["_id"]},
        {
            "$set": {
                "scopes": sorted(chosen),
                "asked": sorted(needed),
                "granted_at": now(),
            },
            "$setOnInsert": {"_id": secrets.token_hex(16)},
        },
        upsert=True,
    )
    developers.security_events.write(
        state.db,
        action="mini.consent.grant",
        actor_id=user["_id"],
        subject_id=user["_id"],
        request=request,
        meta={"app_id": row["_id"], "scopes": sorted(chosen)},
    )


def disconnect(db, user_id, app_id):
    removed = db.mini_consents.delete_one({"app_id": app_id, "user_id": user_id})
    end_mini(db, user_id=user_id, app_id=app_id)
    return removed.deleted_count


@router.delete("/mini-apps/{key}/consent", status_code=204)
def revoke(key: UUID, request: Request):
    user = current(request)[2]
    db = request.app.state.db
    # The sign-in service remembers the answer too; end it first, so a failure changes nothing.
    try:
        revoke_consents(request.app.state, user["_id"], str(key))
    except httpx.HTTPError:
        raise HTTPException(502, "Cannot revoke OAuth access") from None
    if disconnect(db, user["_id"], str(key)):
        developers.security_events.write(
            db,
            action="mini.consent.revoke",
            actor_id=user["_id"],
            subject_id=user["_id"],
            request=request,
            meta={"app_id": str(key)},
        )


@router.get("/mini-apps/consents")
def consents(request: Request, lang: Lang = "en"):
    user = current(request)[2]
    state = request.app.state
    grants = list(state.db.mini_consents.find({"user_id": user["_id"]}))
    if not grants:
        return {"items": []}
    rows = developers.catalog(state, lang)
    apps = {
        a["_id"]: a
        for a in state.db.web_apps.find({"_id": {"$in": [g["app_id"] for g in grants]}})
    }
    return {
        "items": [
            {
                "id": grant["app_id"],
                "name": apps.get(grant["app_id"], {}).get("name", ""),
                "icon_url": icon(apps[grant["app_id"]])
                if grant["app_id"] in apps
                else "",
                "granted_at": grant["granted_at"],
                "scopes": [describe(rows, s, lang) for s in grant["scopes"]],
            }
            for grant in grants
        ]
    }


class Report(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(min_length=4, max_length=240)


@router.post("/mini-apps/{key}/report", status_code=204)
def report(key: UUID, payload: Report, request: Request):
    user, row, _ = openable(request, key)
    save_report(request, user, row, payload)


@router.post("/apps/{key}/report", status_code=204)
def report_app(key: UUID, payload: Report, request: Request):
    """An app without a mini-app: only a student who signed in with it may report it."""
    user = current(request)[2]
    row = request.app.state.db.web_apps.find_one({"_id": str(key)})
    if not row or not used(request.app.state.db, row, user["_id"]):
        raise Problem(404, "app_not_found", "Application not found")
    save_report(request, user, row, payload)


def used(db, row, user_id):
    """The student signed in with the app or allowed its mini-app, also if long ago."""
    clients = [row["_id"], row.get("test_client_id") or row["_id"]]
    return bool(
        db.audit.find_one(
            {
                "event": "consent.granted",
                "user_id": str(user_id),
                "client_id": {"$in": clients},
            },
            {"_id": 1},
        )
        or db.mini_consents.find_one({"app_id": row["_id"], "user_id": user_id})
    )


@router.get("/connected-apps")
def connected_apps(request: Request):
    """Why each connected app asks for what it sees, and what it may send.

    Beside the live permissions of GET /api/me, which come from the sign-in service.
    """
    user = current(request)[2]
    state = request.app.state
    db = state.db
    uid = user["_id"]
    clients = db.audit.distinct(
        "client_id", {"event": "consent.granted", "user_id": str(uid)}
    )
    allowed = db.mini_consents.distinct("app_id", {"user_id": uid})
    rows = list(
        db.web_apps.find(
            {
                "$or": [
                    {"_id": {"$in": [*clients, *allowed]}},
                    {"test_client_id": {"$in": clients}},
                ]
            }
        )
    )
    ids = [row["_id"] for row in rows]
    texts = set(
        db.web_app_notice_templates.distinct(
            "app_id", {"app_id": {"$in": ids}, "status": "approved"}
        )
    )
    reported = set(
        db.mini_reports.distinct(
            "app_id", {"app_id": {"$in": ids}, "user_id": uid, "open": True}
        )
    )
    return {
        "items": [
            {
                "id": row["_id"],
                "test_client_id": row.get("test_client_id"),
                "name": row["name"],
                "icon_url": icon(row),
                "reasons": {
                    **told((row.get("mini") or {}).get("scope_reasons")),
                    **told(row.get("scope_reasons")),
                },
                # Texts an administrator read first, one by one or as a template.
                "notices": row["_id"] in texts,
                "moderated": "messages:moderated" in row.get("special_scopes", []),
                "reported": row["_id"] in reported,
            }
            for row in rows
        ]
    }


def told(reasons):
    """The reasons that say something; a dash explains nothing."""
    return {k: v for k, v in (reasons or {}).items() if re.search(r"\w", v)}


def save_report(request, user, row, payload):
    state = request.app.state
    limited(state, f"mini-report:{user['_id']}", 10)
    try:
        state.db.mini_reports.insert_one(
            {
                "_id": str(uuid4()),
                "app_id": row["_id"],
                "user_id": user["_id"],
                "reason": payload.reason,
                "created_at": now(),
                "open": True,
            }
        )
    except DuplicateKeyError:
        pass  # One open report per student and app.
