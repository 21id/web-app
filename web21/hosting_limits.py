"""What an administrator gives one app on the app host: database size, containers, a
reserved place, whether it learns who administers 21ID, and whether it may send
invitations by mail."""

from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from . import mini_apps
from .administration import audit, operator
from .developers import Problem
from .sessions import require_recent

router = APIRouter(prefix="/api/admin/apps/{key}/hosting")


class Limits(BaseModel):
    """Null keeps the platform's default (50 MB; two containers per owner)."""

    model_config = ConfigDict(extra="forbid")
    db_mb: int | None = Field(None, ge=1, le=1024)
    containers: int | None = Field(None, ge=1, le=5)
    reserved: bool = False
    global_admin: bool = False
    mail: bool = False


def view(row):
    stored = row.get("hosting_limits") or {}
    return {
        "hosted": row["mini"]["source"] == "hosted",
        "db_mb": stored.get("db_mb"),
        "containers": stored.get("containers"),
        "reserved": stored.get("reserved", False),
        "global_admin": row.get("admin_role", False),
        "mail": row.get("mail_allowed", False),
    }


def app_row(db, key):
    row = mini_apps.mini_app(db, key)
    if not row:
        raise Problem(404, "app_not_found", "Application not found")
    return row


@router.get("")
def read(key: UUID, request: Request):
    state, _ = operator(request)
    return view(app_row(state.db, key))


@router.put("")
def save(key: UUID, payload: Limits, request: Request):
    state, actor = operator(request)
    require_recent(request)
    row = app_row(state.db, key)
    changes = {
        "hosting_limits": payload.model_dump(exclude={"global_admin", "mail"}),
        "admin_role": payload.global_admin,
        "mail_allowed": payload.mail,
    }
    state.db.web_apps.update_one({"_id": row["_id"]}, {"$set": changes})
    audit(
        state,
        actor,
        "mini_app.hosting_limits",
        row["_id"],
        subject=row.get("owner"),
        app_id=row["_id"],
        **payload.model_dump(),
    )
    mini_apps.notify_host(state)
    return view({**row, **changes})
