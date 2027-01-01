"""App registration, isolated test clients, invitations, and OAuth activity."""

import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict
from pymongo.errors import DuplicateKeyError

from . import app_visits, security_events
from .apps import (
    Application,
    active_domains,
    client_addresses,
    client_definition,
    client_path,
    in_zone,
    recorded,
)
from .onboarding import Nickname, digest, limited
from .photos import clean_photo
from .review_items import difference, note
from .sessions import confirmed, current, now, require_recent

router = APIRouter(prefix="/api")
# How old the sign-in of the CLI or docs console may be for disruptive actions.
DOCS_FRESH = timedelta(days=30)
# Only an administrator grants these to an app; no app can ask for them.
SPECIAL_SCOPES = frozenset(
    {"school:students:read", "messages:moderated", "messages:images"}
)


class Problem(HTTPException):
    """An error the UI and API clients translate by its code."""

    def __init__(self, status: int, code: str, message: str, headers=None, **extra):
        super().__init__(status, {"code": code, "message": message, **extra}, headers)


def actor(request):
    """The acting student: set by the docs-client bearer check, else the portal session."""
    return getattr(request.state, "actor", None) or current(request)[2]["_id"]


def require_fresh(request):
    """A proof for actions that can break a running app or create a secret.

    In the portal a confirmation within five minutes; from the CLI or docs a sign-in of
    the last thirty days and a tap in Telegram for this action.
    """
    if not getattr(request.state, "actor", None):
        require_recent(request)
        return
    signed_in = getattr(request.state, "auth_time", None)
    if signed_in is None or now() - signed_in > DOCS_FRESH:
        raise Problem(428, "recent_sign_in_required", "Sign in again to continue.")
    require_confirmed(
        request.app.state.db, request.state.holder, request.state.actor, "keys"
    )


def require_confirmed(db, holder, uid, action):
    """A tap in Telegram, within five minutes, for ``action`` by this CLI or console."""
    if not confirmed(db, holder, uid, action):
        raise Problem(
            428,
            "confirmation_required",
            "Confirm this action in Telegram.",
            action=action,
        )


def audit(request, action, app_id, **meta):
    """Ids and field names only."""
    security_events.write(
        request.app.state.db,
        action=action,
        actor_id=actor(request),
        request=request,
        meta={"app_id": app_id, **meta},
    )


CATALOG_SECONDS = 60


def catalog(state, lang="en"):
    """auth-api owns the only list of permissions. Asked once a minute at most; while it
    does not answer, the last list stays in use, so apps keep opening."""
    cache = getattr(state, "scope_catalogs", None)
    if cache is None:
        cache = state.scope_catalogs = {}
    stamp, kept = cache.get(lang, (0.0, None))
    if kept and time.monotonic() - stamp < CATALOG_SECONDS:
        return kept
    try:
        rows = (
            httpx.get(
                state.settings.auth_internal + "/auth/scopes",
                headers={"Accept-Language": lang},
                timeout=4,
            )
            .raise_for_status()
            .json()
        )
        found = {row["id"]: row for row in rows}
    except httpx.HTTPError, TypeError, KeyError, ValueError:
        if kept:
            return kept
        raise HTTPException(503, "Cannot load the permission catalog") from None
    cache[lang] = (time.monotonic(), found)
    return found


def check_scopes(state, scopes, *, sandbox=False):
    rows = catalog(state)
    if any(row.get("locked") and key not in scopes for key, row in rows.items()):
        raise HTTPException(422, "Missing required permission")
    # apps:manage belongs to the first-party clients, which are not registered here.
    unknown = set(scopes) - (set(rows) - {"apps:manage"} - SPECIAL_SCOPES)
    if unknown and sandbox:
        # A declared action works with test clients before it is reviewed.
        unknown -= {
            row["_id"]
            for row in state.db.app_actions.find(
                {"_id": {"$in": list(unknown)}, "status": {"$ne": "rejected"}}
            )
        }
    if unknown:
        raise HTTPException(422, "Unknown permission")


