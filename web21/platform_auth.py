"""Who is behind an OAuth bearer token."""

from datetime import UTC, datetime, timedelta

import httpx
from bson import ObjectId
from fastapi import HTTPException, Request
from pymongo.errors import DuplicateKeyError

from .developers import Problem
from .sessions import now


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


def docs_client(request: Request):
    """The acting student of a token that may manage apps."""
    state = request.app.state
    claims = introspect(state, bearer_token(request))
    user = student(state.db, claims.get("sub")) if claims else None
    if not user:
        raise Problem(401, "invalid_token", "A valid access token is required")
    require_manager(state, claims)
    request.state.actor = user["_id"]
    # auth-api records the real sign-in time; a new token cannot renew it.
    signed_in = (claims.get("ext") or {}).get("auth_time")
    request.state.auth_time = (
        datetime.fromtimestamp(signed_in, UTC)
        if isinstance(signed_in, (int, float))
        else None
    )
