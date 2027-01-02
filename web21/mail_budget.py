"""Caps of the bulk mail of 21ID: invitations to 21ID and the invitations of apps.

Sign-in codes are never counted or held.
"""

import json
import time

HOLD = "mail:bulk-hold"
STREAK = "mail:bulk-streak"
HOUR, DAY = "mail:bulk-hour", "mail:bulk-day"
FIRST_HOLD, LONGEST_HOLD = 300, 6 * 3600
# The counter scheme of `onboarding.SPEND`.
SPEND = (
    "local used = redis.call('INCR', KEYS[1]) "
    "if used == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end "
    "return used"
)


def held(state):
    """{"reason", "seconds"} while the mail server refuses us, else None."""
    if not (raw := state.redis.get(HOLD)):
        return None
    row = json.loads(raw)
    return {"reason": row["reason"], "seconds": max(1, int(row["until"] - time.time()))}


def hold(state, reason):
    streak = state.redis.eval(SPEND, 1, STREAK, 86400)
    pause = min(FIRST_HOLD * 2 ** (int(streak) - 1), LONGEST_HOLD)
    row = {"reason": reason, "until": time.time() + pause}
    state.redis.set(HOLD, json.dumps(row), ex=pause)
    return pause


def taken(state):
    state.redis.delete(STREAK)


def room(state):
    settings = state.settings
    return (
        not held(state)
        and int(state.redis.get(HOUR) or 0) < settings.invite_mail_per_hour
        and int(state.redis.get(DAY) or 0) < settings.invite_mail_per_day
    )


def spend(state):
    state.redis.eval(SPEND, 1, HOUR, 3600)
    state.redis.eval(SPEND, 1, DAY, 86400)


def minutes(settings, count):
    """About how long `count` mails take at the caps, with nothing else queued."""
    if not count:
        return 0
    days, rest = divmod(count - 1, settings.invite_mail_per_day)
    hour = min(settings.invite_mail_per_hour, settings.invite_mail_per_day)
    hours, rest = divmod(rest, hour)
    return days * 1440 + hours * 60 + -(-(rest + 1) // settings.invite_mail_per_minute)