def provision(state, row, *, edit=False):
    client = client_definition(
        row,
        row["test_client_id"],
        state.settings,
        active_domains(state.db, row["_id"]),
        draft=True,
    )
    client.update(
        metadata={"test_app_id": row["_id"]},
        subject_type="pairwise",
        client_name=row["name"] + " (test)",
    )
    ours = recorded("test", client)
    # The docs console runs a real sandbox sign-in with the app's test client.
    origin = getattr(state.settings, "docs_origin", "")
    if origin:
        client["redirect_uris"] = [*client["redirect_uris"], origin + "/callback.html"]
        client["allowed_cors_origins"] = [*client["allowed_cors_origins"], origin]
    try:
        if edit:
            state.hydra.put(
                "/admin/clients/" + row["test_client_id"], json=client
            ).raise_for_status()
        else:
            state.hydra.post("/admin/clients", json=client).raise_for_status()
    except httpx.HTTPError:
        raise HTTPException(503, "Cannot register a sandbox client") from None
    # A new application is stored by the caller, and has no domains yet.
    state.db.web_apps.update_one({"_id": row["_id"]}, {"$set": ours})


def sync_test_client(state, row):
    """Keep the sandbox client equal to an accepted change."""
    if row.get("test_client_id") and row.get("test_enabled"):
        provision(state, row, edit=True)


def own(request, key):
    uid = actor(request)
    row = request.app.state.db.web_apps.find_one(
        {"_id": str(key), "$or": [{"owner": uid}, {"manager_ids": uid}]}
    )
    if not row:
        raise HTTPException(404, "Application not found")
    return row


def present(state, row):
    from . import mini_apps  # it imports this module

    db = state.db
    item = {
        key: row[key]
        for key in (
            "name",
            "description",
            "url",
            "domain",
            "redirect_uri",
            "scopes",
            "privacy_url",
            "tos_url",
            "scope_reasons",
            "client_type",
            "device_flow",
            "slug",
            "review_reason",
            "submitted_at",
            "reviewed_at",
            "hosting",
            "subdomain",
            "status",
            "client_id",
            "test_client_id",
        )
        if key in row
    }
    item["id"] = row["_id"]
    item["secret_rotation_required"] = bool(row.get("secret_rotation_required"))
    item["mini"] = mini_apps.view(row.get("mini"))
    item["login_url"] = row.get("login_url") or None
    item["directory_hidden"] = bool(row.get("directory_hidden"))
    item["redirect_uris"] = client_addresses(
        row,
        state.settings,
        active_domains(db, row["_id"]) if row.get("mini") else (),
    )["redirect_uris"]
    item["icon_url"] = "/api/icons/" + row["_id"] if row.get("icon") else ""
    item["testers"] = [
        {
            "nickname": t["nickname"],
            "status": "expired"
            if t["status"] == "pending" and t["expires_at"] <= now()
            else t["status"],
        }
        for t in db.web_test_invites.find({"app_id": row["_id"]})
    ]
    return item


def refuse_hosted_address(state, domain, stored):
    """A name under the hosting domain is some app's own: only the app that has it keeps it."""
    zone = getattr(state.settings, "mini_hosting_domain", "21app.uz")
    own_ones = (stored.get("domain"), (stored.get("change") or {}).get("domain"))
    if in_zone(domain, zone) and domain not in own_ones:
        raise Problem(422, "invalid_url", "This address is reserved")


def keep_login_url(payload: Application, stored):
    """The fields to save. Older clients do not send `login_url`: it stays as it is."""
    data = payload.model_dump()
    if "login_url" not in payload.model_fields_set:
        if "login_url" not in stored:
            del data["login_url"]
        elif stored["login_url"].startswith(f"https://{payload.domain}/"):
            data["login_url"] = stored["login_url"]
    return data


@router.get("/apps")
def list_apps(request: Request, has_mini: bool | None = None):
    uid = actor(request)
    state = request.app.state
    query: dict = {"$or": [{"owner": uid}, {"manager_ids": uid}]}
    if has_mini is not None:
        # None matches a missing field and a null one.
        query["mini"] = {"$ne": None} if has_mini else None
    return [present(state, row) for row in state.db.web_apps.find(query)]


