"""Server-only bridge to the authentication service."""

import secrets
from datetime import timedelta
from typing import Literal

import httpx
from bson import ObjectId
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field

from . import security_events
from .administration import Input
from .client_ip import client_ip
from .onboarding import digest, limited, limited_address
from .sessions import (
    active_member,
    attach,
    current,
    device_label,
    now,
    require_recent,
    session,
)

router = APIRouter(prefix="/api/hardware")
COOKIE = "__Host-21hardware"


ROUTES = {
    "passkey/list": "/auth/hardware/passkey/list",
    "passkey/revoke": "/auth/hardware/passkey/revoke",
    "passkey/register/options": "/auth/hardware/passkey/register/options",
    "passkey/login/options": "/auth/hardware/passkey/login/options",
    "passkey/register/verify": "/auth/hardware/passkey/register/verify",
    "passkey/login/verify": "/auth/hardware/passkey/login/verify",
    "card/options": "/auth/hardware/card/options",
    "card/poll": "/auth/hardware/card/poll",
    "card/cancel": "/auth/hardware/card/cancel",
    "card/issue": "/auth/hardware/card/issue",
    "proof/consume": "/auth/hardware/proof/consume",
    "qr/approve": "/auth/hardware/qr/approve",
    "factors/revoke": "/auth/hardware/factors/revoke",
    "methods": "/auth/hardware/methods",
}
METHODS_TTL = timedelta(minutes=5)


def call(state, path, origin: Request | None = None, actor=None, timeout=12, **payload):
    """`origin` and `actor` are who the auth service should audit instead of this server."""
    cfg = state.settings
    route = ROUTES.get(path)
    if route is None:
        raise HTTPException(404, "Unknown device authentication operation")
    token = getattr(cfg, "hardware_portal_token", "")
    if len(token) < 32:
        raise HTTPException(503, "Device authentication is not configured")
    headers = {"Authorization": "Bearer " + token}
    if origin is not None:
        headers["X-Client-IP"] = client_ip(origin)
        # Header values must be ASCII.
        agent = origin.headers.get("user-agent", "")[:512]
        headers["X-Client-User-Agent"] = agent.encode("ascii", "replace").decode()
    if actor is not None:
        headers["X-Actor-ID"] = str(actor)
    try:
        result = httpx.post(
            cfg.auth_internal + route,
            json=payload,
            headers=headers,
            timeout=timeout,
        )
        if result.status_code in (400, 403, 404, 409, 410, 422, 429):
            raise HTTPException(
                result.status_code, "Verification failed or expired. Try again."
            )
        result.raise_for_status()
        return result.json() if result.content else {}
    except httpx.HTTPError, ValueError:
        raise HTTPException(503, "The authentication service is unavailable") from None


def cards_available(state):
    """Whether a card reader is set up, so the sign-in page offers no dead button.

    auth-api knows; the answer is kept for five minutes. An auth-api that does not
    answer leaves the button as it was, and the page never waits long for it.
    """
    checked, available = getattr(state, "hardware_cards", (None, True))
    if checked is None or now() - checked > METHODS_TTL:
        try:
            available = bool(call(state, "methods", timeout=2)["id_card"])
        except HTTPException, KeyError, TypeError:
            pass
        state.hardware_cards = (now(), available)
    return available


class Ceremony(Input):
    ceremony: str = Field(min_length=10, max_length=512)


class Credential(Ceremony):
    credential: dict
    label: str = Field("My device", min_length=1, max_length=60)


class Device(Input):
    id: str = Field(min_length=1, max_length=2048)


def binding(request):
    secret = request.cookies.get(COOKIE)
    if not secret:
        raise HTTPException(410, "Start a new verification")
    return digest(secret)


@router.post("/devices")
def devices(request: Request):
    return call(
        request.app.state,
        "passkey/list",
        origin=request,
        subject=str(current(request)[2]["_id"]),
    )


