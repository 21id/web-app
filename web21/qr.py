"""Student-side approval for a sign-in started on a second device."""

import hashlib

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, StrictBool

from .sessions import current, now

router = APIRouter(prefix="/api/qr")


class Scan(BaseModel):
    token: str = Field(
        pattern=r"^(?:[A-Za-z0-9_-]{43}|[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12})$"
    )

    def pending(self):
        query = {
            "scan": hashlib.sha256(self.token.encode()).hexdigest(),
            "state": "pending",
            "expires_at": {"$gt": now()},
        }
        if len(self.token) == 36:
            query["purpose"] = "terminal"
        return query


class Decision(Scan):
    approve: StrictBool


@router.post("/preview")
def preview(payload: Scan, request: Request):
    current(request)
    info = request.app.state.db.auth_qr.find_one(
        payload.pending(),
        {
            "_id": 0,
            "name": 1,
            "domain": 1,
            "scopes": 1,
            "secure": 1,
            "expires_at": 1,
            "purpose": 1,
        },
    )
    if not info:
        raise HTTPException(410, "This sign-in code has expired or was already used.")
    return info


@router.post("/decision")
def decide(payload: Decision, request: Request):
    device, _, user = current(request)
    decision = {"state": "denied"}
    if payload.approve and request.app.state.db.auth_qr.find_one(
        {**payload.pending(), "purpose": "portal_passkey"}
    ):
        raise HTTPException(403, "Approve this request with a passkey")
    if payload.approve:
        credential = device["members"].get(str(user["_id"]))
        if (
            len(payload.token) == 36
            and isinstance(credential, str)
            and credential.startswith("face:")
        ):
            raise HTTPException(
                403,
                "Face ID sessions cannot approve a terminal sign-in. "
                "Sign in with school email, Telegram or a passkey.",
            )
        decision = {
            "state": "approved",
            "subject": str(user["_id"]),
            "telegram_id": user.get("telegram_id"),
        }
        credential = device["members"][str(user["_id"])]
        if isinstance(credential, str) and ":" in credential:
            method, _, key = credential.partition(":")
            decision.update(method=method, credential_id=key)
    result = request.app.state.db.auth_qr.update_one(
        payload.pending(), {"$set": decision}
    )
    if not result.modified_count:
        raise HTTPException(410, "This sign-in code has expired or was already used.")
    return {"ok": True}