@router.put("/apps/{key}")
def edit(key: UUID, payload: Application, request: Request):
    state = request.app.state
    row = own(request, key)
    check_scopes(state, payload.scopes, sandbox=True)
    refuse_hosted_address(state, payload.domain, row)
    query = {"_id": str(key), "owner": row["owner"], "status": "pending"}
    apps = state.db.web_apps
    if not apps.update_one(query, {"$set": {"status": "editing"}}).matched_count:
        raise HTTPException(409, "Only pending requests can be edited")
    updating = bool(row.get("test_client_id"))
    # Only these are written back: slug, managers and icon may change meanwhile.
    data = keep_login_url(payload, row)
    changes = {
        **data,
        "test_client_id": row.get("test_client_id") or str(uuid4()),
        "test_enabled": True,
    }
    diff = difference(row, data)
    row.update(changes)
    try:
        provision(state, row, edit=updating)
    except HTTPException:
        apps.update_one({"_id": str(key)}, {"$set": {"status": "pending"}})
        raise
    apps.update_one(
        {"_id": str(key), "status": "editing"},
        {"$set": {**changes, "status": "pending"}},
    )
    state.db.web_test_tokens.delete_one({"_id": str(key)})
    audit(request, "app.update", str(key), fields=sorted(diff["after"]))
    note(state.db, actor(request), "app.update", key, app_id=str(key), **diff)


class SecretRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    environment: Literal["test", "production"]


@router.post("/apps/{key}/secret")
def rotate_secret(key: UUID, payload: SecretRequest, request: Request):
    """Set a new client secret. It is returned once and never stored here."""
    state = request.app.state
    row = own(request, key)
    if row.get("client_type") != "confidential":
        raise Problem(409, "public_client", "Public apps have no secret")
    if payload.environment == "test":
        client_id = row.get("test_client_id") if row.get("test_enabled") else None
    else:
        client_id = row.get("client_id") if row["status"] == "approved" else None
    if not client_id:
        raise Problem(409, "client_unavailable", "This client is not active yet")
    require_fresh(request)
    secret = secrets.token_urlsafe(32)
    try:
        state.hydra.patch(
            client_path(client_id),
            json=[{"op": "add", "path": "/client_secret", "value": secret}],
        ).raise_for_status()
    except httpx.HTTPError:
        raise Problem(
            503, "secret_unavailable", "Cannot set the client secret"
        ) from None
    if payload.environment == "production":
        state.db.web_apps.update_one(
            {"_id": row["_id"]}, {"$unset": {"secret_rotation_required": ""}}
        )
    audit(request, "app.secret.rotate", row["_id"], environment=payload.environment)
    return {"client_id": client_id, "client_secret": secret}


@router.get("/apps/{key}/consent-preview")
def consent_preview(key: UUID, request: Request, lang: str = "en"):
    """What the consent screen will show for this app."""
    if lang not in ("en", "ru", "uz", "uz_new", "tg"):
        lang = "en"
    state = request.app.state
    row = own(request, key)
    rows = catalog(state, lang)
    actions = {
        a["_id"]: a for a in state.db.app_actions.find({"_id": {"$in": row["scopes"]}})
    }
    # A mini-app's permissions come with it unless its manager made them optional.
    mini = row.get("mini") or {}
    required = set(mini.get("scopes", ())) - {"s21:campus"}
    required -= set(mini.get("optional_scopes") or ())
    scopes = []
    for scope in row["scopes"]:
        entry, action = rows.get(scope), actions.get(scope)
        if not entry and action:
            provider = state.db.web_apps.find_one({"_id": action["app_id"]}) or {}
            entry = {
                **action,
                "provider": {
                    "app_id": action["app_id"],
                    "name": provider.get("name", ""),
                },
            }
        entry = entry or {}
        titles = entry.get("titles") or {}
        descriptions = entry.get("descriptions") or {}
        scopes.append(
            {
                "id": scope,
                "title": titles.get(lang) or titles.get("en") or scope,
                "description": descriptions.get(lang) or descriptions.get("en", ""),
                "sensitive": bool(entry.get("sensitive")),
                "locked": bool(entry.get("locked")) or scope in required,
                "reason": row.get("scope_reasons", {}).get(scope, ""),
                "provider": entry.get("provider"),
            }
        )
    return {
        "app": {
            "name": row["name"],
            "description": row.get("description", ""),
            "domain": row.get("domain", ""),
            "icon_url": "/api/icons/" + row["_id"] if row.get("icon") else "",
            "privacy_url": row.get("privacy_url", ""),
            "tos_url": row.get("tos_url", ""),
            "reviewed": bool(row.get("security_reviewed")),
        },
        "scopes": scopes,
    }


