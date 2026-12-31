import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
from bson import ObjectId
from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from pymongo.errors import DuplicateKeyError

from . import security_events
from .apps import CONSENTS
from .mini_state import end_mini
from .security import Login, verify

COOKIE = "__Host-21id"
AGE = 30 * 86400
IDLE = timedelta(days=14)
# Remembers a browser so that only a new one is announced.
DEVICE_COOKIE = "__Host-21device"
DEVICE_AGE = 365 * 86400
# Set by auth-api, on this host: the login session apps are signed in from in this browser.
# The short name is used without TLS, in development.
LOGIN_COOKIES = ("__Host-21id_login", "21id_login")
# How fresh a sign-in must be for destructive actions.
RECENT = timedelta(minutes=5)


class MiniApp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    init_data: str = Field(min_length=1, max_length=16384)


def now():
    return datetime.now(UTC)


def live():
    """Mongo filter for device sessions that are neither expired nor idle."""
    stamp = now()
    return {"expires": {"$gt": stamp}, "last_seen": {"$gt": stamp - IDLE}}


def device_filter(user):
    """Mongo filter for every live device session of this account."""
    member = "members." + str(user["_id"])
    simple = ["email"]
    if user.get("telegram_id"):
        simple.append(user["telegram_id"])
    return {
        "$or": [
            {member: {"$in": simple}},
            {member: {"$regex": "^(face|passkey|id_card):"}},
        ],
        **live(),
    }


def session(request: Request):
    secret = request.cookies.get(COOKIE, "")
    return (
        request.app.state.db.web_devices.find_one(
            {
                "secret": hashlib.sha256(secret.encode()).hexdigest(),
                **live(),
            }
        )
        if secret
        else None
    )


def active_member(db, user, value):
    if value == "email":
        return True
    if isinstance(value, str) and value.startswith("face:"):
        return bool(
            db.web_profiles.find_one(
                {
                    "_id": user["_id"],
                    "face_generation": int(value[5:]),
                    "face_reference": {"$exists": True},
                }
            )
        )
    if not isinstance(value, str):
        return bool(user.get("telegram_id") and user["telegram_id"] == value)
    method, _, key = value.partition(":")
    if method == "passkey":
        return bool(
            db.auth_passkeys.find_one(
                {"_id": key, "subject": str(user["_id"]), "revoked_at": None},
                {"_id": 1},
            )
        )
    if method == "id_card" and ObjectId.is_valid(key):
        return bool(
            db.physical_cards.find_one(
                {
                    "_id": ObjectId(key),
                    "subject": user["_id"],
                    "status": "active",
                    "card_type": "21ID Original",
                    "technology": "MIFARE Ultralight C",
                    "key_ref": {"$type": "string", "$ne": ""},
                },
                {"_id": 1},
            )
        )
    return False


def current(request: Request):
    db = request.app.state.db
    device = session(request)
    launch = request.headers.get("X-21ID-Launch", "")
    if not device or (
        launch and device.get("launch") != hashlib.sha256(launch.encode()).hexdigest()
    ):
        raise HTTPException(401, "Sign in to continue")
    # The Face ID kill switch ends sessions that were opened with a face.
    if not getattr(request.app.state.settings, "face_enabled", False):
        faces = [k for k, v in device["members"].items() if _is_face(v)]
        if faces:
            db.web_devices.update_one(
                {"_id": device["_id"]},
                {"$unset": {"members." + k: "" for k in faces}},
            )
            db.web_devices.delete_one({"_id": device["_id"], "members": {}})
            for key in faces:
                del device["members"][key]
    users = {
        str(u["_id"]): u
        for u in db.user.find(
            {
                "_id": {"$in": [ObjectId(k) for k in device["members"]]},
                "is_verified": True,
            }
        )
        if active_member(db, u, device["members"][str(u["_id"])])
    }
    if not users:
        raise HTTPException(401, "Sign in again")
    main = device["main"] if device["main"] in users else next(iter(users))
    expected = request.headers.get("X-21ID-Account")
    if expected and expected != main:
        raise HTTPException(409, "Active account changed. Reload before editing.")
    db.web_devices.update_one({"_id": device["_id"]}, {"$set": {"last_seen": now()}})
    request.state.device_id = device["_id"]
    return device, users, users[main]


