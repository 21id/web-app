"""Remembered sign-ins to apps: they must not outlive the portal session or credential.

auth-api keeps a student signed in to apps for 30 days, in Hydra. A browser that still has a
portal session gets a new app sign-in without asking the student, so ending one is cheap.
"""

import asyncio
import logging

import httpx
from bson import ObjectId
from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse

from . import sessions

# Set by auth-api, on this host: the login session apps are signed in from in this browser.
# The short name is used without TLS, in development.
COOKIES = ("__Host-21id_login", "21id_login")
NOT_ENDED = {
    "code": "sessions_not_ended",
    "message": "Could not end all sessions. Try again.",
}


def _end(state, **whose):
    """End the login sessions of a `subject` in every browser, or the one with this `sid`."""
    try:
        response = state.hydra.delete("/admin/oauth2/auth/sessions/login", params=whose)
        if not response.is_success and response.status_code != 404:
            response.raise_for_status()
    except httpx.HTTPError:
        logging.getLogger(__name__).warning("OAuth login sessions were not ended")
        raise HTTPException(502, NOT_ENDED) from None


def end_sessions(db, *user_ids):
    """Apps opened on their own page must sign in again. In the portal they renew by launch."""
    db.mini_sessions.delete_many({"user_id": {"$in": list(user_ids)}, "via": "oauth"})


def forget_everywhere(state, user):
    """After a device or a credential is removed: Hydra cannot tell which browser it was."""
    _end(state, subject=str(user["_id"]))
    end_sessions(state.db, user["_id"])
    # Nor may a face alone sign in anywhere until a strong sign-in there.
    sessions.forget_known(state.db, user["_id"])


def forget_here(request, response):
    """The active account changes or leaves: apps in this browser must not keep the old one."""
    for name in COOKIES:
        if sid := request.cookies.get(name):
            _end(request.app.state, sid=sid)
            response.delete_cookie(name, secure=True, httponly=True, samesite="lax")


def sign_out(request, response):
    """Sign this browser out of the portal and of apps."""
    # First: if it fails nothing is removed and the person can try again.
    forget_here(request, response)
    if device := sessions.session(request):
        end_sessions(
            request.app.state.db, *(ObjectId(key) for key in device["members"])
        )
    sessions.sign_out(request, response)


async def follow_sign_in(request: Request, call_next) -> Response:
    """Whoever signs in to the portal replaces the student apps were signed in as.

    Every way to sign in issues a new session cookie, so none can be missed. If the old
    sign-in cannot be ended, the new cookie is withheld.
    """
    response = await call_next(request)
    if any(name in request.cookies for name in COOKIES) and any(
        cookie.startswith(sessions.COOKIE + "=") and "max-age=0" not in cookie.lower()
        for cookie in response.headers.getlist("set-cookie")
    ):
        try:
            await asyncio.to_thread(forget_here, request, response)
        except HTTPException as failed:
            return JSONResponse(NOT_ENDED, status_code=failed.status_code)
    return response
