"""The bearer API under /api/v1: student data, action introspection, sandbox.

`python -m web21.platform_api register-docs-client <redirect_uri>...` registers
the first-party docs client in Hydra.
"""

import argparse
from datetime import UTC, datetime
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from . import api_schemas as shape
from . import (
    app_actions,
    app_keys,
    app_notifications,
    compatibility,
    delegated_messages,
    developers,
    directory,
    mini_apps,
    mini_domains,
    students,
)
from .apps import client_path
from .cards import display_card
from .config import Settings
from .developers import Problem
from .onboarding import digest
from .platform_auth import bearer_token, docs_client, introspect, require, scopes_of
from .platform_auth import student as find_student
from .sessions import now

router = APIRouter(prefix="/api/v1")
INTROSPECT_PATH = "/api/v1/actions/introspect"


# Cross-app actions


class Token(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=8192)


def test_token(db, raw):
    """The app behind a live `21test_` token."""
    proof = db.web_test_tokens.find_one(
        {"hash": digest(raw), "expires_at": {"$gt": now()}}
    )
    if not proof:
        return None, None
    app = db.web_apps.find_one({"_id": proof["_id"], "test_enabled": True})
    return app, proof


def token_holder(state, raw):
    """(app, claims, sandbox) for any token a provider may be handed, else None."""
    db = state.db
    if raw.startswith("21test_"):
        app, proof = test_token(db, raw)
        if not app:
            return None
        claims = {
            "sub": "test-" + app["test_client_id"],
            "client_id": app["test_client_id"],
            "scope": " ".join(app["scopes"]),
            "exp": int(proof["expires_at"].timestamp()),
        }
        return app, claims, True
    claims = introspect(state, raw)
    if not claims:
        return None
    client_id = claims["client_id"]
    app = db.web_apps.find_one({"client_id": client_id, "status": "approved"})
    if app:
        return (app, claims, False) if find_student(db, claims.get("sub")) else None
    app = db.web_apps.find_one(
        {
            "test_client_id": client_id,
            "test_enabled": True,
            "status": {"$nin": ["suspended", "rejected"]},
        }
    )
    if not app:
        return None
    # A test client only ever sees its pairwise subject.
    subject = claims.get("obfuscated_subject") or claims.get("sub")
    return app, {**claims, "sub": subject}, True


@router.post(
    "/actions/introspect",
    responses={
        **shape.ok(shape.Introspection),
        **shape.errors(
            {401: [("invalid_key", "A valid app API key is required")]},
            {422: ["token: Field required"]},
        ),
    },
)
def introspect_actions(payload: Token, request: Request):
    """A provider learns only about its own actions on a token, never anything else."""
    state = request.app.state
    provider, mode = app_keys.authenticate(state.db, request)
    inactive = {"active": False}
    holder = token_holder(state, payload.token)
    if not holder:
        return inactive
    app, claims, sandbox = holder
    # A live key never sees a sandbox token, and a test key sees nothing else.
    if sandbox != (mode == "test"):
        return inactive
    if not sandbox and provider["status"] != "approved":
        return inactive
    requested = scopes_of(claims) & set(app["scopes"])
    mine = sorted(
        row["_id"]
        for row in state.db.app_actions.find(
            {
                "_id": {"$in": list(requested)},
                "app_id": provider["_id"],
                "status": {"$ne": "rejected"} if sandbox else "approved",
            }
        )
    )
    if not mine:
        return inactive
    expires = claims.get("exp")
    return {
        "active": True,
        "sub": claims.get("sub"),
        "client_id": claims["client_id"],
        "client_name": app["name"],
        "scopes": mine,
        "sandbox": sandbox,
        "expires_at": datetime.fromtimestamp(expires, UTC) if expires else None,
    }


# Student data for approved apps


