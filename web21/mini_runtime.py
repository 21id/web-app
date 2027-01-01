"""The API of the app host: /api/internal/mini. Never routed from outside."""

import base64
import hashlib
import hmac
import re
import secrets
import threading
import time
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)
from redis.exceptions import RedisError

from . import (
    app_files,
    app_mail,
    app_visits,
    compatibility,
    delegated_messages,
    device_apps,
    directory,
    mini_apps,
    mini_launch,
    moderated_messages,
    platform_api,
    presence,
    school,
    security_events,
    students,
    widget_state,
)
from .administration import global_role
from .developers import DOCS_FRESH, Problem, require_confirmed
from .onboarding import digest
from .platform_auth import holder_of, introspect, require_manager, scopes_of
from .platform_auth import student as find_student
from .sessions import TERMINAL_IDLE, now

SESSION = timedelta(hours=12)
GLOBAL_PER_SECOND = 3
DAILY, DAILY_SPECIAL, DAILY_UNLISTED = 5000, 50000, 200
# Actions of the host that change what runs, or what it can reach.
FRESH_ACTIONS = frozenset({"deploy", "rollback", "secrets", "secrets.write"})
# An app that runs elsewhere deploys only its widgets here.
EXTERNAL_ACTIONS = frozenset({"read", "deploy"})
# Gateway calls share the worker threads with the portal; a slow School 21 must not
# take them all.
SCHOOL_SLOTS = threading.BoundedSemaphore(6)
# Runtime requests of one app per minute, and the part of them that is logged.
CALLS_PER_MINUTE, SESSIONS_PER_MINUTE, LOGS_PER_MINUTE = 600, 300, 120
# Threads one app, and all apps together, may hold at once: the portal needs the rest.
APP_SLOTS, ALL_SLOTS = 6, 16
PREVIEW_LIFETIME = 3600
_busy: dict[str, int] = {}
_busy_lock = threading.Lock()


def too_many(retry_after):
    return Problem(
        429,
        "rate_limited",
        "Too many requests from this app",
        headers={"Retry-After": str(retry_after)},
        retry_after=retry_after,
    )


