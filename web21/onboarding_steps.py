"""First-run checklist; the digital card is issued without waiting for a photo."""

from typing import Literal, cast

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .cards import issue_card, numbering
from .sessions import current

router = APIRouter(prefix="/api/onboarding")


class Step(BaseModel):
    id: Literal["photo", "contacts", "card", "bot_notice"]
    done: bool


class Onboarding(BaseModel):
    steps: list[Step]
    card_error: str | None = None


def progress(db, user, card_error=None):
    uid = user["_id"]
    profile = db.web_profiles.find_one({"_id": uid}) or {}
    card = bool(db.web_cards.find_one({"_id": uid}, {"_id": 1}))
    if not card and not card_error:
        site, wave = numbering(db, user)
        if not site or not wave:
            card_error = "card_not_configured"
    done = {
        "photo": bool(profile.get("photo")),
        "contacts": "contacts" in profile or "contact_sharing" in profile,
        "card": card,
        "bot_notice": bool(user.get("search_enabled_at")),
    }
    return {
        "steps": [{"id": key, "done": value} for key, value in done.items()],
        "card_error": card_error,
    }


@router.get("", response_model=Onboarding)
def status(request: Request):
    user = current(request)[2]
    return progress(request.app.state.db, user)


@router.post("/complete", response_model=Onboarding)
def complete(request: Request):
    user = current(request)[2]
    db = request.app.state.db
    error = None
    if not db.web_cards.find_one({"_id": user["_id"]}, {"_id": 1}):
        try:
            issue_card(db, user)
        except HTTPException as failure:
            # Missing campus setup or numbers must not stop onboarding.
            if failure.status_code != 409:
                raise
            # Card errors carry a {code, message} object.
            error = cast(dict, failure.detail)["code"]
    return progress(db, user, error)
