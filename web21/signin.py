"""Portal sign-in: the portal is a first-party client of the hosted 21ID sign-in.

Students sign in on the same pages as for any app. Methods that run on the portal (e-mail,
Face ID, passkey, card, Telegram widget) open the session themselves; the ones that run in
auth-api (Telegram confirmation or code, QR) come back here through OAuth with PKCE.
"""

import base64
import hashlib
import json
import logging
import re
import secrets
import time
from urllib.parse import urlencode

import httpx
from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from . import face_engine, security_events
from .sessions import active_member, attach, full, session

router = APIRouter(prefix="/api/signin")
# state.verifier.nonce, so nothing is stored for anonymous visitors.
COOKIE = "__Host-21oauth"
AGE = 900
VALUES = re.compile(r"([\w-]{43})\.([\w-]{43})\.([\w-]{43})")
CALLBACK = "/api/signin/callback"
FAILED = "/?signin=failed"
ACCOUNTS = "/settings/accounts"


def redirect_uri(settings):
    return settings.portal_origin + CALLBACK


@router.get("/start")
def start(request: Request):
    settings = request.app.state.settings
    # Reused while it lasts, so a second tab does not break the first one.
    found = VALUES.fullmatch(request.cookies.get(COOKIE, ""))
    state, verifier, nonce = (
        found.groups() if found else (secrets.token_urlsafe(32) for _ in range(3))
    )
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    query = {
        "client_id": settings.portal_client_id,
        "response_type": "code",
        "scope": "openid",
        "redirect_uri": redirect_uri(settings),
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge.rstrip(b"=").decode(),
        "code_challenge_method": "S256",
        # A remembered Hydra session must never sign anyone in to the portal.
        "prompt": "login",
    }
    response = RedirectResponse(
        f"{settings.hydra_public}/oauth2/auth?{urlencode(query)}", status_code=302
    )
    response.set_cookie(
        COOKIE,
        f"{state}.{verifier}.{nonce}",
        max_age=AGE,
        secure=True,
        httponly=True,
        samesite="lax",
    )
    return response


def claims_of(settings, code, verifier):
    """ID token claims. It comes straight from Hydra's token endpoint, never the browser."""
    response = httpx.post(
        f"{settings.hydra_internal}/oauth2/token",
        data={
            "grant_type": "authorization_code",
            "client_id": settings.portal_client_id,
            "code": code,
            "redirect_uri": redirect_uri(settings),
            "code_verifier": verifier,
        },
        timeout=10,
    )
    response.raise_for_status()
    body = response.json()["id_token"].split(".")[1]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def checked(settings, claims, nonce):
    audience = claims["aud"]
    if (
        claims["iss"].rstrip("/") != settings.hydra_public.rstrip("/")
        or settings.portal_client_id
        not in ([audience] if isinstance(audience, str) else audience)
        or claims["nonce"] != nonce
        or claims["exp"] <= time.time()
    ):
        raise ValueError("unexpected ID token")
    return claims


def credential_of(settings, claims, user):
    """The same session member a portal sign-in with this method would have recorded."""
    amr = claims.get("amr") or []
    telegram = user.get("telegram_id")
    match amr:
        case ["tg_push" | "otp_tg"]:
            return telegram
        case ["otp_email"]:
            return "email"
        # Approved by a phone signed in with Telegram or e-mail.
        case ["qr"]:
            return telegram or "email"
        case ["qr", "face" | "passkey" | "id_card" as factor]:
            credential = str(claims.get("credential", ""))
            if not credential.startswith(factor + ":") or (
                factor == "face" and not face_engine.available(settings)
            ):
                return None
            return credential
    return None


def failed(request, code):
    """Back to a page, never a raw error. Somebody already signed in was adding an account."""
    path = f"{ACCOUNTS}?signin={code}" if session(request) else FAILED
    return RedirectResponse(path, status_code=302)


@router.get("/callback")
def callback(request: Request, code: str = "", state: str = "", error: str = ""):
    app = request.app.state
    settings, db = app.settings, app.db
    if error == "access_denied":
        if session(request):
            return failed(request, "cancelled")
        # "Cancel" on a hosted page: there is no app to go back to, so start over.
        return RedirectResponse(router.prefix + "/start", status_code=302)
    if error:
        return failed(request, "failed")
    found = VALUES.fullmatch(request.cookies.get(COOKIE, ""))
    if (
        not found
        or not code
        or not secrets.compare_digest(state.encode(), found[1].encode())
    ):
        return failed(request, "expired")
    try:
        claims = checked(settings, claims_of(settings, code, found[2]), found[3])
        user = db.user.find_one({"_id": ObjectId(claims["sub"]), "is_verified": True})
    except (
        httpx.HTTPError,
        LookupError,
        ValueError,
        TypeError,
        AttributeError,
        InvalidId,
    ) as problem:
        logging.getLogger(__name__).warning("portal sign-in was not completed")
        reason = "failed"
        if isinstance(problem, httpx.HTTPStatusError):
            # Hydra refuses a code that was used or is too old.
            used = problem.response.status_code == 400
            reason = "expired" if used else "unavailable"
        elif isinstance(problem, httpx.HTTPError):
            reason = "unavailable"
        return failed(request, reason)
    credential = user and credential_of(settings, claims, user)
    if not credential or not active_member(db, user, credential):
        security_events.write(
            db,
            action="auth.signin",
            outcome="denied",
            subject_id=user["_id"] if user else None,
            request=request,
        )
        return failed(request, "failed")
    old = session(request)
    if full(old, user):
        return failed(request, "account_limit")
    response = RedirectResponse("/", status_code=302)
    # Only what the student approved in Telegram or typed from a code; never a terminal QR.
    proved = (claims.get("amr") or []) in (["tg_push"], ["otp_tg"], ["otp_email"])
    try:
        attach(
            request,
            response,
            user,
            credential,
            old,
            proof="trust" if proved else None,
        )
    except HTTPException:
        # The session changed in another tab at this moment.
        return failed(request, "failed")
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="lax")
    return response
