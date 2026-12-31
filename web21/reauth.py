"""Confirming the active account again, without signing in or switching accounts."""

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from pymongo.errors import DuplicateKeyError

from . import hardware, onboarding
from .cards import is_staff
from .developers import Problem
from .onboarding import Code
from .security import Login, verify
from .sessions import RECENT, current, now, renew

router = APIRouter(prefix="/api/me/reauth")
# Kept apart from the sign-in method, so neither code works for the other purpose.
METHOD = "reauth_email"


def wrong_account():
    return Problem(
        403,
        "reauth_wrong_account",
        "This belongs to another account. Use the active one.",
    )


@router.get("")
def options(request: Request):
    """Ways this account can confirm, and until when the last proof counts."""
    device, _, user = current(request)
    db = request.app.state.db
    methods = [] if is_staff(user) else ["email"]
    if db.auth_passkeys.find_one(
        {"subject": str(user["_id"]), "revoked_at": None}, {"_id": 1}
    ):
        methods.append("passkey")
    if user.get("telegram_id"):
        methods.append("telegram")
    proof = device.get("face_reauth") or {}
    until = proof["at"] + RECENT if proof.get("subject") == user["_id"] else None
    return {
        "methods": methods,
        "valid_until": until if until and until > now() else None,
    }


@router.post("/email/start")
def email_start(request: Request, response: Response):
    user = current(request)[2]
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


class Telegram(BaseModel):
    """A new widget login. Mini App launch data is single-use and no new proof."""

    model_config = ConfigDict(extra="forbid")
    telegram: dict[str, str | int] = Field(min_length=1)


@router.post("/telegram")
def telegram(payload: Telegram, request: Request, response: Response):
    user = current(request)[2]
    state = request.app.state
    account, proof = verify(
        Login(telegram=payload.telegram),
        bytes.fromhex(state.settings.mini_key),
        bytes.fromhex(state.settings.widget_key),
    )
    if account != user.get("telegram_id"):
        raise wrong_account()
    try:
        state.db.web_proofs.insert_one({"_id": proof, "expires": now() + RECENT * 2})
    except DuplicateKeyError:
        raise HTTPException(401, "Telegram login already used") from None
    return renew(request, response, user, "telegram")