@router.post("/revoke")
def revoke(request: Request, payload: Device):
    user = current(request)[2]
    call(
        request.app.state,
        "passkey/revoke",
        origin=request,
        subject=str(user["_id"]),
        id=payload.id,
    )
    member = "members." + str(user["_id"])
    request.app.state.db.web_devices.update_many(
        {member: "passkey:" + payload.id}, {"$unset": {member: ""}}
    )


@router.post("/{kind}/options")
def options(
    kind: Literal["register", "login", "card"], request: Request, response: Response
):
    return begin_ceremony(kind, request, response)


def begin_ceremony(kind, request, response):
    state = request.app.state
    secret = secrets.token_urlsafe(32)
    params = {"binding": digest(secret)}
    if kind == "register":
        # A new passkey outlives this session: like Telegram linking and Face ID,
        # it takes a fresh proof of who is asking.
        params["subject"] = str(require_recent(request)["_id"])
    limited_address(state, "hardware", client_ip(request), 2)
    result = call(
        state,
        "card/options" if kind == "card" else "passkey/" + kind + "/options",
        origin=request,
        **params,
    )
    response.set_cookie(
        COOKIE, secret, max_age=300, secure=True, httponly=True, samesite="strict"
    )
    return result


def proven(request, response, result):
    """Spend auth-api's proof once: the student and the factor it names."""
    state = request.app.state
    checked = call(
        state,
        "proof/consume",
        origin=request,
        binding=binding(request),
        proof=result["proof"],
    )
    user = state.db.user.find_one(
        {"_id": ObjectId(checked["subject"]), "is_verified": True}
    )
    if not user or checked["method"] not in ("id_card", "passkey"):
        raise HTTPException(403, "Student unavailable")
    response.delete_cookie(COOKIE, secure=True, httponly=True)
    return user, checked["method"] + ":" + checked["id"]


def complete(request, response, result):
    user, credential = proven(request, response, result)
    # A card is something held, not one of the proofs that earn trust.
    attach(
        request,
        response,
        user,
        credential,
        session(request),
        proof="trust" if credential.startswith("passkey:") else None,
    )
    return {"status": "approved"}


@router.post("/card/poll")
def poll(payload: Ceremony, request: Request, response: Response):
    result = call(
        request.app.state,
        "card/poll",
        origin=request,
        ceremony=payload.ceremony,
        binding=binding(request),
    )
    if result.get("status") == "approved":
        return complete(request, response, result)
    return {"status": result["status"]}


@router.post("/{kind}/verify")
def verify(
    kind: Literal["register", "login"],
    payload: Credential,
    request: Request,
    response: Response,
):
    params = payload.model_dump(exclude={"label"})
    if kind == "register":
        params.update(subject=str(current(request)[2]["_id"]), label=payload.label)
        passkeys = request.app.state.db.auth_passkeys
        owned = {"subject": params["subject"]}
        before = [row["_id"] for row in passkeys.find(owned, {"_id": 1})]
    try:
        result = call(
            request.app.state,
            "passkey/" + kind + "/verify",
            origin=request,
            binding=binding(request),
            **params,
        )
    except HTTPException:
        if kind == "login":
            security_events.write(
                request.app.state.db,
                action="auth.signin",
                outcome="failed",
                request=request,
                method="passkey",
            )
        raise
    if kind == "register":
        # "This was not me" from a stranger takes back only its own session's keys.
        passkeys.update_many(
            {**owned, "_id": {"$nin": before}},
            {"$set": {"portal_session": request.state.device_id}},
        )
        response.delete_cookie(COOKIE, secure=True, httponly=True)
        return {"status": "registered"}
    return complete(request, response, result)


@router.post("/card/cancel")
def cancel(payload: Ceremony, request: Request):
    return call(
        request.app.state,
        "card/cancel",
        origin=request,
        ceremony=payload.ceremony,
        binding=binding(request),
    )


class Scan(Input):
    scan: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class SignScan(Scan, Credential):
    pass


