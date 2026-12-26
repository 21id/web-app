"""Anonymous per-campus totals for 21id.uz and stats.21app.uz. Counts only."""

import asyncio
import json
import logging
import time
from collections import Counter
from datetime import timedelta
from pathlib import Path
from time import monotonic

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError

from .school import fetch
from .sessions import now

PATH = "/api/public/campuses"
ORIGINS = ("https://21id.uz", "https://stats.21app.uz")
TTL = 600
# Smaller groups of people are not disclosed.
MINIMUM = 10

router = APIRouter()


class City(BaseModel):
    en: str = Field(description="English")
    ru: str = Field(description="Russian")
    uz: str = Field(description="Uzbek, old alphabet")
    uz_new: str = Field(description="Uzbek, new alphabet")
    tg: str = Field(description="Tajik")


class Counts(BaseModel):
    # School 21 participants; `students` are the ones who use 21ID.
    participants: int | None = Field(
        description="School 21 participants; `null` if unknown or too few"
    )
    students: int | None = Field(
        description="Verified 21ID users; `null` if fewer than 10"
    )
    new_30d: int | None = Field(description="New users in 30 days; `null` if few")
    apps: int = Field(description="Listed mini-apps by local owners")
    communities: int = Field(description="Listed communities")
    tribes: int = Field(description="Tribes")


class Campus(Counts):
    slug: str = Field(description="Stable campus name")
    code: str | None = Field(description="Short code, `null` if unknown")
    city: City = Field(description="City name per language")
    country: str | None = Field(description="Country name")


class Campuses(BaseModel):
    items: list[Campus] = Field(description="One row per campus")
    totals: Counts = Field(description="All campuses together")
    updated_at: str = Field(description="When the numbers were collected")


_COUNTS = {
    "participants": 120,
    "students": 42,
    "new_30d": None,
    "apps": 1,
    "communities": 3,
    "tribes": 2,
}
# The reviewed list of campuses students attend, vendored from
# brand/campuses/campuses.json. School 21 also lists test, canary, QA, online,
# military and «Старт» entries; being absent here is what keeps them out.
STATIC = json.loads(Path(__file__).with_name("campuses.json").read_text("utf-8"))


EXAMPLE = {
    "items": [
        {
            **_COUNTS,
            **{key: STATIC[0][key] for key in ("slug", "code", "city", "country")},
        }
    ],
    "totals": _COUNTS,
    "updated_at": "2026-01-15T10:00:00+00:00",
}


def _names():
    """Every lower-cased way to name a campus to its list position."""
    names = {}
    for index, row in enumerate(STATIC):
        for name in (row["slug"], row["code"], row["school21_name"]):
            if name:
                names[name.casefold()] = index
    # Then bare city names and old short codes; a city's first row is its own campus.
    for index, row in enumerate(STATIC):
        for name in row["city"].values():
            names.setdefault(name.casefold(), index)
    names.setdefault("sam", names["samarkand"])
    return names


NAMES = _names()
PAGE = 1000
DAY = timedelta(days=1)
RETRY = timedelta(hours=1)
# Seconds between School 21 requests, well inside the service account's limits.
PACE = 1


def _resolver(db):
    codes = {
        row["_id"]: row.get("code", "") for row in db.web_campuses.find({}, {"code": 1})
    }

    def resolve(short_name):
        if not isinstance(short_name, str):
            return None
        index = NAMES.get(short_name.casefold())
        if index is None:
            index = NAMES.get(codes.get(short_name, "").casefold())
        return index

    return resolve


def _people(db, resolve, match):
    """Verified students per listed campus, and everywhere."""
    counted, everywhere = Counter(), 0
    for row in db.user.aggregate(
        [
            {"$match": match},
            {"$group": {"_id": "$campus.short_name", "count": {"$sum": 1}}},
        ]
    ):
        everywhere += row["count"]
        index = resolve(row["_id"])
        if index is not None:
            counted[index] += row["count"]
    return counted, everywhere


def _disclosed(counted, everywhere):
    """Hide small groups, including ones a total would give away by subtraction."""
    shown = {index: n for index, n in counted.items() if n >= MINIMUM}
    total = sum(shown.values())
    if not 0 < everywhere - total < MINIMUM:
        total = everywhere
    return shown, total if total >= MINIMUM else None


