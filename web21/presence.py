"""Proof that somebody stands at a screen, for an app and a person without an account.

The sign-in QR of a screen carries a second, short code that is also readable beside it.
It is another secret than the sign-in code: it signs nobody in, and using it up leaves
the sign-in of a student alone. It lives inside the sign-in record, so it dies with the
QR: when the screen leaves that page, signs somebody in or is blocked.
"""

import re
import secrets
from datetime import timedelta

from pydantic import BaseModel, ConfigDict, Field

from . import device_apps, security_events
from .developers import Problem
from .onboarding import digest, spend_budget
from .sessions import now

ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
LENGTH = 8
# The screen shows a code for a minute, then the next one; each lives half a minute more.
LIFETIME = timedelta(seconds=90)
OVERLAP = timedelta(seconds=30)
# Tries of one app per minute: a code has 39 random bits.
TRIES_PER_MINUTE = 120


class Redeem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(max_length=512)


def is_live(record, code):
    """The code was not used yet and is not about to end."""
    return any(
        item["hash"] == digest(code) and item["until"] > now() + OVERLAP
        for item in record.get("presence", [])
    )


def mint(db, login):
    code = "".join(secrets.choice(ALPHABET) for _ in range(LENGTH))
    db.terminal_logins.update_one(
        {"_id": login},
        {"$push": {"presence": {"hash": digest(code), "until": now() + LIFETIME}}},
    )
    return code


def spoken(code):
    return f"{code[:4]}-{code[4:]}"


def normal(text):
    """The code from a whole QR, from the part after `#`, or as a person typed it."""
    _, dot, last = text.strip().rpartition(".")
    return re.sub(r"[\s-]", "", last if dot else text).upper()


def redeem(ctx, payload: Redeem):
    """Use a code once, for a screen that runs this app."""
    state, app_id = ctx.state, ctx.app["_id"]
    db = state.db
    if spend_budget(state, "screen-redeem:" + app_id, 60) > TRIES_PER_MINUTE:
        raise Problem(
            429,
            "rate_limited",
            "Too many codes from this app",
            headers={"Retry-After": "60"},
            retry_after=60,
        )
    # One answer for every reason: nothing is learnt about other screens.
    refused = Problem(
        410, "code_expired", "This code does not work. Scan the screen again."
    )
    code = normal(payload.code)
    if not re.fullmatch(f"[{ALPHABET}]{{{LENGTH}}}", code):
        raise refused
    key, stamp = digest(code), now()
    live = {
        "method": "qr",
        "expires_at": {"$gt": stamp},
        "presence": {"$elemMatch": {"hash": key, "until": {"$gt": stamp}}},
    }
    record = db.terminal_logins.find_one(live)
    terminal = record and db.terminals.find_one(
        {
            "_id": record["terminal"],
            "status": "active",
            # Still the page on the screen.
            "screen.login": record["_id"],
        }
    )
    entry = terminal and next(
        (a for a in device_apps.apps_of(db, terminal) if a[0]["_id"] == app_id), None
    )
    # Another app's try must not use it up.
    if not entry:
        raise refused
    used = db.terminal_logins.update_one(
        {"_id": record["_id"], **live}, {"$pull": {"presence": {"hash": key}}}
    )
    if not used.modified_count:
        raise refused
    _, release, config = entry
    security_events.write(
        db,
        action="terminal.presence",
        request=ctx.request,
        meta={"terminal": terminal["_id"], "app_id": app_id},
    )
    return {
        "screen": {
            **device_apps.device_identity(terminal, config),
            "door": bool(release.get("doors")),
        }
    }
