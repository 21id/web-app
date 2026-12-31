"""The app host's owner API, proxied for the portal after an access check."""

from uuid import UUID

import httpx
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from . import developers, mini_apps
from .administration import global_role
from .developers import Problem
from .sessions import current, require_recent

router = APIRouter(prefix="/api/apps/{key}/mini")


def hosted(request, key):
    """The hosted app, for its owner, managers and administrators."""
    state = request.app.state
    uid = current(request)[2]["_id"]
    row = mini_apps.mini_app(state.db, key)
    if not row or not (
        uid == row.get("owner")
        or uid in row.get("manager_ids", [])
        or global_role(state, uid)
    ):
        raise Problem(404, "app_not_found", "Application not found")
    if row["mini"]["source"] != "hosted":
        raise Problem(409, "not_hosted", "This app is not hosted by 21ID")
    # An administrator looking into a student's app leaves a trace.
    if uid != row.get("owner") and uid not in row.get("manager_ids", []):
        developers.audit(
            request,
            "admin.mini_app.hosting",
            row["_id"],
            resource=request.url.path.rsplit("/", 1)[-1],
        )
    return row


def ask(state, method, app_id, resource="", **options):
    settings = state.settings
    unavailable = Problem(503, "hosting_unavailable", "Hosting is unavailable")
    if not (settings.mini_host_url and settings.host_internal_token):
        raise unavailable
    try:
        response = httpx.request(
            method,
            f"{settings.mini_host_url.rstrip('/')}/internal/apps/{app_id}"
            + (f"/{resource}" if resource else ""),
            headers={"Authorization": "Bearer " + settings.host_internal_token},
            timeout=10,
            **options,
        )
        if response.status_code in (404, 422):
            code = "not_found" if response.status_code == 404 else "invalid_params"
            raise Problem(response.status_code, code, "Hosting refused the request")
        response.raise_for_status()
        return None if response.status_code == 204 else response.json()
    except httpx.HTTPError, ValueError:
        raise unavailable from None


@router.get("/deployments")
def deployments(key: UUID, request: Request):
    row = hosted(request, key)
    return ask(request.app.state, "GET", row["_id"], "deployments")


class Rollback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)


@router.post("/rollback")
def rollback(key: UUID, payload: Rollback, request: Request):
    row = hosted(request, key)
    if row["status"] in ("suspended", "rejected"):
        raise Problem(409, "app_inactive", "This app is not active")
    require_recent(request)
    result = ask(
        request.app.state, "POST", row["_id"], "rollback", json=payload.model_dump()
    )
    developers.audit(request, "app.mini.rollback", row["_id"], version=payload.version)
    return result


@router.get("/logs")
def logs(
    key: UUID,
    request: Request,
    after: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=1000),
):
    row = hosted(request, key)
    return ask(
        request.app.state,
        "GET",
        row["_id"],
        "logs",
        params={"after": after, "limit": limit},
    )


@router.get("/usage")
def usage(key: UUID, request: Request):
    row = hosted(request, key)
    return ask(request.app.state, "GET", row["_id"], "usage")
