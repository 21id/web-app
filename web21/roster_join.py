"""The personal link of an invitation: it proves the mailbox it was mailed to.

The secret is in the URL fragment and only its hash is stored. Opening the link changes
nothing; the button creates the account of a person who has none, once.
"""

import hashlib
import secrets
from datetime import timedelta

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError, PyMongoError

from . import roster, security_events
from .administration import problem
from .client_ip import client_ip
from .onboarding import SCHOOL_DOMAIN, limited_address
from .sessions import attach, now, session

router = APIRouter(prefix="/api/join")
LIFETIME = timedelta(days=14)
STALE = timedelta(days=1)


def hashed(token):
    return hashlib.sha256(token.encode()).hexdigest()


def new_link(db, nickname, batch):
    """A fresh secret for a listed person; any older one dies."""
    token = secrets.token_urlsafe(32)
    link = {
        "hash": hashed(token),
        "email": f"{nickname}@{SCHOOL_DOMAIN}",
        "batch": batch,
        "expires_at": now() + LIFETIME,
    }
    db.web_roster.update_one({"_id": nickname}, {"$set": {"link": link}})
    return token


def restore_link(db, nickname, token, previous):
    """Take back the link of a mail that never left."""
    db.web_roster.update_one(
        {"_id": nickname, "link.hash": hashed(token)},
        {"$set": {"link": previous}} if previous else {"$unset": {"link": ""}},
    )


class Link(BaseModel):
    token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


def gone():
    return problem(
        410,
        "join_link_dead",
        "This link no longer works. Sign in with your school email.",
    )


def live(db, token):
    return {
        "link.hash": hashed(token),
        "link.expires_at": {"$gt": now()},
        "joined_at": None,
        "no_code": True,
        "check": "confirmed",
    }


def holder(request, token):
    """The listed person a working link belongs to; nobody who has an account."""
    state = request.app.state
    limited_address(state, "join", client_ip(request), 1)
    entry = state.db.web_roster.find_one(live(state.db, token))
    if (
        not entry
        or entry["link"]["email"] != f"{entry['_id']}@{SCHOOL_DOMAIN}"
        or state.db.user.find_one({"nickname": entry["_id"]}, {"_id": 1})
    ):
        raise gone()
    return entry


@router.post("/info")
def info(payload: Link, request: Request):
    return {"nickname": holder(request, payload.token)["_id"]}


@router.post("")
def join(payload: Link, request: Request, response: Response):
    entry = holder(request, payload.token)
    state, db, nickname = request.app.state, request.app.state.db, entry["_id"]
    if now() - entry["checked_at"] > STALE:
        entry = roster.check_entry(state, entry)
        if entry["outage"] or entry["check"] == "waiting":
            raise problem(
                503,
                "school_unavailable",
                "School 21 does not answer. Try the link again later.",
            )
        if entry["check"] != "confirmed":
            raise gone()
    stamp = now()
    # Used up first: a second request finds nothing.
    try:
        entry = db.web_roster.find_one_and_update(
            live(db, payload.token),
            {
                "$set": {"joined_at": stamp},
                "$unset": {"link": "", "name": "", "surname": ""},
            },
        )
    except PyMongoError:
        raise problem(503, "join_unavailable", "Try again later.") from None
    if not entry:
        raise gone()
    school = entry["school"]
    user = {
        "nickname": nickname,
        "is_verified": True,
        "verified_at": stamp,
        "created_at": stamp,
        "campus": school["campus"],
        "wave_name": school["wave_name"],
        "parallel": school["parallel"],
        "school_synced_at": entry["checked_at"],
        "communities": [],
        "verifications": [
            {"method": "invite", "verified_at": stamp, "telegram_id": None}
        ],
    }
    try:
        db.user.insert_one(user)
    except DuplicateKeyError:
        raise gone() from None
    # A sign-in by mailbox, but no fresh proof for protected actions.
    attach(request, response, user, "email", session(request))
    security_events.write(
        db, action="account.import.joined", subject_id=user["_id"], request=request
    )
    return {"nickname": nickname}