@router.post("/apps/{key}/testers")
def invite(key: UUID, payload: Nickname, request: Request):
    state = request.app.state
    row = own(request, key)
    if not row.get("test_enabled"):
        raise HTTPException(409, "Testing is disabled")
    nick = payload.nickname.lower()
    target = state.db.user.find_one(
        {"nickname": nick, "is_verified": True, "telegram_id": {"$type": "number"}}
    )
    if not target or target["_id"] == row["owner"]:
        raise HTTPException(404, "Choose a different registered student with Telegram")
    limited(state, f"tester:{key}:{nick}", 3600)
    limited(state, "tester-owner:" + str(row["owner"]), 10)
    collection = state.db.web_test_invites
    query = {"app_id": str(key), "subject": target["_id"]}
    existing = collection.find_one(query)
    if existing:
        if existing["status"] == "accepted" or existing["expires_at"] > now():
            raise HTTPException(409, "Invitation already sent")
        collection.delete_one({"_id": existing["_id"], "status": {"$ne": "accepted"}})
    try:
        collection.insert_one(
            {
                "_id": str(uuid4()),
                **query,
                "nickname": nick,
                "name": row["name"],
                "owner": row["owner"],
                "status": "pending",
                "created_at": now(),
                "expires_at": now() + timedelta(days=7),
            }
        )
    except DuplicateKeyError:
        raise HTTPException(409, "Invitation already sent") from None
    audit(request, "app.tester.invite", str(key))


@router.post("/apps/{key}/test-token")
def token(key: UUID, request: Request):
    state = request.app.state
    row = own(request, key)
    if not row.get("test_enabled"):
        raise HTTPException(409, "Testing is disabled")
    raw = "21test_" + secrets.token_urlsafe(32)
    expires = now() + timedelta(hours=1)
    state.db.web_test_tokens.replace_one(
        {"_id": str(key)}, {"hash": digest(raw), "expires_at": expires}, upsert=True
    )
    audit(request, "app.test_token.create", str(key))
    return {"token": raw, "expires_at": expires}


@router.post("/test/userinfo")
def test_info(request: Request):
    db = request.app.state.db
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer 21test_"):
        proof = db.web_test_tokens.find_one(
            {"hash": digest(auth[7:]), "expires_at": {"$gt": now()}}
        )
        app = (
            db.web_apps.find_one({"_id": proof["_id"], "test_enabled": True})
            if proof
            else None
        )
        if app:
            out = {"sub": "test-" + app["test_client_id"], "sandbox": True}
            for scope, fields in {
                "profile": {
                    "login": "teststudent",
                    "name": "Test",
                    "surname": "Student",
                },
                "email": {"personal_email": "student@example.invalid"},
                "phone": {"phone": "+12025550100"},
                "telegram": {"telegram_id": 0},
                "s21:campus": {
                    "campus": "Sandbox Campus",
                    "wave": "SANDBOX",
                    "parallel": "Sandbox",
                },
            }.items():
                if scope in app["scopes"]:
                    out.update(fields)
            return out
    raise HTTPException(401, "Invalid test token")


@router.post("/apps/{key}/icon")
def icon(key: UUID, request: Request, file: UploadFile):
    state = request.app.state
    row = own(request, key)
    name = f"profiles/icons/{uuid4()}.jpg"
    bucket = state.settings.s3_bucket
    state.s3.put_object(
        Bucket=bucket,
        Key=name,
        ContentType="image/jpeg",
        Body=clean_photo(file.file.read(5 * 1024 * 1024 + 1)),
    )
    old = state.db.web_apps.find_one_and_update(
        {"_id": row["_id"]}, {"$set": {"icon": name}}
    )
    if old and old.get("icon"):
        state.s3.delete_object(Bucket=bucket, Key=old["icon"])