@router.get(
    "/directory",
    responses={
        **shape.ok(shape.ApiStudentPage),
        **shape.errors(
            {
                **shape.BEARER,
                422: [
                    ("invalid_query", "Check the search filters"),
                    ("invalid_cursor", "Refresh the list."),
                ],
                429: [("rate_limited", "Please wait a moment.")],
            },
            {422: ["limit: Input should be a valid integer"]},
        ),
    },
)
def search_directory(
    request: Request,
    caller: Annotated[tuple, Depends(require("directory:read"))],
    q: str = "",
    campus: str | None = None,
    wave: str | None = None,
    tribe: str | None = None,
    parallel: str | None = None,
    after: str | None = None,
    limit: int = 20,
):
    user, app = caller
    if (
        len(q) > 80
        # Username lookup is for signed-in students on the portal only.
        or q.strip().startswith("@")
        or parallel not in (None, "", "core", "intensive")
        or (not 1 <= limit <= 50)
        or len(after or "") > 200
    ):
        raise Problem(422, "invalid_query", "Check the search filters")
    directory.throttle(request.app.state, f"v1-directory:{app['_id']}:{user['_id']}", 1)
    return directory.search(
        request.app.state,
        q=q,
        campus=campus,
        wave=wave,
        tribe=tribe,
        parallel=parallel,
        after=after,
        limit=limit,
    )


@router.get(
    "/me/contacts",
    responses={**shape.ok(shape.ApiContacts), **shape.errors(shape.BEARER)},
)
def my_contacts(
    request: Request, caller: Annotated[tuple, Depends(require("contacts:read"))]
):
    return students.contacts(request.app.state.db, caller[0])


@router.get(
    "/me/communities",
    responses={**shape.ok(shape.Communities), **shape.errors(shape.BEARER)},
)
def my_communities(
    request: Request, caller: Annotated[tuple, Depends(require("communities:read"))]
):
    rows = request.app.state.db.chat.find(
        {"community_id": {"$in": caller[0].get("communities", [])}},
        {"community_id": 1, "title": 1},
    )
    return {
        "items": [
            {"id": str(row["community_id"]), "title": row["title"]}
            for row in rows
            if row.get("title")
        ]
    }


@router.get(
    "/me/card",
    responses={**shape.ok(shape.MyCard), **shape.errors(shape.BEARER)},
)
def my_card(request: Request, caller: Annotated[tuple, Depends(require("card:read"))]):
    card = display_card(
        request.app.state.db.web_cards.find_one({"_id": caller[0]["_id"]})
    )
    return {
        "card": {key: card.get(key) for key in ("student_id", "document", "issued_at")}
        if card
        else None
    }


@router.get(
    "/me/school",
    responses={**shape.ok(shape.SchoolData), **shape.errors(shape.BEARER)},
)
def my_school(
    request: Request, caller: Annotated[tuple, Depends(require("school:read"))]
):
    user = caller[0]
    return {
        "campus": directory.campus_of(user),
        "wave": user.get("wave_name") or None,
        "parallel": directory.parallel_kind(user.get("parallel")),
        "tribe": directory.tribes_of(request.app.state.db, [user]).get(user["_id"]),
    }


# Sandbox: synthetic data only

TEST_STUDENTS: tuple[dict[str, Any], ...] = tuple(
    {
        "nickname": nickname,
        "photo_url": None,
        "campus": "Sandbox Campus",
        "wave": "SANDBOX",
        "parallel": parallel,
        "tribe": "Sandbox Tribe",
    }
    for nickname, parallel in (
        ("testanna", "core"),
        ("testbek", "core"),
        ("testcora", "intensive"),
    )
)


def sandbox(scope=None):
    """The app behind a `21test_` token or a test client's access token."""

    def check(request: Request):
        state = request.app.state
        raw = bearer_token(request)
        holder = token_holder(state, raw)
        if not holder or not holder[2]:
            raise Problem(401, "invalid_token", "A sandbox token is required")
        app, claims, _ = holder
        if scope and (scope not in scopes_of(claims) or scope not in app["scopes"]):
            raise Problem(403, "insufficient_scope", f"Permission {scope} is required")
        return app

    return check


@router.get(
    "/sandbox/students",
    responses={**shape.ok(shape.SandboxStudents), **shape.errors(shape.SANDBOX)},
)
def sandbox_students(app: Annotated[dict, Depends(sandbox())]):
    return {"items": TEST_STUDENTS}


