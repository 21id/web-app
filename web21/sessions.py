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


def current(request: Request):
    db = request.app.state.db
    device = session(request)
    if not device:
        raise HTTPException(401, "Sign in with Telegram")
    users = {
        str(u["_id"]): u
        for u in db.user.find(
            {
                "_id": {"$in": [ObjectId(k) for k in device["members"]]},
                "is_verified": True,
            }
        )
        if u.get("telegram_id") == device["members"][str(u["_id"])]
    }
    if not users:
        raise HTTPException(401, "Sign in again")
    main = device["main"] if device["main"] in users else next(iter(users))
    db.web_devices.update_one({"_id": device["_id"]}, {"$set": {"last_seen": now()}})
    return device, users, users[main]


def login(payload: Login, request: Request, response: Response):
    db = request.app.state.db
    telegram, proof = verify(payload, request.app.state.settings.botapi_token)
    user = db.user.find_one({"telegram_id": telegram, "is_verified": True})
    if not user:
        raise HTTPException(403, "Register with the 21ID bot first")
    old = session(request)
    key = str(user["_id"])
    if old and len(old["members"]) >= 8 and key not in old["members"]:
        raise HTTPException(409, "Remove an account first")
    try:
        db.web_proofs.insert_one(
            {"_id": proof, "expires": now() + timedelta(minutes=6)}
        )
    except DuplicateKeyError:
        raise HTTPException(401, "Telegram login already used") from None
    secret = secrets.token_urlsafe(32)
    values = {
        "secret": hashlib.sha256(secret.encode()).hexdigest(),
        "last_seen": now(),
        "main": key,
    }
    if old:
        values["members." + key] = telegram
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
                "members": {key: telegram},
                "expires": now() + timedelta(seconds=age),
                "label": request.headers.get("User-Agent", "Browser")[:140],
            }
        )
    response.set_cookie(
        COOKIE, secret, max_age=age, secure=True, httponly=True, samesite="lax"
    )
    return {"id": key}