def _is_face(value):
    return isinstance(value, str) and value.startswith("face:")


def end_face_sessions(db):
    """Remove every face membership. Run when Face ID is switched off."""
    for device in db.web_devices.find({}, {"members": 1}):
        faces = [k for k, v in device["members"].items() if _is_face(v)]
        if faces:
            db.web_devices.update_one(
                {"_id": device["_id"]},
                {"$unset": {"members." + k: "" for k in faces}},
            )
    db.web_devices.delete_many({"members": {}})
    db.web_handoffs.delete_many({"method": "face"})


def require_recent(request: Request):
    """The current account, only if it signed in within the last five minutes."""
    device, _, user = current(request)
    proof = device.get("face_reauth") or {}
    if proof.get("subject") != user["_id"] or not (
        now() - RECENT < proof.get("at", datetime.min.replace(tzinfo=UTC)) <= now()
    ):
        raise HTTPException(
            428,
            {
                "code": "recent_sign_in_required",
                "message": "Sign in again to continue.",
            },
        )
    return user


def end_logins(state, **whose):
    """End remembered app sign-ins of a `subject` everywhere, or the one with this `sid`."""
    response = state.hydra.delete("/admin/oauth2/auth/sessions/login", params=whose)
    if not response.is_success and response.status_code != 404:
        response.raise_for_status()


def not_ended():
    logging.getLogger(__name__).warning("OAuth login sessions were not ended")
    return HTTPException(
        502,
        {
            "code": "sessions_not_ended",
            "message": "Could not end all sessions. Try again.",
        },
    )


def end_app_sessions(db, *user_ids):
    """Apps opened on their own page must sign in again. In the portal they renew by launch."""
    db.mini_sessions.delete_many({"user_id": {"$in": list(user_ids)}, "via": "oauth"})


def forget_logins(state, user):
    """After a device or a credential is removed: apps must not outlive it.

    Hydra cannot tell which browser it was, so every browser's app sign-in ends. One with a
    portal session gets a new one without asking the student.
    """
    try:
        end_logins(state, subject=str(user["_id"]))
    except httpx.HTTPError:
        raise not_ended() from None
    end_app_sessions(state.db, user["_id"])


def forget_browser_login(request, response):
    """The active account changes or leaves: apps in this browser must not keep the old one."""
    for name in LOGIN_COOKIES:
        if not (sid := request.cookies.get(name)):
            continue
        try:
            end_logins(request.app.state, sid=sid)
        except httpx.HTTPError:
            raise not_ended() from None
        response.delete_cookie(name, secure=True, httponly=True, samesite="lax")


def revoke_consents(state, user_id, client=None):
    """Revoke one client's consent, or every one, and with it its tokens."""
    scope = {"client": client} if client else {"all": "true"}
    response = state.hydra.delete(CONSENTS, params={"subject": str(user_id), **scope})
    if not response.is_success and response.status_code != 404:
        response.raise_for_status()


def revoke_cli(state, user_id):
    """The CLI's tokens can deploy code, so they end with the sessions."""
    client = getattr(state.settings, "cli_client_id", "21id-cli")
    revoke_consents(state, user_id, client)


def end_all(state, user, *, apps=False):
    """Remove the account from every device, pending sign-in and OAuth login session.

    `apps` also disconnects every app: for an account that is no longer verified or
    changes hands. Hydra renews tokens without asking who the student is now.
    """
    db = state.db
    uid = user["_id"]
    # OAuth first: if it fails nothing is removed and the person can try again.
    try:
        end_logins(state, subject=str(uid))
        if apps:
            revoke_consents(state, uid)
        else:
            revoke_cli(state, uid)
    except httpx.HTTPError:
        raise not_ended() from None
    member = "members." + str(uid)
    db.web_devices.update_many({member: {"$exists": True}}, {"$unset": {member: ""}})
    db.web_devices.delete_many({"members": {}})
    db.web_handoffs.delete_many({"subject": uid})
    db.web_links.delete_many({"subject": uid})
    end_mini(db, user_id=uid)
    if user.get("nickname"):
        db.web_logins.delete_many({"nickname": user["nickname"]})
        db.web_telegram_signins.delete_many({"nickname": user["nickname"]})
    db.auth_qr.update_many(
        {"subject": str(uid), "state": "approved"}, {"$set": {"state": "denied"}}
    )


