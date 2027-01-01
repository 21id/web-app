"""Sign in with Telegram by a link to the bot.

The browser opens a request, the student confirms it in the bot by pressing the number the
page shows, and the bot records who answered and their nickname. The school email code must
then prove that nickname, whether or not Telegram is already linked: whoever sends somebody
both a link and its number would otherwise be signed in as them.
Signing in connects nothing: the signed-in student is offered to connect Telegram and has
to press a button of its own (`/connect`).

The request id is a UUIDv7, so partly predictable: the browser is bound by an HttpOnly
secret and the link carries a random token of its own.
"""

import re
import secrets
from datetime import timedelta
from uuid import uuid7

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError

from . import security_events
from .client_ip import address_scale, client_ip, ip_group
from .geoip import place_of
from .mini_state import end_mini
from .onboarding import busy, digest, login_info, send_code, spend_budget, warn_of_link
from .sessions import current, device_label, end_trust, now, revoke_cli

router = APIRouter(prefix="/api/telegram-signin")
COOKIE = "__Host-21tg"
TO_CONFIRM = timedelta(minutes=5)
# How long a confirmed request may still be used to ask for the email code.
TO_PROVE = timedelta(minutes=10)
# Rows outlive the request so the page can say it expired.
KEPT = timedelta(hours=1)
WINDOW = 600
STARTS_PER_BROWSER = 10
# Campus addresses are shared, see `address_scale`.
STARTS_PER_ADDRESS = 60
STATES = {
    "pending": "waiting",
    "opened": "opened",
    "nickname": "opened",
    "confirmed": "confirmed",
    "refused": "refused",
    "denied": "refused",
    "taken": "taken",
    "blocked": "blocked",
}


class Start(BaseModel):
    challenge: str | None = Field(None, min_length=1, max_length=8192)


class Attempt(BaseModel):
    id: str = Field(pattern=r"^[a-f0-9]{32}$")


async def indexes(db):
    db.web_telegram_signins.create_index("purge_at", expireAfterSeconds=0)
    db.web_telegram_signins.create_index("browser")


def problem(status, code, message):
    return HTTPException(status, {"code": code, "message": message})


def gone():
    return problem(410, "telegram_signin_expired", "This request has expired.")


@router.post("/start")
def start(payload: Start, request: Request, response: Response):
    state = request.app.state
    username = state.settings.bot_username
    if not re.fullmatch(r"\w{3,32}", username or "", re.ASCII):
        raise problem(
            503, "telegram_signin_unavailable", "Telegram sign-in is unavailable."
        )
    address = client_ip(request)
    per_address = STARTS_PER_ADDRESS * address_scale(state.settings, address)
    source = digest(ip_group(address))
    if spend_budget(state, "tg-signin-ip:" + source, WINDOW) > per_address:
        raise busy(WINDOW)
    secret = request.cookies.get(COOKIE, "")
    if not re.fullmatch(r"[\w-]{43}", secret, re.ASCII):
        secret = secrets.token_urlsafe(32)
    browser = digest(secret)
    if spend_budget(state, "tg-signin:" + browser, WINDOW) > STARTS_PER_BROWSER:
        raise busy(WINDOW)
    app_name = ""
    if payload.challenge:
        try:
            app_name = login_info(payload.challenge, request)["name"]
        except HTTPException:
            raise problem(
                410, "login_request_expired", "Login request expired"
            ) from None
    numbers = secrets.SystemRandom().sample(range(10, 100), 3)
    key = uuid7().hex
    token = secrets.token_urlsafe(16)
    expires = now() + TO_CONFIRM
    rows = state.db.web_telegram_signins
    # One live request per browser. Kept, so that "this was not me" still finds it.
    rows.update_many(
        {"browser": browser, "state": {"$ne": "denied"}},
        {"$set": {"state": "superseded"}},
    )
    rows.insert_one(
        {
            "_id": key,
            "browser": browser,
            "token": digest(token),
            "number": numbers[0],
            "choices": sorted(numbers),
            "state": "pending",
            "app": app_name,
            # Shown to the student in the bot and in the code email.
            "origin": f"{device_label(request.headers.get('User-Agent', ''))} · {address}",
            "place": place_of(state.settings, address),
            "expires_at": expires,
            "purge_at": expires + KEPT,
        }
    )
    response.set_cookie(
        COOKIE,
        secret,
        max_age=int(KEPT.total_seconds()),
        secure=True,
        httponly=True,
        samesite="lax",
    )
    return {
        "id": key,
        "url": f"https://t.me/{username}?start=si_{key}_{token}",
        "number": numbers[0],
        "expires_at": expires,
    }


