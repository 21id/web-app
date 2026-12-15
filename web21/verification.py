"""Short-lived verification QR distinct from the public profile URL."""

import secrets
from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .onboarding import digest
from .sessions import current, now

router = APIRouter(prefix="/api")


class Proof(BaseModel):
    token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


@router.post("/verification")
def issue(request: Request):
    state = request.app.state
    uid = current(request)[2]["_id"]
    if not state.db.web_cards.find_one({"_id": uid}):
        raise HTTPException(409, "Issue your card first")
    token = secrets.token_urlsafe(32)
    expires = now() + timedelta(seconds=60)
    state.db.web_verifications.replace_one(
        {"_id": uid}, {"hash": digest(token), "expires_at": expires}, upsert=True
    )
    origin = (
        (
            "http://localhost:8765"
            if request.url.hostname == "localhost"
            else "http://127.0.0.1:8765"
        )
        if getattr(state, "synthetic_demo", False)
        else "https://app.21id.uz"
    )
    return {"url": origin + "/verify#" + token, "expires_at": expires}


@router.post("/verify")
def redeem(payload: Proof, request: Request):
    db = request.app.state.db
    proof = db.web_verifications.find_one_and_delete(
        {"hash": digest(payload.token), "expires_at": {"$gt": now()}}
    )
    if proof:
        uid = proof["_id"]
        user = db.user.find_one({"_id": uid, "is_verified": True})
        card = db.web_cards.find_one({"_id": uid})
        if card and user:
            profile = db.web_profiles.find_one({"_id": uid}) or {}
            return {
                "nickname": user["nickname"],
                "campus": user["campus"]["short_name"],
                "student_id": card["student_id"],
                **{f: profile.get(f, user.get(f)) or "" for f in ("name", "surname")},
            }
    raise HTTPException(410, "Code expired or already used")