def device_label(user_agent: str):
    """A short "Browser on System" name; never the raw header."""
    browser = next(
        (
            name
            for mark, name in (
                ("Telegram", "Telegram"),
                ("Edg", "Edge"),
                ("OPR", "Opera"),
                ("Firefox", "Firefox"),
                ("CriOS", "Chrome"),
                ("Chrome", "Chrome"),
                ("Safari", "Safari"),
            )
            if mark in user_agent
        ),
        "Browser",
    )
    system = next(
        (
            name
            for mark, name in (
                ("Android", "Android"),
                ("iPhone", "iPhone"),
                ("iPad", "iPad"),
                ("Windows", "Windows"),
                ("Mac OS", "macOS"),
                ("Linux", "Linux"),
            )
            if mark in user_agent
        ),
        "",
    )
    return f"{browser} on {system}" if system else browser


def renew(request, response, user, method):
    """Record a new proof of the active account; every account stays as it was."""
    db = request.app.state.db
    device = session(request)
    secret = secrets.token_urlsafe(32)
    stamp = now()
    if (
        not device
        or not db.web_devices.update_one(
            {
                "_id": device["_id"],
                "secret": device["secret"],
                "members." + str(user["_id"]): {"$exists": True},
            },
            {
                "$set": {
                    "secret": hashlib.sha256(secret.encode()).hexdigest(),
                    "last_seen": stamp,
                    "face_reauth": {"subject": user["_id"], "at": stamp},
                }
            },
        ).matched_count
    ):
        raise HTTPException(409, "Device changed")
    response.set_cookie(
        COOKIE,
        secret,
        max_age=int((device["expires"] - stamp).total_seconds()),
        secure=True,
        httponly=True,
        samesite="lax",
    )
    security_events.write(
        db,
        action="auth.reauth",
        actor_id=user["_id"],
        subject_id=user["_id"],
        request=request,
        method=method,
    )
    return {"valid_until": stamp + RECENT}


def sign_out(request, response):
    """Forget this browser, with every account linked in it."""
    # First: if it fails nothing is removed and the person can try again.
    forget_browser_login(request, response)
    db = request.app.state.db
    device = session(request)
    if device:
        db.web_devices.delete_one({"_id": device["_id"]})
        end_app_sessions(db, *(ObjectId(key) for key in device["members"]))
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="lax")


def _method(credential):
    return "telegram" if isinstance(credential, int) else credential.partition(":")[0]


def _new_device(db, request, response, user):
    """Remember this browser; true the first time it signs in to the account."""
    token = request.cookies.get(DEVICE_COOKIE, "")
    if len(token) != 43:
        token = secrets.token_urlsafe(32)
        response.set_cookie(
            DEVICE_COOKIE,
            token,
            max_age=DEVICE_AGE,
            secure=True,
            httponly=True,
            samesite="lax",
        )
    known = db.web_known_browsers.update_one(
        {"_id": hashlib.sha256(f"{token}:{user['_id']}".encode()).hexdigest()},
        {"$set": {"expires_at": now() + timedelta(seconds=DEVICE_AGE)}},
        upsert=True,
    )
    return known.upserted_id is not None


