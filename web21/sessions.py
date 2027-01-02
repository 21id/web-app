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
from .client_ip import client_ip
from .geoip import place_of
from .mini_state import end_mini
from .security import Login, verify

COOKIE = "__Host-21id"
AGE = 30 * 86400
IDLE = timedelta(days=14)
# Remembers a browser so that only a new one is announced.
DEVICE_COOKIE = "__Host-21device"
DEVICE_AGE = 365 * 86400
# How fresh a proof must be: critical actions always, every action on an untrusted browser.
RECENT = timedelta(minutes=5)
# On a trusted browser a proof lasts a day for ordinary actions.
TRUSTED_RECENT = timedelta(hours=24)
TRUST = timedelta(days=30)
# A browser the student signed in on stays known for a face sign-in until unused this long.
KNOWN = timedelta(days=90)
# What a panel session lasts: idle, and in all.
TERMINAL_IDLE = timedelta(seconds=60)
TERMINAL_AGE = timedelta(minutes=15)
# Every action that always needs a proof of the last five minutes, by (method, route).
# The name is shown in Telegram, and an approval covers only that name.
CRITICAL = {
    ("POST", "/api/me/deletion/code"): "account_deletion",
    ("POST", "/api/me/deletion"): "account_deletion",
    ("POST", "/api/me/deletion/apps/{key}/withdraw"): "account_deletion",
    ("POST", "/api/me/deletion/apps/{key}/handover"): "account_deletion",
    ("POST", "/api/me/deletion/communities/{key}/release"): "account_deletion",
    ("POST", "/api/admin/students/{key}/deletion"): "account_deletion",
    ("DELETE", "/api/admin/students/{key}/deletion"): "account_deletion",
    ("POST", "/api/admin/deletions/{key}/retry"): "account_deletion",
    ("POST", "/api/admin/broadcasts/{key}/send"): "broadcast",
    ("PATCH", "/api/admin/broadcasts/{key}/default"): "broadcast",
    ("PATCH", "/api/admin/broadcasts/{key}"): "broadcast",
    ("PUT", "/api/admin/broadcasts/{key}/image"): "broadcast",
    ("DELETE", "/api/admin/broadcasts/{key}/image"): "broadcast",
    ("POST", "/api/admin/issuance/series/{key}/print-export"): "card_export",
    ("POST", "/api/me/export"): "data_export",
    ("POST", "/api/admin/issuance/keys/{card_id}/reveal"): "card_keys",
    ("POST", "/api/admin/issuance/keys/backup"): "card_keys",
    ("POST", "/api/apps/{key}/secret"): "keys",
    ("POST", "/api/apps/{key}/keys"): "keys",
    ("POST", "/api/hardware/{kind}/options"): "security_key",
    ("PUT", "/api/admin/mini-apps/{key}/special-scopes"): "special_access",
    ("PUT", "/api/admin/security"): "special_access",
    # The invitation link will stand for the emailed code.
    ("POST", "/api/admin/roster/import-no-code"): "special_access",
    ("POST", "/api/admin/invitations"): "broadcast",
    ("POST", "/api/admin/staff"): "special_access",
    ("PATCH", "/api/admin/staff/{key}"): "special_access",
    ("POST", "/api/admin/staff/{key}/invite"): "special_access",
    ("DELETE", "/api/devices/{key}"): "end_sessions",
    ("DELETE", "/api/me/reauth/cli/{key}"): "end_sessions",
    ("DELETE", "/api/admin/students/{key}/sessions/{session_id}"): "end_sessions",
    ("POST", "/api/admin/students/{key}/sessions/end-all"): "end_sessions",
}
# Everything else that asks for a proof.
ORDINARY = "account"
# Confirmed by a tap, never by a route: secrets from the CLI, Face ID setup.
ACTIONS = frozenset(CRITICAL.values()) | {ORDINARY, "secrets", "face_setup"}
# Asked by Face ID itself on a browser it does not know; never confirms anything else.
FACE_SIGNIN = "face_signin"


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
    seen = {"last_seen": now()}
    if seen["last_seen"] - device["last_seen"] > timedelta(hours=1):
        _used(db, request, users[main]["_id"])
    if trusted(device, main):
        seen[f"trusted_until.{main}"] = seen["last_seen"] + TRUST
    db.web_devices.update_one({"_id": device["_id"]}, {"$set": seen})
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


