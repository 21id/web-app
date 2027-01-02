"""Joining by a person an administrator listed and vouched for; see `roster`."""

import logging

from pymongo.errors import DuplicateKeyError, PyMongoError

from . import security_events
from .sessions import now

log = logging.getLogger(__name__)


def claim(db, nickname, request):
    """The verified account of a vouched person who has just proved the school email.

    None for everybody else, who join as any new student does.
    """
    try:
        entry = db.web_roster.find_one(
            {"_id": nickname, "vouched": True, "joined_at": None}
        )
        if not entry or db.user.find_one({"nickname": nickname}, {"_id": 1}):
            return None
    except PyMongoError:
        log.exception("The roster was not read; check the Mongo rights")
        return None
    like = db.user.find_one(
        {"campus.short_name": entry["campus"], "campus.uuid": {"$type": "string"}},
        {"campus": 1},
    )
    stamp = now()
    user = {
        "nickname": nickname,
        "is_verified": True,
        "verified_at": stamp,
        "created_at": stamp,
        "campus": like["campus"] if like else {"short_name": entry["campus"]},
        "wave_name": entry["wave"] or None,
        "parallel": None,
        "communities": [],
        "verifications": [
            {
                "method": "email_otp",
                "verified_at": stamp,
                "telegram_id": None,
                "details": {"imported_by": str(entry.get("added_by", ""))},
            }
        ],
        **{f: entry[f] for f in ("name", "surname") if entry.get(f)},
    }
    try:
        db.user.insert_one(user)
    except DuplicateKeyError:
        return None
    db.web_roster.update_one(
        {"_id": nickname}, {"$set": {"joined_at": stamp, "vouched": False}}
    )
    security_events.write(
        db, action="account.import.joined", subject_id=user["_id"], request=request
    )
    return user
