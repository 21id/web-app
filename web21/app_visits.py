"""Visits of apps: daily totals, and the least kept per student to count people once.

A visit is a signed-in student active in an app; 30 minutes without activity start a new
one. The owner and managers of an app are counted apart. Days and hours are campus time.

A student's row holds a keyed hash, the last activity and its day. It is what makes
unique students real: each day total notes how long ago its returning students were seen
before (`gaps`), so any window of up to KEEP_STUDENT can count each of them once.
"""

import hashlib
import hmac
import logging
from datetime import date, datetime, timedelta
from enum import IntEnum
from zoneinfo import ZoneInfo

from pydantic import BaseModel
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from .sessions import now

CAMPUS = ZoneInfo("Asia/Tashkent")
VISIT_IDLE = timedelta(minutes=30)
# A student's row is written at most this often, so an idle time is measured this coarsely.
WRITE_EVERY = timedelta(minutes=3)
KEEP_STUDENT = timedelta(days=35)
KEEP_DAYS = timedelta(days=400)
# Managers never see a number of students from 1 up to this one less.
FEW = 3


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
    visits: int
    students: int | None


class Statistics(BaseModel):
    days: int
    # The first day anything was counted, in any app.
    since: str | None
    visits: Figure
    students: Figure
    new_students: Figure
    team_visits: int
    series: list[Day]
    # Visits by hour of day; None while fewer than 3 students made them.
    hours: list[int] | None


def create_indexes(db):
    db.app_visit_days.create_index([("app_id", 1), ("day", 1)])
    db.app_visit_days.create_index("day")
    db.app_visit_days.create_index("expires_at", expireAfterSeconds=0)
    db.app_visit_students.create_index("app_id")
    db.app_visit_students.create_index("student")
    db.app_visit_students.create_index("expires_at", expireAfterSeconds=0)


def pseudonym(settings, user_id):
    """Stands for the student in the visit rows; useless without the server's key."""
    return hmac.new(
        bytes.fromhex(settings.mini_key),
        f"app-visit|{user_id}".encode(),
        hashlib.sha256,
    ).hexdigest()


def record(state, app, user_id):
    """The student is active in the app now. Never fails the request that says so."""
    try:
        _record(state, app, user_id)
    except Exception:
        logging.getLogger(__name__).exception(
            "A visit of %s was not counted", app["_id"]
        )


def _record(state, app, user_id):
    db = state.db
    stamp = now()
    local = stamp.astimezone(CAMPUS)
    day = local.date().isoformat()
    student = pseudonym(state.settings, user_id)
    key = f"{app['_id']}:{student}"
    row = db.app_visit_students.find_one({"_id": key}, {"at": 1, "day": 1})
    if row and row["day"] == day and _aware(row["at"]) > stamp - WRITE_EVERY:
        return
    try:
        # Of parallel requests only one matches or inserts; the rest collide.
        before = db.app_visit_students.find_one_and_update(
            {
                "_id": key,
                "$or": [{"at": {"$lte": stamp - WRITE_EVERY}}, {"day": {"$ne": day}}],
            },
            {
                "$set": {"at": stamp, "day": day, "expires_at": stamp + KEEP_STUDENT},
                "$setOnInsert": {"app_id": app["_id"], "student": student},
            },
            upsert=True,
            return_document=ReturnDocument.BEFORE,
        )
    except DuplicateKeyError:
        return
    visit = not before or stamp - _aware(before["at"]) >= VISIT_IDLE
    # Days since the student's previous day in the app; None: new.
    gap = before and (local.date() - date.fromisoformat(before["day"])).days
    first_today = gap != 0
    team = user_id == app.get("owner") or user_id in app.get("manager_ids", [])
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
    """Totals of the last `period` days; `exact` also shows small numbers of students."""
    days = int(period)
    today = now().astimezone(CAMPUS).date()
    start = today - timedelta(days=days - 1)
    earlier = start - timedelta(days=days)
    stored = {
        date.fromisoformat(row["day"]): row
        for row in db.app_visit_days.find(
            {"app_id": app_id, "day": {"$gte": earlier.isoformat()}}
        )
    }
    current = [(day, row) for day, row in stored.items() if day >= start]
    previous = [(day, row) for day, row in stored.items() if day < start]
    first = db.app_visit_days.find_one({}, {"day": 1}, sort=[("day", 1)])
    since = first and first["day"]
    # A window that began before counting did would show growth that never happened.
    comparable = bool(since) and since <= earlier.isoformat()

    def shown(count):
        return None if not exact and 0 < count < FEW else count

    def total(rows, name):
        return sum(row.get(name, 0) for _, row in rows)

    students = unique(current, start)
    series = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        row = stored.get(day, {})
        series.append(
            {
                "day": day.isoformat(),
                "visits": row.get("visits", 0),
                "students": shown(row.get("students", 0)),
            }
        )
    hours = None
    if exact or students >= FEW:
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
            "previous": shown(unique(previous, earlier)) if comparable else None,
        },
        "new_students": {
            "value": shown(total(current, "new")),
            "previous": shown(total(previous, "new")) if comparable else None,
        },
        "team_visits": total(current, "team_visits"),
        "series": series,
        "hours": hours,
    }