def scan_binding(request, scan, secret):
    uid = str(current(request)[2]["_id"])
    return {"subject": uid, "binding": digest(secret + ":" + uid + ":" + scan)}


@router.post("/approve-qr/begin")
def begin_qr(payload: Scan, request: Request, response: Response):
    state = request.app.state
    if not state.db.auth_qr.find_one(
        {"scan": digest(payload.scan), "state": "pending", "expires_at": {"$gt": now()}}
    ):
        raise HTTPException(410, "Sign-in code expired")
    secret = secrets.token_urlsafe(32)
    params = scan_binding(request, payload.scan, secret)
    limited(state, "hardware:qr:" + params["subject"], 2)
    result = call(state, "passkey/login/options", origin=request, **params)
    response.set_cookie(
        COOKIE, secret, max_age=120, secure=True, httponly=True, samesite="strict"
    )
    return result


@router.post("/approve-qr/finish")
def sign_qr(payload: SignScan, request: Request, response: Response):
    secret = request.cookies.get(COOKIE)
    if not secret:
        raise HTTPException(410, "Scan again")
    params = scan_binding(request, payload.scan, secret)
    result = call(
        request.app.state,
        "passkey/login/verify",
        origin=request,
        **params,
        ceremony=payload.ceremony,
        credential=payload.credential,
    )
    if result["subject"] != params["subject"]:
        raise HTTPException(403, "Choose the current account")
    call(
        request.app.state,
        "qr/approve",
        origin=request,
        scan=payload.scan,
        binding=params["binding"],
        proof=result["proof"],
    )
    response.delete_cookie(COOKIE, secure=True, httponly=True)
    return {"ok": True}


@router.post("/phone/start")
def phone_start(request: Request, response: Response):
    state = request.app.state
    limited_address(state, "hardware:phone", client_ip(request), 2)
    scan = secrets.token_urlsafe(32)
    poll = secrets.token_urlsafe(32)
    secret = secrets.token_urlsafe(32)
    state.db.auth_qr.insert_one(
        {
            "scan": digest(scan),
            "browser": digest(secret + poll),
            "purpose": "portal_passkey",
            "state": "pending",
            "expires_at": now() + timedelta(seconds=120),
            # Shown on the approving phone, to spot a code relayed from elsewhere.
            "device": device_label(request.headers.get("user-agent", "")),
            "ip": client_ip(request),
            "name": "21ID student portal",
            "domain": request.url.hostname or "",
            "scopes": [],
            "secure": True,
        }
    )
    response.set_cookie(
        COOKIE, secret, max_age=120, secure=True, httponly=True, samesite="strict"
    )
    return {"scan": scan, "poll": poll}


class PhonePoll(Input):
    poll: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


@router.post("/phone/poll")
def phone_poll(payload: PhonePoll, request: Request, response: Response):
    secret = request.cookies.get(COOKIE, "")
    query = {
        "browser": digest(secret + payload.poll),
        "purpose": "portal_passkey",
        "expires_at": {"$gt": now()},
    }
    db = request.app.state.db
    record = db.auth_qr.find_one_and_delete(
        {**query, "state": {"$in": ["approved", "denied"]}}
    )
    if not record:
        return {
            "status": "pending" if secret and db.auth_qr.find_one(query) else "expired"
        }
    if record["state"] == "denied":
        return {"status": "denied"}
    subject = record.get("subject", "")
    if not ObjectId.is_valid(subject):
        raise HTTPException(403, "Student unavailable")
    user = db.user.find_one({"_id": ObjectId(subject), "is_verified": True})
    credential = "passkey:" + record.get("credential_id", "")
    if (
        not user
        or record.get("method") != "passkey"
        or not active_member(db, user, credential)
    ):
        raise HTTPException(403, "Student unavailable")
    response.delete_cookie(COOKIE, secure=True, httponly=True)
    attach(request, response, user, credential, session(request), proof="trust")
    return {"status": "approved"}
