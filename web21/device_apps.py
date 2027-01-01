"""Device apps: releases a developer submits, their review, assignment to terminals,
and the signed call 21ID makes to the app on a terminal's behalf.

A device release is the declaration of `21id.json` (entry, kinds, public, configuration
schema). The code answering it is the app's deployed server, and every view it sends is
checked before it reaches a screen. Its review is separate from the mini-app's.
"""

import hashlib
import json
import logging
import secrets
import time
from typing import Annotated, Literal
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from . import api_schemas as shape
from . import developers, device_views, mini_apps, mini_launch, review_items
from .administration import global_role, operator
from .developers import Problem
from .platform_auth import docs_client
from .sessions import now, require_recent

CALL_SECONDS = 5
TOKEN_LIFETIME = 60
TOKEN_TYPE = "21id-device+jwt"
NAVIGATE = r"[\w./:-]{1,200}"

router = APIRouter()
developer = APIRouter(
    prefix="/api/v1/apps/{key}/device", dependencies=[Depends(docs_client)]
)
console = APIRouter(prefix="/api/apps/{key}/device")
admin = APIRouter(prefix="/api/admin")

log = logging.getLogger(__name__)


async def indexes(db):
    db.device_releases.create_index([("app_id", 1), ("number", 1)], unique=True)
    db.device_releases.create_index("status")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Declaration(Strict):
    entry: str = Field(pattern=r"^/api/[A-Za-z0-9/_.-]{0,200}$")
    kinds: list[Literal["panel-480", "browser"]] = Field(min_length=1, max_length=2)
    public: bool = False
    # Asks 21ID to recognise faces at doors for it; the review sees this.
    doors: bool = False
    config: dict = Field(default_factory=lambda: {"type": "object"})
    note: str = Field("", max_length=500)

    @field_validator("entry")
    @classmethod
    def _entry(cls, value):
        if ".." in value or "//" in value:
            raise ValueError("Use a plain path")
        return value

    @field_validator("config")
    @classmethod
    def _config(cls, value):
        try:
            if len(json.dumps(value).encode()) > 8192:
                raise device_views.Invalid("config: larger than 8 KB")
            device_views.check_config_schema(value)
        except device_views.Invalid as error:
            raise ValueError(str(error)) from None
        return value


def hosted_app(state, key, uid):
    row = mini_apps.mini_app(state.db, key)
    if not row or not (uid == row.get("owner") or uid in row.get("manager_ids", [])):
        raise Problem(404, "app_not_found", "Application not found")
    if row["mini"]["source"] != "hosted":
        raise Problem(409, "not_hosted", "Device apps need 21ID hosting")
    return row


def require_deploy(request):
    """As for a deploy: a CLI sign-in of the last thirty days."""
    signed_in = request.state.auth_time
    if signed_in is None or now() - signed_in > developers.DOCS_FRESH:
        raise Problem(428, "recent_sign_in_required", "Sign in again to continue.")


def release_view(row):
    keys = ("number", "entry", "kinds", "public", "doors", "config")
    keys += ("note", "status", "reason")
    return {
        **{k: row.get(k) for k in keys},
        "submitted_at": row["submitted_at"],
        "decided_at": row.get("decided_at"),
        "hosting_version": row.get("hosting_version"),
    }


def releases_of(db, app_id):
    rows = db.device_releases.find({"app_id": app_id}).sort("number", -1).limit(50)
    return [release_view(row) for row in rows]


def pins(db):
    """Hosting versions that must stay, per app: releases in review, assigned ones and the
    newest approved ones a developer can roll back to."""
    assigned_releases = {
        (app_id, item["release"])
        for rows in (
            db.terminals.find({"app_configs": {"$exists": True}}),
            db.terminal_groups.find({"app_configs": {"$exists": True}}),
        )
        for row in rows
        for app_id, item in row["app_configs"].items()
    }
    kept: dict[str, set[int]] = {}
    newest: dict[str, int] = {}
    query = {"status": {"$in": ["pending", "approved"]}}
    for release in db.device_releases.find(query).sort("number", -1):
        app_id = release["app_id"]
        keep = release["status"] == "pending"
        if not keep:
            newest[app_id] = newest.get(app_id, 0) + 1
            keep = (
                newest[app_id] <= 3 or (app_id, release["number"]) in assigned_releases
            )
        if keep and release.get("hosting_version"):
            kept.setdefault(app_id, set()).add(release["hosting_version"])
    return kept


