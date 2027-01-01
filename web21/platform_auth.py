"""Who is behind an OAuth bearer token."""

from datetime import UTC, datetime, timedelta

import httpx
from bson import ObjectId
from fastapi import HTTPException, Request
from pymongo.errors import DuplicateKeyError

from . import app_visits
from .developers import Problem
from .sessions import now

SEEN_EVERY = timedelta(minutes=10)
# A token from a sign-in this recent is a student at the app, not its server working later.
SIGNING_IN = timedelta(minutes=30)


def bearer_token(request: Request):
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer ") or not 7 < len(header) <= 8192:
        raise Problem(401, "invalid_token", "A valid access token is required")
    return header[7:]


def introspect(state, token):
    """Claims of an active Hydra access token, or None. Refresh tokens do not count."""
    try:
        claims = (
            state.hydra.post("/admin/oauth2/introspect", data={"token": token})
            .raise_for_status()
            .json()
        )
    except httpx.HTTPError, ValueError:
        raise HTTPException(503, "Token introspection unavailable") from None
    if (
        not isinstance(claims, dict)
        or claims.get("active") is not True
        or claims.get("token_use", "access_token") != "access_token"
        or not isinstance(claims.get("client_id"), str)
    ):
        return None
    return claims


def scopes_of(claims):
    return set((claims.get("scope") or "").split())


def student(db, subject):
    if not isinstance(subject, str) or not ObjectId.is_valid(subject):
        return None
    return db.user.find_one(
        {"_id": ObjectId(subject), "is_verified": True, "deletion_locked_at": None}
    )


def record_use(db, user_id, client_id):
    """When a student's app last used their token, written at most once an hour."""
    stamp = now()
    try:
        db.web_client_usage.update_one(
            {
                "_id": f"{user_id}:{client_id}",
                "at": {"$lt": stamp - timedelta(hours=1)},
            },
            {"$set": {"at": stamp}},
            upsert=True,
        )
    except DuplicateKeyError:
        pass  # Recorded within the hour.


def require(scope):
    """Production data: an approved app, its real student, and the granted scope.

    Test clients and `21test_` tokens never pass: neither is an approved client.
    """

    def check(request: Request):
        state = request.app.state
        claims = introspect(state, bearer_token(request))
        if not claims:
            raise Problem(401, "invalid_token", "A valid access token is required")
        app = state.db.web_apps.find_one(
            {"client_id": claims["client_id"], "status": "approved"}
        )
        if not app:
            raise Problem(403, "app_inactive", "This app is not active")
        user = student(state.db, claims.get("sub"))
        if not user:
            raise Problem(401, "invalid_token", "A valid access token is required")
        # The app's current registration also bounds what an older token may do.
        if scope not in scopes_of(claims) or scope not in app["scopes"]:
            raise Problem(403, "insufficient_scope", f"Permission {scope} is required")
        record_use(state.db, user["_id"], claims["client_id"])
        signed_in = (claims.get("ext") or {}).get("auth_time")
        if (
            isinstance(signed_in, (int, float))
            and now().timestamp() - signed_in < SIGNING_IN.total_seconds()
        ):
            app_visits.record(state, app, user["_id"])
        return user, app

    return check


def require_manager(state, claims):
    """`apps:manage` works only for the first-party docs and CLI clients.

    403, not 401: the token is good, and signing in again would not by itself help.
    """
    cli = getattr(state.settings, "cli_client_id", "21id-cli")
    if claims["client_id"] not in (state.settings.docs_client_id, cli):
        raise Problem(403, "client_not_allowed", "This client may not manage apps")
    if "apps:manage" not in scopes_of(claims):
        raise Problem(403, "insufficient_scope", "Permission apps:manage is required")
    if claims["client_id"] == cli and (grant := grant_of(claims)):
        _seen_login(state.db, grant, claims.get("sub"))


def grant_of(claims):
    """The id of the sign-in this token came from; refreshing keeps it."""
    grant = (claims.get("ext") or {}).get("grant")
    return grant if isinstance(grant, str) and grant else None


def holder_of(claims):
    """Who a confirmation belongs to: one CLI login, or one client of older tokens."""
    return "token:" + (grant_of(claims) or claims["client_id"])


def _seen_login(db, grant, subject):
    """Refuse a CLI login the student ended; note when each one was last used."""
    if not isinstance(subject, str) or not ObjectId.is_valid(subject):
        return
    row = db.web_cli_logins.find_one({"_id": grant}, {"revoked_at": 1, "last_seen": 1})
    if row and row.get("revoked_at"):
        raise Problem(401, "invalid_token", "This CLI login was ended. Sign in again.")
    stamp = now()
    if not row or not row.get("last_seen") or row["last_seen"] < stamp - SEEN_EVERY:
        db.web_cli_logins.update_one(
            {"_id": grant},
            {
                "$set": {"last_seen": stamp},
                "$setOnInsert": {"subject": ObjectId(subject), "created_at": stamp},
            },
            upsert=True,
        )


def docs_client(request: Request):
    """The acting student of a token that may manage apps."""
    state = request.app.state
    claims = introspect(state, bearer_token(request))
    user = student(state.db, claims.get("sub")) if claims else None
    if not user:
        raise Problem(401, "invalid_token", "A valid access token is required")
    require_manager(state, claims)
    request.state.actor = user["_id"]
    request.state.holder = holder_of(claims)
    # auth-api records the real sign-in time; a new token cannot renew it.
    signed_in = (claims.get("ext") or {}).get("auth_time")
    request.state.auth_time = (
        datetime.fromtimestamp(signed_in, UTC)
        if isinstance(signed_in, (int, float))
        else None
    )