def _within(device, field, uid, window):
    at = (device.get(field) or {}).get(str(uid))
    return bool(at) and now() - window < at <= now()


def trusted(device, uid):
    until = (device.get("trusted_until") or {}).get(str(uid))
    return bool(until) and until > now()


def _confirmation(holder, uid, action):
    return hashlib.sha256(f"{holder}|{uid}|{action}".encode()).hexdigest()


def record_confirmation(db, holder, uid, action):
    """An approval for one action, by one browser or one CLI login."""
    db.web_confirmed.update_one(
        {"_id": _confirmation(holder, uid, action)},
        {"$set": {"subject": uid, "at": now(), "expires_at": now() + RECENT}},
        upsert=True,
    )


def confirmed(db, holder, uid, action):
    return bool(
        db.web_confirmed.find_one(
            {"_id": _confirmation(holder, uid, action), "at": {"$gt": now() - RECENT}}
        )
    )


def fresh(db, device, uid, action):
    """Whether this browser has proved enough, recently enough, for ``action``."""
    if _within(device, "confirmed_at", uid, RECENT) or confirmed(
        db, device["_id"], uid, action
    ):
        return True
    if action in CRITICAL.values() or action in ("secrets", "face_setup"):
        return False
    window = TRUSTED_RECENT if trusted(device, uid) else RECENT
    return _within(device, "confirmed_at", uid, window) or _within(
        device, "approved_at", uid, window
    )


def recent_required(action):
    return HTTPException(
        428,
        {
            "code": "recent_sign_in_required",
            "message": "Sign in again to continue.",
            "action": action,
        },
    )


def require_recent(request: Request, level="normal"):
    """The current account, only if it proved itself recently enough.

    ``critical``, or any route in ``CRITICAL``: within five minutes. ``normal``: within
    a day on a trusted browser, five minutes elsewhere.
    """
    device, _, user = current(request)
    route = request.scope.get("route")
    action = CRITICAL.get((request.method, getattr(route, "path", "")))
    if not action:
        action = ORDINARY
        if level == "critical":
            if not _within(device, "confirmed_at", user["_id"], RECENT):
                raise recent_required(action)
            return user
    if not fresh(request.app.state.db, device, user["_id"], action):
        raise recent_required(action)
    return user


def consume_grant(db, device, uid, action):
    """Use up one recent proof, so that it cannot be used a second time."""
    taken = db.web_devices.update_one(
        {"_id": device["_id"], f"confirmed_at.{uid}": {"$gt": now() - RECENT}},
        {"$unset": {f"confirmed_at.{uid}": ""}},
    ).modified_count
    return bool(
        taken
        or db.web_confirmed.delete_one(
            {
                "_id": _confirmation(device["_id"], uid, action),
                "at": {"$gt": now() - RECENT},
            }
        ).deleted_count
    )


def end_trust(db, uid, keep=None):
    """Forget that any browser is trusted for this account, as after a factor change."""
    query = {f"members.{uid}": {"$exists": True}}
    if keep:
        query["_id"] = {"$ne": keep}
    db.web_devices.update_many(
        query,
        {
            "$unset": {
                f"trusted_until.{uid}": "",
                f"confirmed_at.{uid}": "",
                f"approved_at.{uid}": "",
            }
        },
    )
    db.web_confirmed.delete_many({"subject": uid})
    forget_known(db, uid, keep=keep)


def _known_id(request, uid):
    token = request.cookies.get(DEVICE_COOKIE, "")
    return token and hashlib.sha256(f"{token}:{uid}".encode()).hexdigest()


def known_device(request: Request, uid):
    """Whether a face alone may sign this account in here.

    It gives no session and confirms nothing, and outlives an ordinary sign-out.
    """
    key = _known_id(request, uid)
    return bool(key) and bool(
        request.app.state.db.web_known_browsers.find_one(
            {"_id": key, "known_until": {"$gt": now()}}
        )
    )


