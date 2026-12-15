import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from bson import ObjectId
from fastapi import HTTPException, Request, Response
from pymongo.errors import DuplicateKeyError

from .security import Login, verify

COOKIE = "__Host-21id"
AGE = 30 * 86400


def now():
    return datetime.now(UTC)


def session(request: Request):
    secret = request.cookies.get(COOKIE, "")
    return (
        request.app.state.db.web_devices.find_one(
            {
                "secret": hashlib.sha256(secret.encode()).hexdigest(),
                "expires": {"$gt": now()},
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
    return device, users, users[main]


def login(payload: Login, request: Request, response: Response):
    db = request.app.state.db
    settings = request.app.state.settings
    telegram, proof = verify(
        payload, bytes.fromhex(settings.mini_key), bytes.fromhex(settings.widget_key)
    )
    user = db.user.find_one({"telegram_id": telegram, "is_verified": True})
    if not user:
        raise HTTPException(403, "Register with the 21ID bot first")
    old = session(request)
    key = str(user["_id"])
    # A new Mini App launch is not permission to link an unrelated account.
    if payload.init_data and old and old["members"].get(key) != telegram:
        old = None
    if old and len(old["members"]) >= 8 and key not in old["members"]:
        raise HTTPException(409, "Remove an account first")
    try:
        db.web_proofs.insert_one(
            {"_id": proof, "expires": now() + timedelta(minutes=6)}
        )
    except DuplicateKeyError:
        raise HTTPException(401, "Telegram login already used") from None
    return attach(
        request, response, user, telegram, old, proof if payload.init_data else None
    )


def attach(request, response, user, credential, old, launch=None):
    db = request.app.state.db
    key = str(user["_id"])
    if old and len(old["members"]) >= 8 and key not in old["members"]:
        raise HTTPException(409, "Remove an account first")
    secret = secrets.token_urlsafe(32)
    values = {
        "secret": hashlib.sha256(secret.encode()).hexdigest(),
        "last_seen": now(),
        "main": key,
    }
    if credential == "email" or isinstance(credential, int):
        values["face_reauth"] = {"subject": user["_id"], "at": now()}
    if launch:
        values["launch"] = launch
        if old:
            values["main"] = old["main"]
    if old:
        values["members." + key] = credential
        if not db.web_devices.update_one(
            {"_id": old["_id"], "secret": old["secret"]}, {"$set": values}
        ).matched_count:
            raise HTTPException(409, "Device changed")
        age = int((old["expires"] - now()).total_seconds())
    else:
        age = AGE
        db.web_devices.insert_one(
            {
                "_id": str(uuid4()),
                **values,
                "members": {key: credential},
                "expires": now() + timedelta(seconds=age),
                "label": request.headers.get("User-Agent", "Browser")[:140],
            }
        )
    response.set_cookie(
        COOKIE, secret, max_age=age, secure=True, httponly=True, samesite="lax"
    )
    return {"id": key}