@router.get(
    "/sandbox/directory",
    responses={
        **shape.ok(shape.ApiStudentPage),
        **shape.errors(shape.SANDBOX_SCOPED),
        422: {"model": shape.DetailError, "description": "Invalid request"},
    },
)
def sandbox_directory(
    app: Annotated[dict, Depends(sandbox("directory:read"))], q: str = ""
):
    prefix = q.strip().lower()
    return {
        "items": [s for s in TEST_STUDENTS if s["nickname"].startswith(prefix)],
        "next": None,
    }


@router.get(
    "/sandbox/me/contacts",
    responses={**shape.ok(shape.ApiContacts), **shape.errors(shape.SANDBOX_SCOPED)},
)
def sandbox_contacts(app: Annotated[dict, Depends(sandbox("contacts:read"))]):
    return {
        "telegram": "test_student",
        "phone": "+12025550100",
        "other": [],
        "sharing": {"telegram": "students", "phone": "nobody", "other": "nobody"},
    }


@router.get(
    "/sandbox/me/communities",
    responses={**shape.ok(shape.Communities), **shape.errors(shape.SANDBOX_SCOPED)},
)
def sandbox_communities(app: Annotated[dict, Depends(sandbox("communities:read"))]):
    return {"items": [{"id": "sandbox", "title": "Sandbox community"}]}


@router.get(
    "/sandbox/me/card",
    responses={**shape.ok(shape.MyCard), **shape.errors(shape.SANDBOX_SCOPED)},
)
def sandbox_card(app: Annotated[dict, Depends(sandbox("card:read"))]):
    return {
        "card": {
            "student_id": "00 000 001",
            "document": "DTST 000001",
            "issued_at": "2026-01-01T00:00:00Z",
        }
    }


@router.get(
    "/sandbox/me/school",
    responses={**shape.ok(shape.SchoolData), **shape.errors(shape.SANDBOX_SCOPED)},
)
def sandbox_school(app: Annotated[dict, Depends(sandbox("school:read"))]):
    return {
        "campus": "Sandbox Campus",
        "wave": "SANDBOX",
        "parallel": "core",
        "tribe": "Sandbox Tribe",
    }


@router.post(
    "/sandbox/messages",
    status_code=202,
    responses={
        **shape.ok(shape.SandboxAccepted, 202),
        **shape.errors(
            shape.SANDBOX_SCOPED
            | {404: [("template_not_found", "Template not found")]},
            {422: ["Values must exactly match the template schema"]},
        ),
    },
)
def sandbox_message(
    payload: app_notifications.Send,
    request: Request,
    app: Annotated[dict, Depends(sandbox("messages:send"))],
):
    """Check a template and its values. Nothing is delivered or counted."""
    row = request.app.state.db.web_app_notice_templates.find_one(
        {
            "_id": str(payload.template_id),
            "app_id": app["_id"],
            "status": {"$in": ["pending", "approved"]},
        }
    )
    if not row:
        raise Problem(404, "template_not_found", "Template not found")
    text = app_notifications.render(
        app_notifications.TemplateCreate(text=row["text"], fields=row["fields"]),
        payload.values,
    )
    return {"id": str(payload.idempotency_key), "status": "accepted", "text": text}


# App management for the docs console and the CLI: the portal's own handlers.

ACTIVE = ("app_inactive", "This app is not active")
HOSTED = ("not_hosted", "Only hosted apps have custom domains")
NO_DOMAIN = ("domain_not_found", "Domain not found")
TEMPLATE_PLAIN = {404: ["Approved owned application not found"]}

