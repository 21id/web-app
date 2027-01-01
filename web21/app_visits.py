"""Visits of apps: daily totals, and the least kept per student to count people once.

A visit is a signed-in student active in an app; 30 minutes without activity start a new
one. The owner and managers of an app are counted apart. Days and hours are campus time.

A student's row holds a keyed hash, the last activity, its day and the last day counted
as a student (`counted`). That makes unique students real: each day total notes how long
ago its returning students were counted before (`gaps`), so any window of up to
KEEP_STUDENT can count each of them once.

Ordinary OAuth sign-ins happen in auth-api, which writes each one, remembered ones too,
to the shared `audit`: a loop here counts them from there.
"""

import asyncio
import hashlib
import hmac
import logging
import time
from datetime import date, datetime, timedelta
from enum import IntEnum
from zoneinfo import ZoneInfo

from bson import ObjectId
from pydantic import BaseModel
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from .sessions import now

CAMPUS = ZoneInfo("Asia/Tashkent")
VISIT_IDLE = timedelta(minutes=30)
# A student's row is written at most this often, so an idle time is measured this coarsely.
WRITE_EVERY = timedelta(minutes=3)
KEEP_STUDENT = timedelta(days=35)
KEEP_DAYS = timedelta(days=400)
# Managers never see a number of students from 1 up to this one less.
FEW = 3
# Sign-ins are read this far back each time; counting one twice changes nothing.
SIGN_INS_BACK = timedelta(minutes=15)
SIGN_INS_EVERY = 60
# At most one line in this many seconds about visits that could not be counted.
WARN_EVERY = 60
_warned = 0.0
log = logging.getLogger(__name__)


class Period(IntEnum):
    week = 7
    month = 30
    quarter = 90


class Figure(BaseModel):
    # None: fewer than 3 students (value), or nothing to compare with (previous).
    value: int | None
    previous: int | None


class Day(BaseModel):
    day: str
    # None, both: a day with fewer than 3 students, which managers do not see.
    visits: int | None
    students: int | None


class Statistics(BaseModel):
    days: int
    # The first day anything was counted, in any app.
    since: str | None
    visits: Figure
    students: Figure
    new_students: Figure
    # None for managers, who are the team themselves.
    team_visits: int | None
    # True: today is left out until it is over.
    completed_only: bool
    series: list[Day]
    # Visits by hour of day; None for managers while no day may be shown.
    hours: list[int] | None


def create_indexes(db):
    """Refused rights must not stop the API: visits are then slower or not counted."""
    try:
        db.app_visit_days.create_index([("app_id", 1), ("day", 1)])
        db.app_visit_days.create_index("day")
        db.app_visit_days.create_index("expires_at", expireAfterSeconds=0)
        db.app_visit_students.create_index("app_id")
        db.app_visit_students.create_index("student")
        db.app_visit_students.create_index("expires_at", expireAfterSeconds=0)
    except PyMongoError as error:
        log.warning("Visit indexes were not created: %s", type(error).__name__)


def pseudonym(settings, user_id):
    """Stands for the student in the visit rows; useless without the server's key."""
    return hmac.new(
        bytes.fromhex(settings.mini_key),
        f"app-visit|{user_id}".encode(),
        hashlib.sha256,
    ).hexdigest()


def record(state, app, user_id, at=None):
    """The student is active in the app. Never fails the request that says so."""
    try:
        _record(state, app, user_id, at or now())
    except Exception as error:
        _warn(error)


def _warn(error):
    global _warned
    if time.monotonic() - _warned >= WARN_EVERY:
        _warned = time.monotonic()
        log.warning("Visits are not counted: %s", type(error).__name__)


def count_sign_ins(state):
    """Records the recent ordinary sign-ins to apps that auth-api wrote down."""
    from . import mini_apps  # it imports this module

    db = state.db
    since = ObjectId.from_datetime(now() - SIGN_INS_BACK)
    apps: dict = {}
    for event in db.audit.find(
        {"_id": {"$gte": since}, "event": "consent.granted"},
        {"user_id": 1, "client_id": 1, "at": 1},
    ).sort("_id", 1):
        client, subject = event.get("client_id"), event.get("user_id")
        if client not in apps:
            # Approved clients only: the portal's own, test clients and the CLI are none.
            apps[client] = db.web_apps.find_one(
                {"client_id": client, "status": "approved"}
            )
        app = apps[client]
        if not app or not ObjectId.is_valid(subject):
            continue
        user = db.user.find_one(
            {"_id": ObjectId(subject), "is_verified": True, "deletion_locked_at": None},
            {"_id": 1},
        )
        if not user:
            continue
        hosted = (app.get("mini") or {}).get("source") == "hosted"
        # A tester trying an app that is not listed yet is not a visit.
        if (
            hosted
            and not mini_apps.listed(app)
            and mini_apps.insider(db, app, user["_id"])
        ):
            continue
        record(state, app, user["_id"], _aware(event["at"]))


async def sign_in_loop(state, stopped):
    while not stopped.is_set():
        try:
            await asyncio.to_thread(count_sign_ins, state)
        except Exception as error:
            _warn(error)
        try:
            await asyncio.wait_for(stopped.wait(), SIGN_INS_EVERY)
        except TimeoutError:
            pass