def approved_release(db, app_id, number):
    return db.device_releases.find_one(
        {"app_id": app_id, "number": number, "status": "approved"}
    )


def note(db, actor, action, app_id, **details):
    review_items.note(db, actor, "device." + action, app_id, **details)


# The developer: the CLI (`21id device ...`) and the app page.


@developer.post(
    "/releases",
    status_code=201,
    responses={
        **shape.ok(shape.DeviceSubmitted, 201),
        **shape.console(
            {409: [("not_hosted", "Device apps need 21ID hosting")]},
        ),
    },
)
def submit(key: UUID, payload: Declaration, request: Request):
    state = request.app.state
    uid = request.state.actor
    row = hosted_app(state, key, uid)
    if row["status"] in ("suspended", "rejected"):
        raise Problem(409, "app_inactive", "This app is not active")
    require_deploy(request)
    db = state.db
    # The release is the code that is live now: that is what the review sees and screens run.
    hosting_version = (row.get("release") or {}).get("version")
    if not hosting_version:
        raise Problem(409, "nothing_deployed", "Deploy the app first")
    # Only the newest waits for review.
    db.device_releases.update_many(
        {"app_id": row["_id"], "status": "pending"},
        {"$set": {"status": "withdrawn"}},
    )
    last = db.device_releases.find_one({"app_id": row["_id"]}, sort=[("number", -1)])
    number = (last["number"] if last else 0) + 1
    try:
        db.device_releases.insert_one(
            {
                "_id": str(uuid4()),
                "app_id": row["_id"],
                "number": number,
                **payload.model_dump(),
                # The name the reviewer sees is the one every screen's title bar shows.
                "name": row["name"],
                "hosting_version": hosting_version,
                "status": "pending",
                "submitted_by": uid,
                "submitted_at": now(),
            }
        )
    except DuplicateKeyError:
        raise Problem(409, "release_conflict", "Try again") from None
    note(db, uid, "submit", row["_id"], release=number)
    developers.audit(request, "app.device.submit", row["_id"], release=number)
    return {"number": number, "status": "pending"}


@developer.get(
    "/releases",
    responses={
        **shape.ok(shape.DeviceReleases),
        **shape.console(
            {409: [("not_hosted", "Device apps need 21ID hosting")]},
        ),
    },
)
def versions(key: UUID, request: Request):
    state = request.app.state
    row = hosted_app(state, key, request.state.actor)
    return {
        "items": releases_of(state.db, row["_id"]),
        "assigned": assigned(state.db, row["_id"]),
    }


class Rollback(Strict):
    version: int = Field(ge=1)


@developer.post(
    "/rollback",
    responses={
        **shape.ok(shape.DeviceRolledBack),
        **shape.console(
            {409: [("release_not_approved", "Roll back to an approved release")]},
        ),
    },
)
def rollback(key: UUID, payload: Rollback, request: Request):
    """Move every terminal on a newer release back to an approved earlier one."""
    state = request.app.state
    uid = request.state.actor
    row = hosted_app(state, key, uid)
    require_deploy(request)
    db, app_id = state.db, row["_id"]
    target = approved_release(db, app_id, payload.version)
    if not target:
        raise Problem(409, "release_not_approved", "Roll back to an approved release")
    newer = [
        a
        for a in assignments(db, app_id)
        if a["assignment"]["release"] > target["number"]
    ]
    for item in newer:
        try:
            device_views.check_config(item["assignment"]["config"], target["config"])
        except device_views.Invalid as error:
            raise Problem(
                409,
                "config_mismatch",
                f"{item['name']}: the configuration does not fit release "
                f"{target['number']} ({error})",
            ) from None
    field = f"app_configs.{app_id}.release"
    for item in newer:
        update_place(
            db, item["collection"], item["key"], {"$set": {field: target["number"]}}
        )
    note(db, uid, "rollback", app_id, release=target["number"], moved=len(newer))
    developers.audit(request, "app.device.rollback", app_id, release=target["number"])
    return {"number": target["number"], "moved": len(newer)}