for method, path, handler, status, responses in (
    (
        "GET",
        "",
        developers.list_apps,
        200,
        shape.ok_list(shape.App) | shape.errors(shape.CONSOLE),
    ),
    (
        "POST",
        "",
        mini_apps.create,
        201,
        shape.ok(shape.App, 201)
        | shape.console(
            {
                409: [("slug_taken", "This short name is taken")],
                422: [
                    ("app_address_required", "Enter the addresses of the app"),
                    ("slug_reserved", "This short name is reserved"),
                    ("missing_reason", "Explain why you need each permission"),
                ],
            },
            {422: ["Unknown permission"], 429: ["Too many pending requests"]},
            app=False,
        ),
    ),
    (
        "GET",
        "/{key}/mini",
        mini_apps.get_settings,
        200,
        shape.ok(shape.MiniSettings) | shape.console(),
    ),
    (
        "PUT",
        "/{key}/mini",
        mini_apps.save_settings,
        200,
        shape.ok(shape.MiniSettings)
        | shape.console(
            {
                409: [
                    ACTIVE,
                    ("slug_taken", "This short name is taken"),
                    ("slug_limit", "This app has used too many short names"),
                    ("revision_changed", "This changed. Reload and check."),
                ],
                422: [
                    ("missing_reason", "Explain why you need each permission"),
                    ("slug_reserved", "This short name is reserved"),
                ],
            }
        ),
    ),
    (
        "POST",
        "/{key}/mini/submit",
        mini_apps.submit,
        200,
        shape.ok(shape.MiniSettings)
        | shape.console(
            {409: [("nothing_to_submit", "There is nothing new to review")]}
        ),
    ),
    (
        "POST",
        "/{key}/icon",
        developers.icon,
        200,
        shape.NOTHING | shape.console(),
    ),
    (
        "GET",
        "/{key}/domains",
        mini_domains.list_domains,
        200,
        shape.ok(shape.Domains) | shape.console({409: [HOSTED]}),
    ),
    (
        "POST",
        "/{key}/domains",
        mini_domains.add,
        200,
        shape.ok(shape.DomainView)
        | shape.console(
            {
                409: [HOSTED, ("domain_limit", "Remove a domain first")],
                422: [("domain_not_allowed", "This domain cannot be connected")],
            }
        ),
    ),
    (
        "POST",
        "/{key}/domains/{domain}/verify",
        mini_domains.verify,
        200,
        shape.ok(shape.DomainView)
        | shape.console(
            {
                404: [NO_DOMAIN],
                409: [HOSTED, ("domain_taken", "Another app uses this domain")],
            },
            {429: ["Please wait before trying again."]},
        ),
    ),
    (
        "DELETE",
        "/{key}/domains/{domain}",
        mini_domains.remove,
        204,
        shape.console({404: [NO_DOMAIN]}),
    ),
    (
        "PUT",
        "/{key}",
        developers.edit,
        200,
        shape.NOTHING
        | shape.console(
            plain={
                409: ["Only pending requests can be edited"],
                422: ["Unknown permission"],
            }
        ),
    ),
    (
        "POST",
        "/{key}/secret",
        developers.rotate_secret,
        200,
        shape.ok(shape.ClientSecret)
        | shape.console(
            {
                409: [
                    ("public_client", "Public apps have no secret"),
                    ("client_unavailable", "This client is not active yet"),
                ],
                428: [shape.RECENT],
            }
        ),
    ),
    (
        "GET",
        "/{key}/consent-preview",
        developers.consent_preview,
        200,
        shape.ok(shape.ConsentPreview) | shape.console(),
    ),
    (
        "POST",
        "/{key}/testers",
        developers.invite,
        200,
        shape.NOTHING
        | shape.console(
            plain={
                404: [
                    shape.APP_NOT_FOUND,
                    "Choose a different registered student with Telegram",
                ],
                409: ["Testing is disabled", "Invitation already sent"],
                429: ["Please wait before trying again."],
            }
        ),
    ),
    (
        "POST",
        "/{key}/test-token",
        developers.token,
        200,
        shape.ok(shape.TestToken) | shape.console(plain={409: ["Testing is disabled"]}),
    ),
    (
        "GET",
        "/{key}/actions",
        app_actions.list_actions,
        200,
        shape.ok(shape.Actions) | shape.console(),
    ),
    (
        "POST",
        "/{key}/actions",
        app_actions.declare,
        201,
        shape.ok(shape.ActionView, 201)
        | shape.console(
            {
                409: [
                    ACTIVE,
                    ("slug_locked", "The app slug cannot change"),
                    ("slug_taken", "This slug is taken"),
                    ("action_exists", "This action already exists"),
                ],
                422: [("slug_required", "Choose an app slug")],
                429: [("too_many_actions", "Too many actions")],
            },
            {409: ["Application changed. Reload before editing."]},
        ),
    ),
    (
        "PATCH",
        "/{key}/actions/{scope}",
        app_actions.change,
        200,
        shape.ok(shape.ActionView)
        | shape.console(
            {
                404: [("action_not_found", "Action not found")],
                409: [
                    ACTIVE,
                    ("action_withdrawn", "Withdrawn. Declare a new name"),
                    ("action_approved", "Approved actions cannot change"),
                ],
            },
            {409: ["Action changed. Reload before editing."]},
        ),
    ),
    (
        "GET",
        "/{key}/keys",
        app_keys.list_keys,
        200,
        shape.ok(shape.Keys) | shape.console(),
    ),
    (
        "POST",
        "/{key}/keys",
        app_keys.create_key,
        201,
        shape.ok(shape.NewKeyView, 201)
        | shape.console(
            {
                409: [ACTIVE],
                428: [shape.RECENT],
                429: [("too_many_keys", "Revoke an old key first")],
            }
        ),
    ),
    (
        "DELETE",
        "/{key}/keys/{key_id}",
        app_keys.revoke_key,
        204,
        shape.console({404: [("key_not_found", "Key not found")], 428: [shape.RECENT]}),
    ),
    (
        "GET",
        "/{app_id}/notification-templates",
        app_notifications.list_templates,
        200,
        shape.ok_list(shape.NoticeTemplate)
        | shape.console(plain=TEMPLATE_PLAIN, app=False),
    ),
    (
        "POST",
        "/{app_id}/notification-templates",
        app_notifications.submit,
        200,
        shape.ok(shape.NoticeTemplate)
        | shape.console(
            {429: [("too_many_templates", "Wait for the review first")]},
            TEMPLATE_PLAIN,
            app=False,
        ),
    ),
    (
        "GET",
        "/{key}/message-limits",
        delegated_messages.limits,
        200,
        shape.ok(shape.MessageLimits) | shape.console(),
    ),
):
    router.add_api_route(
        "/apps" + path,
        handler,
        methods=[method],
        status_code=status,
        responses=responses,
        dependencies=[Depends(docs_client)],
        name="v1_" + handler.__name__,
    )