def image(state, key):
    if not key:
        raise HTTPException(404, "No image")
    body = state.s3.get_object(Bucket=state.settings.s3_bucket, Key=key)["Body"]
    try:
        return Response(
            body.read(),
            media_type="image/jpeg",
            headers={"X-Content-Type-Options": "nosniff"},
        )
    finally:
        body.close()


@router.get("/icons/{key}")
def load_icon(key: str, request: Request):
    state = request.app.state
    row = state.db.web_apps.find_one({"$or": [{"_id": key}, {"test_client_id": key}]})
    return image(state, (row or {}).get("icon"))


@router.get("/auth-photo/{token}")
def auth_photo(token: str, request: Request):
    state = request.app.state
    ticket = state.db.web_auth_photos.find_one(
        {"_id": digest(token), "expires_at": {"$gt": now()}}
    )
    profile = (
        state.db.web_profiles.find_one({"_id": ticket["subject"]}) if ticket else None
    )
    return image(state, (profile or {}).get("photo"))


def last_used(db, subject, client_ids):
    """{client_id: time} for those of `client_ids` the student has used."""
    ids = {f"{subject}:{client}": client for client in client_ids}
    rows = db.web_client_usage.find({"_id": {"$in": list(ids)}})
    return {ids[row["_id"]]: row["at"] for row in rows}


def history(db, subject, *, hidden=""):
    """Apps the student signed in to; `hidden` is the portal itself."""
    events = {}
    for event in db.audit.find({"event": "consent.granted", "user_id": subject}).sort(
        "at", -1
    ):
        client = event.get("client_id")
        if client and client != hidden:
            events.setdefault(client, []).append(event)
    clients = list(events)
    removed = {
        row["_id"]: row["at"]
        for row in db.web_disconnected.find(
            {"_id": {"$in": [subject + ":" + client for client in clients]}}
        )
    }
    names = {}
    for app in db.web_apps.find(
        {"$or": [{"_id": {"$in": clients}}, {"test_client_id": {"$in": clients}}]},
        {"name": 1, "test_client_id": 1},
    ):
        names[app["_id"]] = names[app.get("test_client_id")] = app.get("name")
    used = last_used(db, subject, clients)
    entries = []
    for client, granted in events.items():
        since = removed.get(subject + ":" + client)
        # The newest consent given after the app was last disconnected.
        event = next(
            (e for e in granted if since is None or (e.get("at") and e["at"] > since)),
            None,
        )
        if not event:
            continue
        entries.append(
            {
                "client_id": client,
                "name": event.get("client_name") or names.get(client) or client,
                "scopes": event.get("scopes", []),
                "granted_at": event.get("at"),
                "last_used_at": used.get(client),
                "devices": [event["device_hint"]] if event.get("device_hint") else [],
            }
        )
    # In the order of each app's shown consent, newest first.
    entries.sort(
        key=lambda e: e["granted_at"] or datetime.min.replace(tzinfo=UTC), reverse=True
    )
    return entries


@router.get("/apps/{key}/statistics", response_model=app_visits.Statistics)
def statistics(
    key: UUID,
    request: Request,
    days: app_visits.Period = app_visits.Period.month,
):
    """Visits for the owner and managers: totals, no small numbers of students."""
    row = own(request, key)
    return app_visits.statistics(request.app.state.db, row["_id"], days, exact=False)


@router.get("/apps/{key}/overview")
def overview(key: UUID, request: Request):
    """Approved app identity only. Management details stay account-scoped."""
    _, accounts, _ = current(request)
    row = request.app.state.db.web_apps.find_one(
        {"_id": str(key), "status": "approved"}
    )
    if not row:
        raise HTTPException(404, "No published application")
    managers = [str(uid) for uid in [row.get("owner"), *row.get("manager_ids", [])]]
    return {
        "name": row["name"],
        "domain": row.get("domain", ""),
        "description": row.get("description", ""),
        "icon_url": "/api/icons/" + str(key) if row.get("icon") else "",
        "accounts": [
            dict(id=uid, nickname=accounts[uid]["nickname"])
            for uid in managers
            if uid in accounts
        ],
    }