def collect(db) -> Campuses:
    resolve = _resolver(db)
    moment = now()
    since = moment - timedelta(days=30)
    verified = {"is_verified": True}
    students, total_students = _disclosed(*_people(db, resolve, verified))
    new, total_new = _disclosed(
        *_people(
            db,
            resolve,
            {
                **verified,
                # Registration time is the fallback for rows never re-verified.
                "$or": [
                    {"verified_at": {"$gte": since}},
                    {
                        "verified_at": None,
                        "_id": {"$gte": ObjectId.from_datetime(since)},
                    },
                ],
            },
        )
    )

    app_owners = [
        row.get("owner")
        for row in db.web_apps.find(
            {
                "status": "approved",
                "mini.status": "approved",
                "mini.hidden": {"$ne": True},
            },
            {"owner": 1},
        )
    ]
    # The same rule as the signed-in community directory.
    community_owners = [
        row.get("owner_id")
        for row in db.chat.find(
            {
                "community_id": {"$type": "string", "$ne": ""},
                "$or": [
                    {"listed": True},
                    {"listed": None, "public_url": {"$nin": [None, ""]}},
                ],
            },
            {"owner_id": 1},
        )
    ]
    owner_campus = {
        row["_id"]: resolve((row.get("campus") or {}).get("short_name"))
        for row in db.user.find(
            {"_id": {"$in": list({*app_owners, *community_owners} - {None})}},
            {"campus.short_name": 1},
        )
    }
    apps = Counter(owner_campus.get(owner) for owner in app_owners)
    communities = Counter(owner_campus.get(owner) for owner in community_owners)
    participants = Counter()
    for row in db.web_campus_participants.find({"count": {"$type": "int"}}):
        index = NAMES.get(row["_id"])
        if index is not None:
            participants[index] = row["count"]
    tribes, total_tribes = Counter(), 0
    for row in db.web_tribes.aggregate(
        [{"$group": {"_id": "$campus", "count": {"$sum": 1}}}]
    ):
        total_tribes += row["count"]
        index = resolve(row["_id"])
        if index is not None:
            tribes[index] += row["count"]

    return Campuses(
        items=[
            Campus(
                slug=row["slug"],
                code=row["code"],
                city=row["city"],
                country=row["country"],
                participants=participants.get(index),
                students=students.get(index),
                new_30d=new.get(index),
                apps=apps[index],
                communities=communities[index],
                tribes=tribes[index],
            )
            for index, row in enumerate(STATIC)
        ],
        totals=Counts(
            participants=sum(participants.values()) if participants else None,
            students=total_students,
            new_30d=total_new,
            apps=len(app_owners),
            communities=len(community_owners),
            tribes=total_tribes,
        ),
        updated_at=moment.isoformat(timespec="seconds"),
    )


def sync_participants(state, pause=time.sleep):
    """Store how many participants each listed campus has. Logins are not kept."""
    counted = Counter()
    for index, row in enumerate(STATIC):
        offset = 0
        while True:
            pause(PACE)
            page = fetch(
                state,
                f"/v1/campuses/{row['school21_id']}/participants",
                {"limit": PAGE, "offset": offset},
            )
            logins = (page or {}).get("participants", [])
            counted[index] += len(logins)
            if len(logins) < PAGE:
                break
            offset += PAGE
    # Written only after every campus answered, so a failed run keeps the old numbers.
    for index, count in counted.items():
        state.db.web_campus_participants.replace_one(
            {"_id": STATIC[index]["slug"]},
            {"count": count, "at": now()},
            upsert=True,
        )


def refresh_participants(state):
    """Run the daily sync if it is due; one process claims it."""
    jobs = state.db.web_campus_participants
    moment = now()
    try:
        jobs.update_one(
            {"_id": "_job", "due": {"$lte": moment}},
            {"$set": {"due": moment + DAY}},
            upsert=True,
        )
    except DuplicateKeyError:
        return  # Not due yet.
    try:
        sync_participants(state)
    except HTTPException, KeyError, TypeError, AttributeError:
        logging.getLogger(__name__).exception("Campus participant sync failed")
        jobs.update_one({"_id": "_job"}, {"$set": {"due": moment + RETRY}})


async def participants_loop(state, stopped):
    while not stopped.is_set():
        config = state.settings
        if config.s21api_login and config.s21api_password:
            try:
                await asyncio.to_thread(refresh_participants, state)
            except Exception:
                logging.getLogger(__name__).exception("Campus participant sync failed")
        try:
            await asyncio.wait_for(stopped.wait(), timeout=RETRY.total_seconds() / 4)
        except TimeoutError:
            pass


def headers(request: Request, response):
    """Cache for ten minutes and let only the two public sites read it."""
    if response.status_code == 200:
        response.headers["Cache-Control"] = f"public, max-age={TTL}"
    origin = request.headers.get("Origin")
    if origin in ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
    response.headers["Vary"] = "Origin"


@router.get(
    PATH,
    response_model=Campuses,
    responses={200: {"content": {"application/json": {"example": EXAMPLE}}}},
)
def campuses(request: Request):
    state = request.app.state
    cached = getattr(state, "campuses_cache", None)
    if not cached or cached[0] <= monotonic():
        cached = state.campuses_cache = (monotonic() + TTL, collect(state.db))
    return cached[1]