def spend(redis, key, limit):
    """Count one use of `key` in the current minute; False once over `limit`."""
    stamp = int(time.time() // 60)
    name = f"mini:rate:{key}:{stamp}"
    try:
        used = redis.incr(name)
        if used == 1:
            redis.expire(name, 120)
    except RedisError:
        raise HTTPException(503, "Limits are unavailable") from None
    return used <= limit


@contextmanager
def app_slot(app_id):
    with _busy_lock:
        if _busy.get(app_id, 0) >= APP_SLOTS or sum(_busy.values()) >= ALL_SLOTS:
            raise too_many(1)
        _busy[app_id] = _busy.get(app_id, 0) + 1
    try:
        yield
    finally:
        with _busy_lock:
            _busy[app_id] -= 1
            if not _busy[app_id]:
                del _busy[app_id]


def preview_token(secret: str, app_id: str, expires: int) -> str:
    """Opens an unlisted app on the host; must match the host's `previewToken`."""
    digest_ = hmac.new(
        secret.encode(), f"21id-preview|{app_id}|{expires}".encode(), hashlib.sha256
    ).digest()
    return f"{expires}.{base64.urlsafe_b64encode(digest_).rstrip(b'=').decode()}"


def runtime(request: Request):
    expected = getattr(request.app.state.settings, "mini_runtime_token", "")
    header = request.headers.get("Authorization", "")
    if not expected or not secrets.compare_digest(
        header.encode(), ("Bearer " + expected).encode()
    ):
        raise Problem(401, "invalid_token", "Runtime token required")


router = APIRouter(prefix="/api/internal/mini", dependencies=[Depends(runtime)])


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# Sessions


class SessionRequest(Strict):
    app_id: UUID
    launch_data: str | None = Field(None, max_length=8192)
    access_token: str | None = Field(None, max_length=8192)


def invalid_launch():
    return Problem(401, "invalid_launch", "Open the app again from 21ID")


def from_launch(state, row, token):
    claims = mini_launch.verify(
        state.settings, token, audience=row["_id"], at=now().timestamp()
    )
    if not claims:
        raise invalid_launch()
    # Removing the record makes the launch single-use; ending sessions removes it too.
    issued = state.db.mini_launches.find_one_and_delete(
        {"_id": claims.get("jti"), "app_id": row["_id"]}
    )
    if not issued:
        raise invalid_launch()
    user = find_student(state.db, str(issued["user_id"]))
    if not user or mini_apps.fingerprint(user) != issued["account"]:
        raise invalid_launch()
    return user, claims["scopes"], claims["lang"]


def from_access_token(state, row, token):
    """A direct visit: the app signed the student in with OAuth."""
    claims = introspect(state, token)
    if not claims or claims["client_id"] != row.get("client_id"):
        raise Problem(401, "invalid_token", "A valid access token is required")
    user = find_student(state.db, claims.get("sub"))
    if not user:
        raise Problem(401, "invalid_token", "A valid access token is required")
    declared = set(row["mini"]["scopes"]) - mini_apps.SPECIAL_SCOPES
    scopes = (scopes_of(claims) & declared) | {"openid"}
    mode = mini_apps.availability(state.db, row, user["_id"])
    if mode == "listed":
        scopes |= set(row.get("special_scopes", []))
    return user, sorted(scopes), user.get("language") or "en"


def session_user(db, user, scopes, lang, mode):
    return {
        **mini_apps.claims_of(db, user, scopes),
        "scopes": sorted(scopes),
        "lang": lang,
        "sandbox": mode == "test",
    }


@router.post("/session")
def create_session(payload: SessionRequest, request: Request):
    state = request.app.state
    if bool(payload.launch_data) == bool(payload.access_token):
        raise Problem(422, "invalid_request", "Send launch_data or access_token")
    row = mini_apps.mini_app(state.db, payload.app_id)
    if not row or row["status"] in ("suspended", "rejected"):
        raise Problem(403, "app_inactive", "This app is not active")
    if not spend(state.redis, "session:" + row["_id"], SESSIONS_PER_MINUTE):
        raise too_many(60)
    with app_slot(row["_id"]):
        return open_session(state, row, payload)


def open_session(state, row, payload: SessionRequest):
    if payload.launch_data:
        via = "launch"
        user, scopes, lang = from_launch(state, row, payload.launch_data)
    else:
        via = "oauth"
        user, scopes, lang = from_access_token(state, row, payload.access_token)
    mode = mini_apps.availability(state.db, row, user["_id"])
    if not mode:
        raise Problem(403, "app_inactive", "This app is not active")
    if via == "launch" and not mini_apps.agreed(
        row,
        state.db.mini_consents.find_one({"app_id": row["_id"], "user_id": user["_id"]}),
    ):
        raise Problem(403, "consent_required", "The student has not allowed access")
    if mode == "listed":
        app_visits.record(state, row, user["_id"])
    raw = "21mini_" + secrets.token_urlsafe(32)
    expires = now() + SESSION
    state.db.mini_sessions.insert_one(
        {
            "_id": digest(raw),
            "app_id": row["_id"],
            "user_id": user["_id"],
            "account": mini_apps.fingerprint(user),
            "scopes": scopes,
            "via": via,
            "lang": lang,
            "expires_at": expires,
        }
    )
    return {
        "session": raw,
        "expires_at": expires,
        "user": session_user(state.db, user, scopes, lang, mode),
    }


def resolve_session(state, row, raw):
    """(user, scopes) of a live session, re-checked against the app and consent."""
    db = state.db
    record = db.mini_sessions.find_one(
        {"_id": digest(raw), "app_id": row["_id"], "expires_at": {"$gt": now()}}
    )
    ended = Problem(401, "invalid_session", "The session has ended")
    if not record:
        raise ended
    user = db.user.find_one(
        {"_id": record["user_id"], "is_verified": True, "deletion_locked_at": None}
    )
    if not user or mini_apps.fingerprint(user) != record["account"]:
        raise ended
    mode = mini_apps.availability(db, row, user["_id"])
    if not mode:
        raise ended
    if record["via"] == "terminal" and not db.terminal_sessions.find_one(
        {
            "_id": record["terminal_session"],
            "terminal": record["terminal"],
            "expires": {"$gt": now()},
            "last_seen": {"$gt": now() - TERMINAL_IDLE},
        },
        {"_id": 1},
    ):
        raise ended
    scopes = set(record["scopes"])
    declared = set(row["mini"]["scopes"]) - mini_apps.SPECIAL_SCOPES
    special = set(row.get("special_scopes", [])) if mode == "listed" else set()
    if record["via"] in ("launch", "terminal"):
        allowed = mini_apps.consented(db, row["_id"], user["_id"])
        declared &= allowed | mini_apps.NO_CONSENT
    if mode == "listed":
        app_visits.record(state, row, user["_id"])
    return user, scopes & (declared | special | {"openid"})


# Deploy authorization and the app list


class Authorize(Strict):
    access_token: str = Field(min_length=1, max_length=8192)
    app_id: UUID
    action: Literal[
        "read", "deploy", "rollback", "secrets", "secrets.read", "secrets.write"
    ]


@router.post("/authorize")
def authorize(payload: Authorize, request: Request):
    state = request.app.state
    claims = introspect(state, payload.access_token)
    user = find_student(state.db, claims.get("sub")) if claims else None
    if not user:
        raise Problem(401, "invalid_token", "Sign in with the 21ID CLI or docs")
    require_manager(state, claims)
    row = mini_apps.mini_app(state.db, payload.app_id)
    uid = user["_id"]
    allowed = bool(
        row
        and (row["mini"]["source"] == "hosted" or payload.action in EXTERNAL_ACTIONS)
        and row["status"] not in ("suspended", "rejected")
        and (uid == row.get("owner") or uid in row.get("manager_ids", []))
    )
    if payload.action in FRESH_ACTIONS:
        # auth-api records the real sign-in time; a refreshed token keeps it.
        signed_in = (claims.get("ext") or {}).get("auth_time")
        stale = not isinstance(signed_in, (int, float)) or (
            now() - datetime.fromtimestamp(signed_in, UTC) > DOCS_FRESH
        )
        security_events.write(
            state.db,
            action="mini.cli.authorize",
            outcome="ok" if allowed and not stale else "denied",
            actor_id=uid,
            request=request,
            meta={"app_id": str(payload.app_id), "action": payload.action},
        )
        if allowed and stale:
            raise Problem(428, "recent_sign_in_required", "Sign in again to continue.")
    # Reading or changing secrets takes a tap in Telegram besides the sign-in.
    if allowed and payload.action.startswith("secrets"):
        require_confirmed(state.db, holder_of(claims), uid, "secrets")
    return {
        "allowed": allowed,
        "user_id": str(uid),
        "app": {
            "id": row["_id"],
            "name": row["name"],
            "slug": row["mini"]["slug"],
            "status": row["mini"]["status"],
        }
        if allowed
        else None,
    }


class Release(Strict):
    app_id: UUID
    version: int = Field(ge=1)
    compatibility_date: str = Field(max_length=10)
    compatibility_flags: list[str] = Field(max_length=64)


@router.post("/release", status_code=204)
def set_release(payload: Release, request: Request):
    """Which release is live, with the date and flags it was deployed with."""
    if not compatibility.known_date(
        payload.compatibility_date
    ) or not compatibility.known_flags(payload.compatibility_flags):
        raise Problem(422, "invalid_params", "Unknown compatibility date or flag")
    if not request.app.state.db.web_apps.update_one(
        {"_id": str(payload.app_id), "mini": {"$exists": True}},
        {"$set": {"release": payload.model_dump(exclude={"app_id"})}},
    ).matched_count:
        raise Problem(404, "app_not_found", "Application not found")


class Quota(Strict):
    app_id: UUID
    used_bytes: int = Field(ge=0)
    limit_bytes: int = Field(gt=0)


@router.post("/quota", status_code=204)
def quota(payload: Quota, request: Request):
    """The app host saw a database nearly full: the owner is told, once a week at most."""
    db = request.app.state.db
    if payload.used_bytes < payload.limit_bytes * 0.8:
        return
    row = db.web_apps.find_one_and_update(
        {
            "_id": str(payload.app_id),
            "$or": [
                {"quota_warned_at": {"$exists": False}},
                {"quota_warned_at": {"$lte": now() - timedelta(days=7)}},
            ],
        },
        {"$set": {"quota_warned_at": now()}},
    )
    if not row or not row.get("owner"):
        return
    db.web_delivery_outbox.insert_one(
        {
            "_id": str(uuid4()),
            "kind": "app_quota",
            "subject": row["owner"],
            "app_name": row["name"],
            "percent": min(payload.used_bytes * 100 // payload.limit_bytes, 100),
            "limit_mb": payload.limit_bytes // (1024 * 1024),
            "status": "pending",
            "created_at": now(),
        }
    )


class People(Strict):
    app_id: UUID
    user_ids: list[str] = Field(max_length=100)


@router.post("/people")
def people(payload: People, request: Request):
    """Nicknames of those who deployed; an erased account has none."""
    ids = [ObjectId(u) for u in payload.user_ids if ObjectId.is_valid(u)]
    return {
        "items": {
            str(u["_id"]): u["nickname"]
            for u in request.app.state.db.user.find(
                {"_id": {"$in": ids}, "is_verified": True}, {"nickname": 1}
            )
        }
    }


def origin_of(url):
    """The only place a widget of an external app may get its data from."""
    parts = urlsplit(url or "")
    return f"{parts.scheme}://{parts.netloc}"


@router.get("/apps")
def hosted_apps(request: Request):
    db = request.app.state.db
    domains: dict[str, list[str]] = {}
    for row in db.mini_domains.find({"status": {"$in": ["verified", "failing"]}}):
        domains.setdefault(row["app_id"], []).append(row["domain"])
    pinned, served = widget_state.pins(db), widget_state.served(db)
    screens = device_apps.pins(db)
    return {
        "items": [
            {
                "id": row["_id"],
                "owner": str(row.get("owner", "")),
                # Anything else is served only to insiders, with a preview token.
                "listed": mini_apps.listed(row),
                "slug": row["mini"]["slug"],
                "status": "suspended"
                if row["status"] in ("suspended", "rejected")
                else row["mini"]["status"],
                "hidden": bool(row["mini"].get("hidden")),
                "domains": sorted(domains.get(row["_id"], [])),
                "external": origin_of(row["mini"]["url"])
                if row["mini"]["source"] == "external"
                else None,
                "pinned_deployments": sorted(
                    {*pinned.get(row["_id"], []), *screens.get(row["_id"], [])}
                ),
                "limits": row.get("hosting_limits"),
                "widget_deployments": served.get(row["_id"], []),
                # The host compares it with what is live and corrects it.
                "release": row.get("release"),
            }
            for row in db.web_apps.find({"mini": {"$exists": True}})
        ]
    }


@router.get("/api-logs")
def api_logs(app_id: UUID, request: Request):
    return {"items": mini_apps.log_rows(request.app.state.db, str(app_id))}


# The gateway


class Empty(Strict):
    pass


class Page(Strict):
    limit: int = Field(50, ge=1, le=1000)
    offset: int = Field(0, ge=0, le=100000)


class Projects(Page):
    status: (
        Literal["ASSIGNED", "REGISTERED", "IN_PROGRESS", "ACCEPTED", "FAILED"] | None
    ) = None


class Search(Strict):
    q: str = Field("", max_length=80)
    campus: str | None = None
    wave: str | None = None
    tribe: str | None = None
    parallel: Literal["core", "intensive"] | None = None
    after: str | None = Field(None, max_length=200)
    limit: int = Field(20, ge=1, le=50)


class Login(Strict):
    login: str = Field(pattern=r"^[A-Za-z0-9]{1,32}$")


class StudentPage(Login, Page):
    pass


class StudentProjects(Login, Projects):
    pass


class CampusStudents(Page):
    campusId: UUID


class Project(Strict):
    projectId: int = Field(ge=1)


class Logtime(Strict):
    start: date = Field(alias="from")
    end: date = Field(alias="to")

    @model_validator(mode="after")
    def ordered(self):
        if not timedelta() <= self.end - self.start <= timedelta(weeks=53):
            raise ValueError("Use at most 53 weeks")
        return self


def me(ctx, params):
    claims = mini_apps.claims_of(ctx.state.db, ctx.user, ctx.scopes)
    if ctx.shared:
        # A shared screen's token. The app refuses it without the screen's signature,
        # and administration is not offered there.
        claims["screen"] = True
    # Only an app an administrator marked learns it.
    elif ctx.app.get("admin_role") and global_role(ctx.state, ctx.user["_id"]):
        claims["global_admin"] = True
    return claims


def contacts(ctx, params):
    return students.contacts(ctx.state.db, ctx.user)


def communities(ctx, params):
    return platform_api.my_communities(ctx.request, (ctx.user, ctx.app))


def card(ctx, params):
    return platform_api.my_card(ctx.request, (ctx.user, ctx.app))


def search(ctx, params: Search):
    if params.q.strip().startswith("@"):
        raise Problem(422, "invalid_params", "Check the search filters")
    directory.throttle(
        ctx.state, f"mini-directory:{ctx.app['_id']}:{ctx.user['_id']}", 1
    )
    return directory.search(ctx.state, **params.model_dump())


def send_message(ctx, params: delegated_messages.Send):
    # Real messages reach real students, so only a reviewed app may send them.
    if ctx.mode != "listed":
        raise Problem(403, "sandbox", "Messages work after the app is listed")
    return delegated_messages.send(params, ctx.request, (ctx.user, ctx.app))


def moderated(handler):
    def run(ctx, params):
        return handler(ctx.state, ctx.app["_id"], ctx.user, params)

    return run


# method: (scope, params model, handler)
ID_METHODS: dict[str, tuple] = {
    "me": ("openid", Empty, me),
    "contacts": ("contacts:read", Empty, contacts),
    "communities": ("communities:read", Empty, communities),
    "card": ("card:read", Empty, card),
    "directory.search": ("directory:read", Search, search),
    "messages.send": ("messages:send", delegated_messages.Send, send_message),
    **{
        "moderated." + name: ("messages:moderated", model, moderated(handler))
        for name, model, handler in (
            ("submit", moderated_messages.Submit, moderated_messages.submit),
            ("mine", moderated_messages.Listing, moderated_messages.mine),
            ("received", moderated_messages.Listing, moderated_messages.received),
            ("guess", moderated_messages.Guess, moderated_messages.guess),
            ("wall", moderated_messages.Listing, moderated_messages.wall),
            (
                "admin_list",
                moderated_messages.AdminListing,
                moderated_messages.admin_list,
            ),
            (
                "admin_update",
                moderated_messages.AdminUpdate,
                moderated_messages.admin_update,
            ),
            (
                "admin_decide",
                moderated_messages.AdminDecide,
                moderated_messages.admin_decide,
            ),
            (
                "admin_delete",
                moderated_messages.AdminDelete,
                moderated_messages.admin_delete,
            ),
            (
                "admin_image",
                moderated_messages.AdminImage,
                moderated_messages.admin_image,
            ),
            (
                "admin_broadcast",
                moderated_messages.AdminBroadcast,
                moderated_messages.admin_broadcast,
            ),
        )
    },
}

# The signed-in student's own data: method -> (path suffix, params).
OWN: dict[str, tuple] = {
    "profile": ("", Empty),
    "projects": ("/projects", Projects),
    "points": ("/points", Empty),
    "xpHistory": ("/experience-history", Page),
    "skills": ("/skills", Empty),
    "coalition": ("/coalition", Empty),
    "badges": ("/badges", Empty),
    "logtime": ("/logtime", Logtime),
    "feedback": ("/feedback", Empty),
}
# Own data that needs more than school:read.
OWN_SCOPES = {
    "logtime": "school:logtime:read",
    "feedback": "school:feedback:read",
}
# The averages only; anything else School 21 adds could name a reviewer.
FEEDBACK = tuple(
    "averageVerifier" + name
    for name in ("Punctuality", "Interest", "Thoroughness", "Friendliness")
)

# Any student, only with school:students:read.
ALL: dict[str, tuple] = {
    "campuses": ("/v1/campuses", Empty),
    "campusStudents": ("/v1/campuses/{campusId}/participants", CampusStudents),
    "student": ("/v1/participants/{login}", Login),
    "studentProjects": ("/v1/participants/{login}/projects", StudentProjects),
    "studentPoints": ("/v1/participants/{login}/points", Login),
    "studentXpHistory": (
        "/v1/participants/{login}/experience-history",
        StudentPage,
    ),
    "studentCoalition": ("/v1/participants/{login}/coalition", Login),
    "projects.graph": ("/v1/graph", Empty),
    "project": ("/v1/projects/{projectId}", Project),
}


def limited_school(retry_after):
    return Problem(
        429,
        "school21_limited",
        "School 21 limit reached",
        headers={"Retry-After": str(retry_after)},
        retry_after=retry_after,
    )


def school_budget(state, app_id, daily, listed):
    """1/s per app, 3/s for all apps together, then a daily total per app.

    Apps that are not listed share 1/s and get a small daily total.

    The shared cap leaves the School 21 account room for the bot's sign-ins.
    """
    redis = state.redis
    stamp = time.time()
    day_key = f"mini:s21:day:{app_id}:{int(stamp // 86400)}"
    try:
        if int(redis.get(day_key) or 0) >= daily:
            raise limited_school(86400 - int(stamp % 86400))
        if not redis.set("mini:s21:app:" + app_id, "1", nx=True, ex=1):
            raise limited_school(1)
        if not listed and not redis.set("mini:s21:unlisted", "1", nx=True, ex=1):
            raise limited_school(1)
        # Each slot frees a second after its use, so no burst crosses a boundary.
        if not any(
            redis.set(f"mini:s21:slot:{slot}", "1", nx=True, ex=1)
            for slot in range(GLOBAL_PER_SECOND)
        ):
            raise limited_school(1)
        redis.incr(day_key)
        redis.expire(day_key, 2 * 86400)
    except RedisError:
        raise HTTPException(503, "School 21 limits are unavailable") from None


class Call(Strict):
    app_id: UUID
    session: str | None = Field(None, max_length=200)
    api: Literal["21id", "school21", "files", "mail", "screens"]
    method: str = Field(max_length=64)
    params: dict[str, Any] = Field(default_factory=dict, max_length=32)


class Context:
    def __init__(self, request, app):
        self.request = request
        self.state = request.app.state
        self.app = app
        self.user = None
        self.scopes: set[str] = set()
        self.mode = None
        # A session opened at a 21ID screen.
        self.shared = False


def parsed(model, params):
    try:
        return model.model_validate(params)
    except ValidationError as error:
        where = ".".join(str(p) for p in error.errors()[0]["loc"])
        raise Problem(422, "invalid_params", f"Check {where or 'params'}") from None


def no_session(app):
    """A visitor, which is normal for an app that opens without sign-in."""
    if compatibility.has(app, "optional_sign_in"):
        return Problem(401, "unauthenticated", "The student has not signed in")
    return Problem(401, "invalid_session", "A student session is required")


def insufficient(scope):
    return Problem(403, "insufficient_scope", f"Permission {scope} is required")


def logtime(data, start: date, end: date):
    """School 21 answers one weekly average; `next` asks for the week after."""
    monday = start - timedelta(days=start.weekday())
    following = monday + timedelta(weeks=1)
    return {
        "week": monday.isoformat(),
        "hours": data if type(data) in (int, float) else None,
        "next": following.isoformat() if following <= end else None,
    }


def school21(ctx, method, params):
    special = "school:students:read" in ctx.app.get("special_scopes", [])
    shape = None
    if method in ALL:
        # A grant is for the reviewed, listed app, with or without a student.
        if not special or not mini_apps.listed(ctx.app):
            raise insufficient("school:students:read")
        path, model = ALL[method]
        values = parsed(model, params).model_dump(mode="json", exclude_none=True)
        for name in ("campusId", "login", "projectId"):
            if name in values:
                value = str(values.pop(name))
                path = path.replace("{" + name + "}", value.lower())
    elif method in OWN:
        if not ctx.user:
            raise no_session(ctx.app)
        scope = OWN_SCOPES.get(method, "school:read")
        if scope not in ctx.scopes:
            raise insufficient(scope)
        suffix, model = OWN[method]
        given = parsed(model, params)
        values = given.model_dump(mode="json", exclude_none=True)
        if method == "logtime":
            values = {"date": values["start"]}

            def shape(data):
                return logtime(data, given.start, given.end)

        elif method == "feedback":

            def shape(data):
                row = data if isinstance(data, dict) else {}
                return {name: row.get(name) for name in FEEDBACK}

        if ctx.user.get("account_type"):
            raise Problem(
                403, "not_a_student", "Staff accounts have no School 21 data."
            )
        login = ctx.user.get("nickname", "")
        if not re.fullmatch(r"[A-Za-z]{1,8}", login):
            raise Problem(422, "invalid_params", "Invalid School 21 nickname")
        path = f"/v1/participants/{login.lower()}{suffix}"
    else:
        raise Problem(404, "unknown_method", "Unknown method")
    listed = mini_apps.listed(ctx.app)
    if not SCHOOL_SLOTS.acquire(blocking=False):
        raise limited_school(1)
    try:
        daily = DAILY_UNLISTED if not listed else DAILY_SPECIAL if special else DAILY
        school_budget(ctx.state, ctx.app["_id"], daily, listed)
        data = school.fetch(ctx.state, path, values)
        return shape(data) if shape else data
    finally:
        SCHOOL_SLOTS.release()


def identity(ctx, method, params):
    if method not in ID_METHODS:
        raise Problem(404, "unknown_method", "Unknown method")
    scope, model, handler = ID_METHODS[method]
    if not ctx.user:
        raise no_session(ctx.app)
    # A session alone never proves a grant: the app must hold it now, and be listed.
    revoked = scope in mini_apps.SPECIAL_SCOPES and not (
        scope in ctx.app.get("special_scopes", []) and ctx.mode == "listed"
    )
    if revoked or scope not in ctx.scopes:
        raise insufficient(scope)
    # An app's own list of administrators is not enough for other students' words.
    if method.startswith("moderated.admin_") and not global_role(
        ctx.state, ctx.user["_id"]
    ):
        raise Problem(403, "admin_required", "Global administrators only")
    return handler(ctx, parsed(model, params))


def files(ctx, method, params):
    model, handler = app_files.METHODS[method]
    return handler(ctx.state, ctx.app["_id"], parsed(model, params))


# What an app's server does for itself; each handler checks the app's right and, where
# it needs one, the student.
SERVER_METHODS: dict[str, dict[str, tuple]] = {
    "mail": {"invite": (app_mail.Invite, app_mail.invite)},
    "screens": {"redeem": (presence.Redeem, presence.redeem)},
}


def server_call(ctx, api, method, params):
    model, handler = SERVER_METHODS[api][method]
    return handler(ctx, parsed(model, params))


@router.post("/call")
def call(payload: Call, request: Request):
    state = request.app.state
    row = mini_apps.mini_app(state.db, payload.app_id)
    if not row:
        raise Problem(404, "app_not_found", "Application not found")
    if not spend(state.redis, "call:" + row["_id"], CALLS_PER_MINUTE):
        raise too_many(60)
    # Refused before anything is logged: made-up names cost no storage.
    methods = {
        "21id": ID_METHODS,
        "school21": OWN | ALL,
        "files": app_files.METHODS,
        **SERVER_METHODS,
    }[payload.api]
    if payload.method not in methods:
        raise Problem(404, "unknown_method", "Unknown method")
    with app_slot(row["_id"]):
        return run_call(request, row, payload)


def run_call(request: Request, row, payload: Call):
    state = request.app.state
    ctx = Context(request, row)
    started = time.monotonic()
    status = 500
    try:
        if row["status"] in ("suspended", "rejected"):
            raise Problem(403, "app_inactive", "This app is not active")
        if payload.session:
            ctx.user, ctx.scopes = resolve_session(state, row, payload.session)
            ctx.mode = mini_apps.availability(state.db, row, ctx.user["_id"])
            ctx.shared = bool(
                state.db.mini_sessions.find_one(
                    {"_id": digest(payload.session), "via": "terminal"}, {"_id": 1}
                )
            )
        if payload.api in SERVER_METHODS:
            result = server_call(ctx, payload.api, payload.method, payload.params)
        else:
            handler = {"school21": school21, "21id": identity, "files": files}[
                payload.api
            ]
            result = handler(ctx, payload.method, payload.params)
        status = 200
        return result
    except HTTPException as error:
        status = error.status_code
        raise
    finally:
        if spend(state.redis, "log:" + row["_id"], LOGS_PER_MINUTE):
            log_call(state, row, ctx, payload, status, started)


def log_call(state, row, ctx, payload, status, started):
    state.db.mini_api_logs.insert_one(
        {
            "_id": str(ObjectId()),
            "app_id": row["_id"],
            "user_id": ctx.user["_id"] if ctx.user else None,
            "api": payload.api,
            "method": payload.method,
            "status": status,
            "ms": round((time.monotonic() - started) * 1000),
            "at": now(),
        }
    )