# CORS for the docs site only


async def cors(request: Request, call_next):
    """Let exactly the docs origin call the bearer API. No cookies are allowed."""
    path = request.url.path
    origin = request.headers.get("Origin")
    allowed = (
        origin
        and origin == request.app.state.settings.docs_origin
        and (path.startswith("/api/v1/") or path == "/api/openapi.json")
        # Introspection takes a server's API key; no browser may call it.
        and path != INTROSPECT_PATH
    )
    if not allowed:
        return await call_next(request)
    headers = {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}
    if request.method == "OPTIONS":
        return Response(
            status_code=204,
            headers={
                **headers,
                "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE",
                "Access-Control-Allow-Headers": "Authorization, Content-Type, "
                + compatibility.HEADER,
                "Access-Control-Max-Age": "600",
            },
        )
    response = await call_next(request)
    response.headers.update(headers)
    return response


# Operator command


def register_docs_client(hydra: httpx.Client, settings, redirect_uris):
    """Create or update the public PKCE client of the docs console."""
    client = {
        "client_id": settings.docs_client_id,
        "client_name": "21ID Docs",
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code"],
        "response_types": ["code"],
        "scope": "openid profile apps:manage",
        "redirect_uris": redirect_uris,
        "allowed_cors_origins": [settings.docs_origin],
        "metadata": {"tier": "first-party"},
    }
    response = hydra.post("/admin/clients", json=client)
    if response.status_code == 409:
        response = hydra.put(client_path(settings.docs_client_id), json=client)
    response.raise_for_status()


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    register = commands.add_parser("register-docs-client")
    register.add_argument("redirect_uris", nargs="+")
    args = parser.parse_args()
    settings = Settings()
    with httpx.Client(base_url=settings.hydra_admin, timeout=4) as hydra:
        register_docs_client(hydra, settings, args.redirect_uris)


if __name__ == "__main__":
    main()