def own(request, key):
    """This browser's request; anyone else learns nothing about it."""
    row = request.app.state.db.web_telegram_signins.find_one(
        {"_id": key, "browser": digest(request.cookies.get(COOKIE, ""))}
    )
    if not row or row["state"] in ("done", "superseded"):
        raise gone()
    return row


@router.post("/status")
def status(payload: Attempt, request: Request):
    row = own(request, payload.id)
    answer = {"number": row["number"], "expires_at": row["expires_at"]}
    if row["expires_at"] <= now():
        return {**answer, "state": "expired"}
    if row["state"] == "offered":
        raise gone()
    if row["state"] != "confirmed":
        return {**answer, "state": STATES[row["state"]]}
    # The same for every nickname: nothing tells whether it has an account or a link.
    return {
        **answer,
        "state": "confirmed",
        "nickname": row["nickname"],
        # A first name is chosen by its owner and proves nothing: the username or null.
        "telegram_username": row["telegram_username"],
        # The nickname was typed in Telegram: the page asks before sending the code.
        "asked": bool(row.get("asked")),
    }


@router.post("/email")
def email(payload: Attempt, request: Request, response: Response):
    row = own(request, payload.id)
    if row["expires_at"] <= now():
        raise gone()
    if row["state"] == "taken":
        raise problem(409, "telegram_signin_taken", "Somebody else opened this link.")
    if row["state"] != "confirmed":
        raise problem(
            409, "telegram_signin_not_confirmed", "Confirm in Telegram first."
        )
    # Only the holder of the connected Telegram spends this budget, so strangers who use
    # up the shared one cannot lock them out. Both are refused in the same words.
    own_telegram = request.app.state.db.user.find_one(
        {
            "nickname": row["nickname"],
            "is_verified": True,
            "telegram_id": row["telegram_id"],
        },
        {"_id": 1},
    )
    return send_code(
        request,
        response,
        row["nickname"],
        "email",
        own_telegram=bool(own_telegram),
        telegram_request=row["_id"],
        telegram_label=row["telegram_label"],
        browser=f"{row['origin']}, {now():%H:%M} UTC",
        place=row["place"],
    )


@router.post("/connect")
def connect(payload: Attempt, request: Request):
    """Connect the Telegram account that answered, once the signed-in student says so.

    The rules of the profile link hold: it never replaces a link and never takes a
    Telegram account from someone else.
    """
    own(request, payload.id)
    device, _, user = current(request)
    state = request.app.state
    db, uid = state.db, user["_id"]
    row = db.web_telegram_signins.find_one_and_update(
        {
            "_id": payload.id,
            "state": "offered",
            "subject": uid,
            "session": device["_id"],
            "offer_until": {"$gt": now()},
        },
        {"$set": {"state": "done"}},
    )
    if not row:
        raise problem(410, "telegram_offer_expired", "This offer has expired.")
    telegram = row["telegram_id"]
    if user.get("telegram_id"):
        return {
            "telegram": "linked" if user["telegram_id"] == telegram else "other_linked"
        }
    refused = {"telegram": "not_linked"}
    if db.user.find_one({"telegram_id": telegram}, {"_id": 1}):
        return refused
    try:
        revoke_cli(state, uid)
    except httpx.HTTPError:
        return refused
    end_mini(db, user_id=uid)
    try:
        linked = db.user.update_one(
            {
                "_id": uid,
                "telegram_id": None,
                "is_verified": True,
                "deletion_locked_at": None,
            },
            {"$set": {"telegram_id": telegram}, "$unset": {"bot_blocked_at": ""}},
        ).modified_count
    except DuplicateKeyError:
        linked = 0
    if not linked:
        return refused
    end_trust(db, uid, keep=device["_id"])
    warn_of_link(state, user)
    security_events.write(
        db,
        action="auth.recovery.telegram_link",
        actor_id=uid,
        subject_id=uid,
        request=request,
    )
    return {"telegram": "linked"}
