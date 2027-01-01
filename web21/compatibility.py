"""Changes of the platform an app opts into by date, as in the app host's `compatibility.ts`.

Behaviour is decided only by `has`. Old behaviour is never removed; only new dates are added.
"""

import re
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Change:
    flag: str  # Turns the change on before its date.
    off_flag: str  # Keeps the old behaviour after it.
    since: str


CHANGES = (
    # Opens without sign-in; calls without a session answer 401 `unauthenticated`.
    Change("optional_sign_in", "sign_in_on_open", "2027-01-01"),
    # The app host passes event streams on as they are written.
    Change("streaming_answers", "buffered_answers", "2027-01-01"),
)
# What a release without a date gets, for ever.
DEFAULT_DATE = "2026-12-31"
NEWEST_DATE = CHANGES[-1].since
HEADER = "21ID-Version"

_BY_FLAG = {change.flag: change for change in CHANGES}
_FLAGS = frozenset(name for c in CHANGES for name in (c.flag, c.off_flag))


def known_date(value: str) -> bool:
    """A real date, not later than the newest one the platform knows."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value, re.ASCII):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return value <= NEWEST_DATE


def known_flags(flags: list[str]) -> bool:
    return set(flags) <= _FLAGS and not any(
        change.flag in flags and change.off_flag in flags for change in CHANGES
    )


def has(app, flag: str, version: str | None = None) -> bool:
    """Whether the live release of `app` gets a change.

    `version` is the date of one request (the `21ID-Version` header) and replaces the app's.
    """
    change = _BY_FLAG[flag]
    release = app.get("release") or {}
    flags = release.get("compatibility_flags", ())
    if change.flag in flags:
        return True
    if change.off_flag in flags:
        return False
    return (version or release.get("compatibility_date", DEFAULT_DATE)) >= change.since
