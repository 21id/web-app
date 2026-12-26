"""Anonymous per-campus totals for 21id.uz and stats.21app.uz. Counts only."""

import json
import os
from collections import Counter
from datetime import timedelta
from pathlib import Path
from time import monotonic

from bson import ObjectId
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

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


class Campuses(BaseModel):
    items: list[Campus] = Field(description="One row per campus")
    totals: Counts = Field(description="The listed campuses together")
    updated_at: str = Field(description="When the numbers were collected")


_COUNTS = {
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

# Campuses the public API shows; others are switched on by slug, without a release.
SHOWN = frozenset(
    os.environ.get("PUBLIC_CAMPUSES", "tashkent,samarkand").replace(" ", "").split(",")
)

EXAMPLE = {
    "items": [
        {
            **_COUNTS,
            **{key: STATIC[0][key] for key in ("slug", "code", "city")},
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


def _people(db, resolve, shown, match):
    """Verified students per shown campus, and on all of them."""
    counted = Counter()
    for row in db.user.aggregate(
        [
            {"$match": match},
            {"$group": {"_id": "$campus.short_name", "count": {"$sum": 1}}},
        ]
    ):
        index = resolve(row["_id"])
        if index in shown:
            counted[index] += row["count"]
    return counted, counted.total()


def _disclosed(counted, everywhere):
    """Hide small groups, including ones a total would give away by subtraction."""
    shown = {index: n for index, n in counted.items() if n >= MINIMUM}
    total = sum(shown.values())
    if not 0 < everywhere - total < MINIMUM:
        total = everywhere
    return shown, total if total >= MINIMUM else None


def collect(db) -> Campuses:
    resolve = _resolver(db)
    shown = [index for index, row in enumerate(STATIC) if row["slug"] in SHOWN]
    moment = now()
    since = moment - timedelta(days=30)
    verified = {"is_verified": True}
    students, total_students = _disclosed(*_people(db, resolve, shown, verified))
    new, total_new = _disclosed(
        *_people(
            db,
            resolve,
            shown,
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
    tribes = Counter()
    for row in db.web_tribes.aggregate(
        [{"$group": {"_id": "$campus", "count": {"$sum": 1}}}]
    ):
        tribes[resolve(row["_id"])] += row["count"]

    return Campuses(
        items=[
            Campus(
                slug=STATIC[index]["slug"],
                code=STATIC[index]["code"],
                city=STATIC[index]["city"],
                students=students.get(index),
                new_30d=new.get(index),
                apps=apps[index],
                communities=communities[index],
                tribes=tribes[index],
            )
            for index in shown
        ],
        totals=Counts(
            students=total_students,
            new_30d=total_new,
            apps=sum(apps[index] for index in shown),
            communities=sum(communities[index] for index in shown),
            tribes=sum(tribes[index] for index in shown),
        ),
        updated_at=moment.isoformat(timespec="seconds"),
    )


def headers(request: Request, response):
    """Cache for ten minutes and let only the two public sites read it."""
    if response.status_code == 200:
        response.headers["Cache-Control"] = f"public, max-age={TTL}"
    origin = request.headers.get("Origin")
    # MINI_PUBLIC_ORIGIN is where this deployment serves the public site.
    site = getattr(request.app.state.settings, "mini_public_origin", None)
    if origin and origin in (*ORIGINS, site):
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
