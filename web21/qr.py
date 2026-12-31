"""Student-side approval for a sign-in started on a second device."""

import hashlib

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, StrictBool

from . import security_events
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


def problem(status, code, message):
    return HTTPException(status, {"code": code, "message": message})


def unavailable(db, payload):
    """Why there is no pending request: already answered, or gone."""
    query = payload.pending()
    del query["state"]
    if db.auth_qr.find_one(query, {"_id": 1}):
        return problem(409, "qr_used", "This sign-in code was already used.")
    return problem(410, "qr_expired", "This sign-in code has expired.")


@router.post("/preview")
def preview(payload: Scan, request: Request):
    current(request)
    db = request.app.state.db
    info = db.auth_qr.find_one(
        payload.pending(),
        {
            "_id": 0,
            "name": 1,
            "domain": 1,
            "scopes": 1,
            "secure": 1,
            "expires_at": 1,
            "purpose": 1,
            "device": 1,
            "ip": 1,
            "city": 1,
            "country": 1,
        },
    )
    if not info:
        raise unavailable(db, payload)
    return info


@router.post("/decision")
def decide(payload: Decision, request: Request):
    device, _, user = current(request)
    decision = {"state": "denied"}
    if payload.approve and request.app.state.db.auth_qr.find_one(
        {**payload.pending(), "purpose": "portal_passkey"}
    ):
        raise problem(
            403, "qr_passkey_required", "Approve this request with a passkey."
        )
    if payload.approve:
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
        raise unavailable(request.app.state.db, payload)
    security_events.write(
        request.app.state.db,
        action="auth.qr.approve" if payload.approve else "auth.qr.deny",
        actor_id=user["_id"],
        subject_id=user["_id"],
        request=request,
        method="terminal" if len(payload.token) == 36 else None,
    )
    return {"ok": True}