@console.get("")
def app_page(key: UUID, request: Request):
    """Releases, where they run and what happened; for the owner and administrators."""
    state, actor = operator(request, required=False)
    row = mini_apps.mini_app(state.db, key)
    if not row or not (
        global_role(state, actor)
        or actor == row.get("owner")
        or actor in row.get("manager_ids", [])
    ):
        raise Problem(404, "app_not_found", "Application not found")
    history = state.db.admin_audit.find(
        {"target": row["_id"], "action": {"$regex": r"^device\."}}
    ).sort("at", -1)
    return {
        "releases": releases_of(state.db, row["_id"]),
        "assigned": assigned(state.db, row["_id"]),
        "history": [
            {
                "action": h["action"],
                "at": h["at"],
                "release": h.get("release"),
                "terminal": h.get("terminal"),
                "reason": h.get("reason"),
            }
            for h in history.limit(50)
        ],
    }


# Review


class Decision(Strict):
    decision: Literal["approve", "reject"]
    reason: str = Field("", max_length=500)


@admin.post("/device-releases/{key}/{number}/decision", status_code=204)
def decide(key: UUID, number: int, payload: Decision, request: Request):
    state, actor = operator(request)
    require_recent(request)
    if payload.decision == "reject" and len(payload.reason) < 4:
        raise Problem(422, "reason_required", "Give a reason")
    status = "approved" if payload.decision == "approve" else "rejected"
    row = state.db.device_releases.find_one_and_update(
        {"app_id": str(key), "number": number, "status": "pending"},
        {
            "$set": {
                "status": status,
                "reason": payload.reason,
                "reviewed_by": actor,
                "decided_at": now(),
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    if not row:
        raise Problem(409, "revision_changed", "The release changed; reload")
    note(state.db, actor, status, str(key), release=number, reason=payload.reason)


# Assignment


def group_key(campus, location):
    return f"{campus}|{location or ''}"


def update_place(db, place, key, update, upsert=False):
    """A terminal or a group of them, each named for the Mongo role check."""
    if place == "terminals":
        return db.terminals.update_one({"_id": key}, update)
    return db.terminal_groups.update_one({"_id": key}, update, upsert=upsert)


def assignments(db, app_id):
    """Direct and group assignments of one app."""
    field = f"app_configs.{app_id}"
    query = {field: {"$exists": True}}
    for collection, rows in (
        ("terminals", db.terminals.find(query)),
        ("terminal_groups", db.terminal_groups.find(query)),
    ):
        for row in rows:
            place = " / ".join(filter(None, (row.get("campus"), row.get("location"))))
            yield {
                "collection": collection,
                "key": row["_id"],
                "name": row.get("name") or place,
                "assignment": row["app_configs"][app_id],
            }


def assigned(db, app_id):
    return [
        {
            "terminal_id": a["key"] if a["collection"] == "terminals" else None,
            "name": a["name"],
            **a["assignment"],
        }
        for a in assignments(db, app_id)
    ]


def effective(db, terminal):
    """{app_id: assignment} of a terminal: campus, then location, then its own."""
    keys = [
        group_key(terminal.get("campus"), None),
        group_key(terminal.get("campus"), terminal.get("location")),
    ]
    groups = {g["_id"]: g for g in db.terminal_groups.find({"_id": {"$in": keys}})}
    merged = {}
    for key in keys:
        merged.update(groups.get(key, {}).get("app_configs", {}))
    merged.update(terminal.get("app_configs", {}))
    return merged


def apps_of(db, terminal):
    """What this terminal may show now: [(app row, release, config)], by name."""
    found = []
    for app_id, assignment in effective(db, terminal).items():
        row = mini_apps.mini_app(db, app_id)
        if not row or row["status"] in ("suspended", "rejected"):
            continue
        release = approved_release(db, app_id, assignment["release"])
        if release and terminal["kind"] in release["kinds"]:
            row = {**row, "name": release.get("name") or row["name"]}
            found.append((row, release, assignment["config"]))
    return sorted(found, key=lambda item: item[0]["name"].casefold())


class Target(Strict):
    app_id: UUID
    terminal_id: str | None = Field(None, max_length=64)
    campus: str | None = Field(None, min_length=1, max_length=64)
    location: str | None = Field(None, max_length=128)

    def place(self, db):
        """(collection, key, fields to set when a group is first written)."""
        if bool(self.terminal_id) == bool(self.campus):
            raise Problem(422, "invalid_request", "Choose a terminal or a campus")
        if self.terminal_id:
            row = db.terminals.find_one({"_id": self.terminal_id}, {"kind": 1})
            if not row:
                raise Problem(404, "terminal_not_found", "Terminal not found")
            return "terminals", self.terminal_id, row["kind"]
        return "terminal_groups", group_key(self.campus, self.location), None


class Assignment(Target):
    release: int = Field(ge=1)
    config: dict = Field(default_factory=dict)


@admin.put("/device-assignments", status_code=204)
def assign(payload: Assignment, request: Request):
    state, actor = operator(request)
    require_recent(request)
    db, app_id = state.db, str(payload.app_id)
    row = mini_apps.mini_app(db, app_id)
    release = approved_release(db, app_id, payload.release)
    if not row or row["status"] in ("suspended", "rejected") or not release:
        raise Problem(409, "release_not_approved", "Assign an approved release")
    collection, key, kind = payload.place(db)
    if kind and kind not in release["kinds"]:
        raise Problem(409, "kind_not_supported", "The app does not run on this screen")
    try:
        device_views.check_config(payload.config, release["config"])
    except device_views.Invalid as error:
        raise Problem(422, "invalid_config", str(error)) from None
    update = {
        "$set": {
            f"app_configs.{app_id}": {
                "release": release["number"],
                "config": payload.config,
            }
        }
    }
    if collection == "terminal_groups":
        update["$setOnInsert"] = {
            "campus": payload.campus,
            "location": payload.location or "",
        }
    update_place(db, collection, key, update, upsert=not kind)
    note(db, actor, "assign", app_id, release=release["number"], terminal=key)


@admin.post("/device-assignments/remove", status_code=204)
def unassign(payload: Target, request: Request):
    state, actor = operator(request)
    require_recent(request)
    collection, key, _ = payload.place(state.db)
    app_id = str(payload.app_id)
    removed = update_place(
        state.db, collection, key, {"$unset": {f"app_configs.{app_id}": ""}}
    )
    if removed.modified_count:
        note(state.db, actor, "unassign", app_id, terminal=key)


@admin.get("/device-apps")
def device_apps(request: Request):
    """Apps with an approved release, for the assignment form."""
    state, _ = operator(request)
    items = {}
    for release in state.db.device_releases.find({"status": "approved"}).sort(
        "number", -1
    ):
        app = items.get(release["app_id"])
        if not app:
            row = mini_apps.mini_app(state.db, release["app_id"])
            if not row:
                continue
            app = items[row["_id"]] = {
                "id": row["_id"],
                "name": row["name"],
                "releases": [],
            }
        app["releases"].append(release_view(release))
    return {"items": sorted(items.values(), key=lambda a: a["name"].casefold())}


@admin.get("/device-apps/{key}/{number}/options")
def config_options(key: UUID, number: int, request: Request, campus: str = ""):
    """Names to choose from in the configuration form, asked from the app itself."""
    state, _ = operator(request)
    row = mini_apps.mini_app(state.db, str(key))
    release = approved_release(state.db, str(key), number)
    if not row or not release:
        raise Problem(409, "release_not_approved", "Assign an approved release")
    body = {
        "view": "config",
        "event": "21id.config.options",
        "device": {
            "id": "config",
            "kind": release["kinds"][0],
            "name": "",
            "campus": campus[:64] or None,
            "location": None,
            "config": {},
        },
        "user": None,
        "locale": "en",
    }
    # Imported here: mini_runtime imports this module.
    from . import mini_runtime

    try:
        with mini_runtime.app_slot(row["_id"]):
            answer = ask_door(
                state, row, release, body, ConfigOptions, user_agent="21ID-Admin"
            )
    except (AppError, HTTPException) as error:
        # An app without options: the form takes the values as typed.
        log.info("App %s offers no options: %s", row["_id"], error)
        return {"options": {}}
    return answer.model_dump()


for part in (developer, console, admin):
    router.include_router(part)


# Calling the app


class AppError(Exception):
    """The app answered badly; the terminal shows a friendly screen."""


def device_identity(terminal, config):
    return {
        "id": terminal["_id"],
        "kind": terminal["kind"],
        "name": terminal["name"],
        "campus": terminal.get("campus"),
        "location": terminal.get("location"),
        "config": config,
    }


def sign(settings, claims):
    """Same keys as launch data, another type: neither passes for the other."""
    key = mini_launch.signing_key(settings)
    header = {
        "alg": "EdDSA",
        "kid": mini_launch.key_id(key.public_key().public_bytes_raw()),
        "typ": TOKEN_TYPE,
    }
    body = ".".join(
        mini_launch.b64(
            json.dumps(part, separators=(",", ":"), ensure_ascii=False).encode()
        )
        for part in (header, claims)
    )
    return body + "." + mini_launch.b64(key.sign(body.encode()))


def identity_token(state, app_id, raw: bytes, device, user):
    stamp = int(now().timestamp())
    return sign(
        state.settings,
        {
            "iss": state.settings.mini_issuer,
            "aud": app_id,
            "iat": stamp,
            "exp": stamp + TOKEN_LIFETIME,
            "jti": secrets.token_urlsafe(12),
            # Bound to this one request body.
            "body": mini_launch.b64(hashlib.sha256(raw).digest()),
            "device": device,
            "user": user,
        },
    )


def host_request(
    state, app_id, path, method="GET", headers=None, body=None, limit=0, version=None
):
    """The app's answer through the app host, never larger than `limit` bytes.
    `version` is the hosting version the assigned release was approved with."""
    settings = state.settings
    if not (settings.mini_host_url and settings.host_internal_token):
        raise AppError("unavailable")
    started = time.monotonic()
    try:
        with state.device_http.stream(
            "POST",
            f"{settings.mini_host_url.rstrip('/')}/internal/apps/{app_id}/device",
            headers={"Authorization": "Bearer " + settings.host_internal_token},
            json={
                "path": path,
                "method": method,
                "headers": headers or {},
                "body": body,
                "version": version,
            },
            timeout=CALL_SECONDS,
        ) as response:
            if response.status_code != 200:
                raise AppError("status")
            data = bytearray()
            for chunk in response.iter_bytes():
                data += chunk
                if len(data) > limit:
                    raise AppError("too_large")
                if time.monotonic() - started > CALL_SECONDS:
                    raise AppError("slow")
    except httpx.TimeoutException:
        raise AppError("slow") from None
    except httpx.HTTPError:
        raise AppError("unavailable") from None
    return bytes(data)


class Reply(Strict):
    view: dict | None = None
    title: str = Field("", max_length=60)
    refresh_s: int | None = Field(None, ge=5, le=300)
    toast: str | None = Field(None, max_length=120)
    navigate: str | None = Field(None, pattern=f"^{NAVIGATE}$")
    # With "signin": repeat the tapped action once after sign-in.
    resume: bool = False


class Option(Strict):
    value: int | str
    title: str = Field(max_length=80)


class ConfigOptions(Strict):
    """What an administrator can pick for a property of the app's configuration."""

    options: dict[str, Annotated[list[Option], Field(max_length=200)]] = Field(
        max_length=24
    )


def post_entry(state, row, release, request_body, *, user_agent, session=None):
    """One signed request to the app's device entry; its raw answer."""
    raw = json.dumps(request_body, separators=(",", ":"), ensure_ascii=False)
    headers = {
        "content-type": "application/json",
        "user-agent": user_agent,
        "x-21id-device": identity_token(
            state,
            row["_id"],
            raw.encode(),
            request_body["device"],
            request_body["user"],
        ),
    }
    if session:
        headers["authorization"] = "Bearer " + session
    return host_request(
        state,
        row["_id"],
        release["entry"],
        "POST",
        headers,
        raw,
        device_views.MAX_VIEW_BYTES,
        version=release.get("hosting_version"),
    )


class DoorPerson(Strict):
    """Somebody who may open the door now: by account, or by nickname."""

    sub: str | None = Field(None, pattern=r"^[0-9a-f]{24}$")
    nickname: str | None = Field(None, pattern=r"^[a-z]{1,8}$")


class DoorPeople(Strict):
    people: list[DoorPerson] = Field(max_length=200)


class DoorOpened(Strict):
    ok: bool


def ask_door(state, row, release, request_body, model, *, user_agent):
    """The app's answer about one of its doors."""
    answer = post_entry(state, row, release, request_body, user_agent=user_agent)
    try:
        return model.model_validate_json(answer)
    except ValueError, RecursionError:
        raise AppError("invalid") from None


def call_app(state, row, release, request_body, *, user_agent, session=None):
    """One request to the app's device entry, its reply checked."""
    answer = post_entry(
        state, row, release, request_body, user_agent=user_agent, session=session
    )
    try:
        reply = Reply.model_validate_json(answer)
        if reply.view is not None:
            device_views.validate(reply.view)
        elif not reply.navigate:
            raise AppError("invalid")
    except ValueError, RecursionError:
        raise AppError("invalid") from None
    return reply
