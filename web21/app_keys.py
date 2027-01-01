"""Server API keys of an app: stored hashed, shown once, revocable."""

import secrets
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict

from .developers import Problem, audit, own, require_fresh
from .onboarding import digest
from .sessions import now

router = APIRouter(prefix="/api")
PREFIX = "21key_"
LIMIT = 10


async def indexes(db):
    db.app_api_keys.create_index("hash", unique=True)
    db.app_api_keys.create_index([("app_id", 1), ("created_at", -1)])


class NewKey(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # A test key sees only sandbox tokens, a live key only real ones.
    mode: Literal["live", "test"]


def present(row):
    return {
        "id": row["_id"],
        "mode": row.get("mode", "live"),
        "prefix": row["prefix"],
        "created_at": row["created_at"],
        "last_used_at": row.get("last_used_at"),
        "revoked_at": row.get("revoked_at"),
    }


def lookup(db, key):
    """(app, mode) behind a live API key, else None."""
    if key.startswith(PREFIX) and len(key) <= 200:
        row = db.app_api_keys.find_one_and_update(
            {"hash": digest(key), "revoked_at": None},
            {"$set": {"last_used_at": now()}},
        )
        app = db.web_apps.find_one({"_id": row["app_id"]}) if row else None
        if (
            app
            and app["status"] not in ("suspended", "rejected")
            # The keys of an owner who is being deleted are refused like the owner.
            and not db.user.find_one(
                {"_id": app.get("owner"), "deletion_locked_at": {"$ne": None}},
                {"_id": 1},
            )
        ):
            return app, row.get("mode", "live")
    return None


def authenticate(db, request: Request):
    """(app, mode) behind `Authorization: Bearer <API key>`."""
    header = request.headers.get("Authorization", "")
    key = header.removeprefix("Bearer ")
    found = lookup(db, key) if key != header else None
    if found:
        return found
    raise Problem(401, "invalid_key", "A valid app API key is required")


@router.get("/apps/{key}/keys")
def list_keys(key: UUID, request: Request):
    app = own(request, key)
    rows = request.app.state.db.app_api_keys.find({"app_id": app["_id"]})
    return {"items": [present(row) for row in rows.sort("created_at", -1).limit(100)]}


@router.post("/apps/{key}/keys", status_code=201)
def create_key(key: UUID, payload: NewKey, request: Request):
    db = request.app.state.db
    app = own(request, key)
    if app["status"] in ("suspended", "rejected"):
        raise Problem(409, "app_inactive", "This app is not active")
    require_fresh(request)
    if db.app_api_keys.count_documents({"app_id": app["_id"], "revoked_at": None}) >= (
        LIMIT
    ):
        raise Problem(429, "too_many_keys", "Revoke an old key first")
    prefix = f"{PREFIX}{payload.mode}_"
    secret = prefix + secrets.token_urlsafe(32)
    row = {
        "_id": str(uuid4()),
        "app_id": app["_id"],
        "mode": payload.mode,
        "hash": digest(secret),
        "prefix": secret[: len(prefix) + 6],
        "created_at": now(),
        "last_used_at": None,
        "revoked_at": None,
    }
    db.app_api_keys.insert_one(row)
    audit(request, "app.key.create", app["_id"], key_id=row["_id"])
    return {**present(row), "key": secret}


@router.delete("/apps/{key}/keys/{key_id}", status_code=204)
def revoke_key(key: UUID, key_id: UUID, request: Request):
    app = own(request, key)
    require_fresh(request)
    if not request.app.state.db.app_api_keys.update_one(
        {"_id": str(key_id), "app_id": app["_id"], "revoked_at": None},
        {"$set": {"revoked_at": now()}},
    ).matched_count:
        raise Problem(404, "key_not_found", "Key not found")
    audit(request, "app.key.revoke", app["_id"], key_id=str(key_id))
