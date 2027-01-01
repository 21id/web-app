"""Confirming the active account again, without signing in or switching accounts.

An approval or code in Telegram, a passkey, or an e-mail code for an account without
Telegram. The CLI and docs console confirm here too, with their own token.
"""

from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from . import confirm, hardware, onboarding
from .cards import is_staff
from .developers import Problem
from .onboarding import Code
from .platform_auth import docs_client
from .sessions import (
    ACTIONS,
    ORDINARY,
    RECENT,
    current,
    fresh,
    now,
    record_confirmation,
    renew,
    require_recent,
)

router = APIRouter(prefix="/api/me/reauth")
# Kept apart from the sign-in method, so neither code works for the other purpose.
METHOD = "reauth_email"


def wrong_account():
    return Problem(
        403,
        "reauth_wrong_account",
        "This belongs to another account. Use the active one.",
    )


def known(action):
    if action not in ACTIONS:
        raise Problem(422, "unknown_action", "Unknown action")
    return action


def email_allowed(user):
    # With Telegram the confirmation comes from there; staff have no school mailbox.
    return not user.get("telegram_id") and not is_staff(user)


@router.get("")
def options(request: Request, action: str = ORDINARY):
    """Ways this account can confirm, and whether ``action`` still needs it."""
    device, _, user = current(request)
    state = request.app.state
    methods = []
    if state.db.auth_passkeys.find_one(
        {"subject": str(user["_id"]), "revoked_at": None}, {"_id": 1}
    ):
        methods.append("passkey")
    if confirm.available(state, user):
        methods += ["push", "code"]
    if email_allowed(user):
        methods.append("email")
    proof = (device.get("confirmed_at") or {}).get(str(user["_id"]))
    until = proof + RECENT if proof and proof + RECENT > now() else None
    return {
        "methods": methods,
        "valid_until": until,
        "confirmed": fresh(state.db, device, user["_id"], known(action)),
    }


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(default=ORDINARY, max_length=40)


class Send(Input):
    method: Literal["push", "code"] = "push"


class Poll(Input):
    id: str = Field(pattern=r"^[a-f0-9]{32}$")


class Typed(Poll):
    code: str = Field(pattern=r"^\d{6}$")


@router.post("/telegram/start")
def telegram_start(payload: Send, request: Request):
    device, _, user = current(request)
    return confirm.start(
        request, user, known(payload.action), device["_id"], payload.method
    )


def _settle(request, response, payload, code=None):
    device, _, user = current(request)
    outcome = confirm.check(
        request.app.state,
        payload.id,
        user["_id"],
        known(payload.action),
        device["_id"],
        code,
    )
    if outcome != "approved":
        return {"state": outcome}
    return {
        "state": outcome,
        **renew(request, response, user, "telegram", action=payload.action),
    }


@router.post("/telegram/status")
def telegram_status(payload: Poll, request: Request, response: Response):
    return _settle(request, response, payload)


@router.post("/telegram/code")
def telegram_code(payload: Typed, request: Request, response: Response):
    return _settle(request, response, payload, payload.code)


@router.post("/email/start")
def email_start(request: Request, response: Response):
    user = current(request)[2]
    if user.get("telegram_id") and not is_staff(user):
        raise Problem(409, "use_telegram", "Confirm in Telegram or with a passkey.")
    return onboarding.send_code(
        request, response, user["nickname"], METHOD, subject=user["_id"]
    )


@router.post("/email/verify")
def email_verify(payload: Code, request: Request, response: Response):
    user = current(request)[2]
    logins = request.app.state.db.web_logins
    mine = {**onboarding.match(request, payload.id), "method": METHOD}
    row = logins.find_one(mine, {"subject": 1})
    if row and row["subject"] != user["_id"]:
        raise wrong_account()
    onboarding.check_code(request, payload, METHOD)
    if not logins.delete_one(mine).deleted_count:
        raise Problem(
            410, "email_code_expired", "This code no longer works. Request a new one."
        )
    return renew(request, response, user, "email")


@router.post("/passkey/options")
def passkey_options(request: Request, response: Response):
    current(request)
    return hardware.begin_ceremony("login", request, response)


class Signed(hardware.Ceremony):
    credential: dict


@router.post("/passkey/verify")
def passkey_verify(payload: Signed, request: Request, response: Response):
    user = current(request)[2]
    result = hardware.call(
        request.app.state,
        "passkey/login/verify",
        origin=request,
        binding=hardware.binding(request),
        **payload.model_dump(),
    )
    owner, _ = hardware.proven(request, response, result)
    if owner["_id"] != user["_id"]:
        raise wrong_account()
    return renew(request, response, user, "passkey")


class Computer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=64)


def _cli(request: Request):
    docs_client(request)
    uid = request.state.actor
    return request.app.state.db.user.find_one({"_id": uid}), request.state.holder


@router.post("/cli/register", status_code=204)
def cli_register(payload: Computer, request: Request):
    """The computer's name, so that the student can tell their logins apart."""
    user, holder = _cli(request)
    request.app.state.db.web_cli_logins.update_one(
        {"_id": holder.removeprefix("token:"), "subject": user["_id"]},
        {"$set": {"name": payload.name}},
    )


@router.post("/cli/telegram/start")
def cli_start(payload: Input, request: Request):
    user, holder = _cli(request)
    return confirm.start(request, user, known(payload.action), holder)


@router.post("/cli/telegram/status")
def cli_status(payload: Poll, request: Request):
    user, holder = _cli(request)
    db = request.app.state.db
    outcome = confirm.check(
        request.app.state,
        payload.id,
        user["_id"],
        known(payload.action),
        holder,
    )
    if outcome == "approved":
        record_confirmation(db, holder, user["_id"], payload.action)
    return {"state": outcome}


@router.get("/known")
def known_browsers(request: Request):
    """Browsers where a face alone signs this account in."""
    user = current(request)[2]
    rows = request.app.state.db.web_known_browsers.find(
        {"subject": user["_id"], "known_until": {"$gt": now()}}
    ).sort("used_at", -1)
    return {
        "items": [
            {
                "id": row["_id"],
                "label": row.get("label", ""),
                "place": row.get("place", ""),
                "used_at": row.get("used_at"),
            }
            for row in rows
        ]
    }


@router.delete("/known/{key}", status_code=204)
def forget_browser(key: str, request: Request):
    # Only ever takes a right away, so it asks for no further proof.
    user = current(request)[2]
    request.app.state.db.web_known_browsers.update_one(
        {"_id": key, "subject": user["_id"]}, {"$unset": {"known_until": ""}}
    )


@router.get("/cli")
def cli_logins(request: Request):
    user = current(request)[2]
    rows = request.app.state.db.web_cli_logins.find(
        {"subject": user["_id"], "revoked_at": None}
    ).sort("last_seen", -1)
    return {
        "items": [
            {
                "id": row["_id"],
                "name": row.get("name") or "",
                "created_at": row["created_at"],
                "last_seen": row["last_seen"],
            }
            for row in rows
        ]
    }


@router.delete("/cli/{key}", status_code=204)
def cli_end(key: str, request: Request):
    user = require_recent(request)
    request.app.state.db.web_cli_logins.update_one(
        {"_id": key, "subject": user["_id"]}, {"$set": {"revoked_at": now()}}
    )