def forget_known(db, uid, session=None, keep=None):
    """No face alone on one browser (by its session), or on any but ``keep``."""
    query = {"subject": uid}
    if session:
        query["session"] = session
    elif keep:
        query["session"] = {"$ne": keep}
    db.web_known_browsers.update_many(query, {"$unset": {"known_until": ""}})


def _used(db, request, uid):
    """Push the end of a known browser further; one that has ended stays ended."""
    if key := _known_id(request, uid):
        db.web_known_browsers.update_one(
            {"_id": key, "known_until": {"$gt": now()}},
            {"$set": {"known_until": now() + KNOWN, "used_at": now()}},
        )


def _hashed(token):
    return hashlib.sha256(token.encode()).hexdigest()


def start_terminal_session(state, user, terminal):
    """A short session at one terminal. It is no portal session and proves nothing later."""
    token = secrets.token_urlsafe(32)
    stamp = now()
    expires = stamp + TERMINAL_AGE
    state.db.terminal_sessions.insert_one(
        {
            "_id": _hashed(token),
            "subject": user["_id"],
            "terminal": terminal["_id"],
            "created_at": stamp,
            "last_seen": stamp,
            "expires": expires,
        }
    )
    return {
        "token": token,
        "expires_at": expires,
        "idle_seconds": int(TERMINAL_IDLE.total_seconds()),
    }


def terminal_session(db, token, terminal_id, touch=True):
    """The student of a live session at this terminal, or None."""
    query = {
        "_id": _hashed(token),
        "terminal": terminal_id,
        "expires": {"$gt": now()},
        "last_seen": {"$gt": now() - TERMINAL_IDLE},
    }
    if touch:
        row = db.terminal_sessions.find_one_and_update(
            query, {"$set": {"last_seen": now()}}
        )
    else:
        row = db.terminal_sessions.find_one(query)
    return row and db.user.find_one(
        {"_id": row["subject"], "is_verified": True, "deletion_locked_at": None}
    )


def end_terminal_session(db, token):
    db.terminal_sessions.delete_one({"_id": _hashed(token)})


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
        response = state.hydra.delete(
            "/admin/oauth2/auth/sessions/login", params={"subject": str(uid)}
        )
        if not response.is_success and response.status_code != 404:
            response.raise_for_status()
        if apps:
            revoke_consents(state, uid)
        else:
            revoke_cli(state, uid)
    except httpx.HTTPError:
        logging.getLogger(__name__).warning("OAuth login sessions were not ended")
        raise HTTPException(
            502,
            {
                "code": "sessions_not_ended",
                "message": "Could not end all sessions. Try again.",
            },
        ) from None
    member = "members." + str(uid)
    db.web_devices.update_many({member: {"$exists": True}}, {"$unset": {member: ""}})
    db.web_devices.delete_many({"members": {}})
    db.web_handoffs.delete_many({"subject": uid})
    db.web_links.delete_many({"subject": uid})
    forget_known(db, uid)
    db.web_confirmed.delete_many({"subject": uid})
    db.web_confirmations.delete_many({"subject": uid})
    db.web_cli_logins.delete_many({"subject": uid})
    db.terminal_sessions.delete_many({"subject": uid})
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


def renew(request, response, user, method, action=None):
    """Record a new proof of the active account and rotate the session id.

    With ``action`` the proof was an approval in Telegram and covers only that.
    """
    db = request.app.state.db
    device = session(request)
    secret = secrets.token_urlsafe(32)
    stamp = now()
    uid = user["_id"]
    proof = {f"confirmed_at.{uid}": stamp} if action is None else {}
    if action == ORDINARY:
        proof = {f"approved_at.{uid}": stamp}
    # As strong as the same proof at sign-in, so it earns the same day without questions:
    # also for browsers signed in by face, by QR or before trust existed.
    if action in (None, ORDINARY):
        proof[f"trusted_until.{uid}"] = stamp + TRUST
    if (
        not device
        or not db.web_devices.update_one(
            {
                "_id": device["_id"],
                "secret": device["secret"],
                f"members.{uid}": {"$exists": True},
            },
            {
                "$set": {
                    "secret": _hashed(secret),
                    f"signed_at.{uid}": stamp,
                    "last_seen": stamp,
                    "place": _place(request),
                    **proof,
                }
            },
        ).matched_count
    ):
        raise HTTPException(409, "Device changed")
    if action and action != ORDINARY:
        record_confirmation(db, device["_id"], uid, action)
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
        actor_id=uid,
        subject_id=uid,
        request=request,
        method=method,
    )
    return {"valid_until": stamp + RECENT}