def login(payload: MiniApp, request: Request, response: Response):
    """Sign in from inside the Telegram Mini App; a browser uses `telegram_signin`."""
    db = request.app.state.db
    settings = request.app.state.settings
    try:
        telegram, proof = verify(
            Login(init_data=payload.init_data),
            bytes.fromhex(settings.mini_key),
            bytes.fromhex(settings.widget_key),
        )
    except HTTPException:
        # The claimed account is unproven, so no student is named.
        security_events.write(
            db,
            action="auth.signin",
            outcome="failed",
            request=request,
            method="telegram",
            meta={"reason_code": "invalid_telegram_login"},
        )
        raise
    user = db.user.find_one({"telegram_id": telegram, "is_verified": True})
    if not user:
        security_events.write(
            db,
            action="auth.signin",
            outcome="denied",
            request=request,
            method="telegram",
        )
        raise HTTPException(403, "Register with the 21ID bot first")
    old = session(request)
    key = str(user["_id"])
    # A new Mini App launch is not permission to link an unrelated account.
    if old and old["members"].get(key) != telegram:
        old = None
    if full(old, user):
        raise HTTPException(409, "Remove an account first")
    try:
        db.web_proofs.insert_one(
            {"_id": proof, "expires": now() + timedelta(minutes=6)}
        )
    except DuplicateKeyError:
        security_events.write(
            db,
            action="auth.signin",
            outcome="denied",
            subject_id=user["_id"],
            request=request,
            method="telegram",
        )
        raise HTTPException(401, "Telegram login already used") from None
    return attach(request, response, user, telegram, old, proof)


def full(old, user):
    """Whether this browser has no room for one more account."""
    return bool(
        old and len(old["members"]) >= 8 and str(user["_id"]) not in old["members"]
    )


def welcome(db, user):
    """Open the first-run window for a student the portal has never seen.

    Called before the session is stored: afterwards everybody has a device. A row of its
    own, so that a student without a profile still has none.
    """
    uid = user["_id"]
    used = (
        db.web_cards.find_one({"_id": uid}, {"_id": 1})
        or db.web_devices.find_one({f"members.{uid}": {"$exists": True}}, {"_id": 1})
        or db.security_events.find_one(
            {
                "subject_id": uid,
                "action": "auth.signin",
                "outcome": "ok",
                "service": "web",
            },
            {"_id": 1},
        )
    )
    if not used:
        db.web_welcomes.update_one(
            {"_id": uid}, {"$setOnInsert": {"open": True}}, upsert=True
        )


def attach(request, response, user, credential, old, launch=None):
    db = request.app.state.db
    key = str(user["_id"])
    if full(old, user):
        raise HTTPException(409, "Remove an account first")
    main = old["main"] if old and launch else key
    if not old or old["main"] != main:
        forget_browser_login(request, response)
    welcome(db, user)
    secret = secrets.token_urlsafe(32)
    values = {
        "secret": hashlib.sha256(secret.encode()).hexdigest(),
        "last_seen": now(),
        "main": main,
        # Proof of a fresh sign-in; every sign-in method counts.
        "face_reauth": {"subject": user["_id"], "at": now()},
    }
    if launch:
        values["launch"] = launch
    if old:
        values["members." + key] = credential
        if not db.web_devices.update_one(
            {"_id": old["_id"], "secret": old["secret"]}, {"$set": values}
        ).matched_count:
            raise HTTPException(409, "Device changed")
        age = int((old["expires"] - now()).total_seconds())
        device_id = old["_id"]
    else:
        age = AGE
        device_id = str(uuid4())
        db.web_devices.insert_one(
            {
                "_id": device_id,
                **values,
                "members": {key: credential},
                "expires": now() + timedelta(seconds=age),
                "label": request.headers.get("User-Agent", "Browser")[:140],
            }
        )
    response.set_cookie(
        COOKIE, secret, max_age=age, secure=True, httponly=True, samesite="lax"
    )
    method = _method(credential)
    new_device = request.state.new_device = _new_device(db, request, response, user)
    request.state.device_id = device_id
    security_events.write(
        db,
        action="auth.signin",
        actor_id=user["_id"],
        subject_id=user["_id"],
        request=request,
        method=method,
        meta={"new_device": new_device},
    )
    return {"id": key}