def _record(state, app, user_id, stamp):
    db = state.db
    local = stamp.astimezone(CAMPUS)
    day = local.date().isoformat()
    student = pseudonym(state.settings, user_id)
    key = f"{app['_id']}:{student}"
    row = db.app_visit_students.find_one({"_id": key}, {"at": 1, "day": 1})
    if row and row["day"] == day and _aware(row["at"]) > stamp - WRITE_EVERY:
        return
    team = user_id == app.get("owner") or user_id in app.get("manager_ids", [])
    seen = {"at": stamp, "day": day, "expires_at": stamp + KEEP_STUDENT}
    if not team:
        seen["counted"] = day
    try:
        # Of parallel requests only one matches or inserts; the rest collide.
        before = db.app_visit_students.find_one_and_update(
            {
                "_id": key,
                # A late request from before midnight never moves the row back.
                "$or": [{"at": {"$lte": stamp - WRITE_EVERY}}, {"day": {"$lt": day}}],
            },
            {
                "$set": seen,
                "$setOnInsert": {"app_id": app["_id"], "student": student},
            },
            upsert=True,
            return_document=ReturnDocument.BEFORE,
        )
    except DuplicateKeyError:
        return
    visit = not before or stamp - _aware(before["at"]) >= VISIT_IDLE
    # Days since the student was last counted in the app; None: new.
    counted = before and before.get("counted")
    gap = counted and (local.date() - date.fromisoformat(counted)).days
    first_today = gap != 0
    add: dict[str, int] = {}
    if visit:
        if team:
            add["team_visits"] = 1
        else:
            add["visits"] = add[f"hours.{local.hour}"] = 1
    if first_today and not team:
        add["students"] = 1
        add["new" if gap is None or gap > KEEP_STUDENT.days else f"gaps.{gap}"] = 1
    if add:
        db.app_visit_days.update_one(
            {"_id": f"{app['_id']}:{day}"},
            {
                "$inc": add,
                "$setOnInsert": {
                    "app_id": app["_id"],
                    "day": day,
                    "expires_at": stamp + KEEP_DAYS,
                },
            },
            upsert=True,
        )


def _aware(moment: datetime):
    return moment if moment.tzinfo else moment.replace(tzinfo=ZoneInfo("UTC"))


def unique(rows, start: date):
    """Students of the rows counted once, for rows of the days from `start` on."""
    total = 0
    for day, row in rows:
        into = (day - start).days
        total += row.get("new", 0)
        # Seen before the window began: not yet counted in it.
        total += sum(n for gap, n in row.get("gaps", {}).items() if int(gap) > into)
    return total


def statistics(db, app_id, period: Period, *, exact):
    """Totals of the last `period` days.

    Not `exact` (managers): completed days only, and a day with 1 or 2 students is left out
    of the visits, hours and new students. Both are fixed per day, so no two periods
    differ by a hidden visit.
    """
    days = int(period)
    end = now().astimezone(CAMPUS).date() - timedelta(days=0 if exact else 1)
    start = end - timedelta(days=days - 1)
    earlier = start - timedelta(days=days)
    stored = {
        date.fromisoformat(row["day"]): row
        for row in db.app_visit_days.find(
            {
                "app_id": app_id,
                "day": {"$gte": earlier.isoformat(), "$lte": end.isoformat()},
            }
        )
    }
    hidden = set()
    if not exact:
        hidden = {
            day
            for day, row in stored.items()
            if (row.get("visits") or row.get("students"))
            and row.get("students", 0) < FEW
        }
    visible = [(day, row) for day, row in stored.items() if day not in hidden]
    current = [(day, row) for day, row in visible if day >= start]
    previous = [(day, row) for day, row in visible if day < start]
    first = db.app_visit_days.find_one({}, {"day": 1}, sort=[("day", 1)])
    since = first and first["day"]
    # A window that began before counting did would show growth that never happened.
    comparable = bool(since) and since <= earlier.isoformat()

    def shown(count):
        return None if not exact and 0 < count < FEW else count

    def total(rows, name):
        return sum(row.get(name, 0) for _, row in rows)

    # People are counted once over every day: a hidden day takes nobody out of a total.
    students = unique([item for item in stored.items() if item[0] >= start], start)
    series = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        row = stored.get(day, {})
        series.append(
            {
                "day": day.isoformat(),
                "visits": None if day in hidden else row.get("visits", 0),
                "students": None if day in hidden else row.get("students", 0),
            }
        )
    hours = None
    if exact or any(row.get("students") for _, row in current):
        hours = [
            sum(row.get("hours", {}).get(str(hour), 0) for _, row in current)
            for hour in range(24)
        ]
    return {
        "days": days,
        "since": since,
        "visits": {
            "value": total(current, "visits"),
            "previous": total(previous, "visits") if comparable else None,
        },
        "students": {
            "value": shown(students),
            "previous": shown(
                unique([item for item in stored.items() if item[0] < start], earlier)
            )
            if comparable
            else None,
        },
        "new_students": {
            "value": shown(total(current, "new")),
            "previous": shown(total(previous, "new")) if comparable else None,
        },
        "team_visits": total(current, "team_visits") if exact else None,
        "completed_only": not exact,
        "series": series,
        "hours": hours,
    }