def _place(request):
    return place_of(request.app.state.settings, client_ip(request))


def sign_out(request, response):
    """Forget this browser, with every account linked in it."""
    device = session(request)
    if device:
        request.app.state.db.web_devices.delete_one({"_id": device["_id"]})
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="lax")


def _method(credential):
    return "telegram" if isinstance(credential, int) else credential.partition(":")[0]


def _new_device(db, request, response, user, session_id, strong):
    """Remember this browser; true the first time it signs in to the account.

    After a ``strong`` sign-in it is also known for a face sign-in.
    """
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
    key = hashlib.sha256(f"{token}:{user['_id']}".encode()).hexdigest()
    stamp = now()
    values = {
        "expires_at": stamp + timedelta(seconds=DEVICE_AGE),
        "subject": user["_id"],
        "session": session_id,
        "label": device_label(request.headers.get("User-Agent", "")),
        "place": _place(request),
        "used_at": stamp,
    }
    if strong:
        values["known_until"] = stamp + KNOWN
    known = db.web_known_browsers.update_one(
        {"_id": key}, {"$set": values}, upsert=True
    )
    if not strong:
        db.web_known_browsers.update_one(
            {"_id": key, "known_until": {"$gt": stamp}},
            {"$set": {"known_until": stamp + KNOWN}},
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
    return attach(request, response, user, telegram, old, proof, proof="confirm")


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


def attach(request, response, user, credential, old, launch=None, *, proof=None):
    """Sign an account in on this browser.

    ``proof``: ``trust`` for bot approval, bot code, passkey or e-mail code (confirms
    and trusts the browser), ``confirm`` confirms only, None (face, QR, card) neither.
    """
    db = request.app.state.db
    key = str(user["_id"])
    if full(old, user):
        raise HTTPException(409, "Remove an account first")
    welcome(db, user)
    secret = secrets.token_urlsafe(32)
    values = {
        "secret": _hashed(secret),
        "last_seen": now(),
        "main": key,
        "place": _place(request),
    }
    # ``signed_at``: the last strong sign-in, which apps and the CLI are told as
    # ``auth_time``. A face, QR or card is none and never sets or renews it.
    stamps = {}
    if proof:
        stamps["signed_at"] = stamps["confirmed_at"] = now()
    if proof == "trust":
        stamps["trusted_until"] = now() + TRUST
    if launch:
        values["launch"] = launch
        if old:
            values["main"] = old["main"]
    if old:
        values["members." + key] = credential
        values.update({f"{name}.{key}": at for name, at in stamps.items()})
        # A weaker sign-in never keeps what an earlier one proved.
        clear = {
            f"{n}.{key}": "" for n in ("confirmed_at", "approved_at") if n not in stamps
        }
        if not db.web_devices.update_one(
            {"_id": old["_id"], "secret": old["secret"]},
            {"$set": values, **({"$unset": clear} if clear else {})},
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
                **{name: {key: at} for name, at in stamps.items()},
                "members": {key: credential},
                "expires": now() + timedelta(seconds=age),
                "label": request.headers.get("User-Agent", "Browser")[:140],
            }
        )
    response.set_cookie(
        COOKIE, secret, max_age=age, secure=True, httponly=True, samesite="lax"
    )
    method = _method(credential)
    new_device = request.state.new_device = _new_device(
        db, request, response, user, device_id, proof == "trust"
    )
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
