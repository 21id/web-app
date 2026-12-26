"""Signed-in student directory built from searchable verified accounts.

A student is searchable once verified and `search_enabled_at` has passed; only the
bot sets that field. Real names match the search only when the owner published them.
"""

import base64
import json
import re
from collections import Counter

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from .onboarding import limited
from .photos import photo_url
from .sessions import current, now

router = APIRouter(prefix="/api/directory")
CORE = "Core program"
STUDENT_FIELDS = {"nickname": 1, "campus": 1, "wave_name": 1, "parallel": 1}


class Student(BaseModel):
    nickname: str
    photo_url: str | None = None
    campus: str | None = None
    wave: str | None = None
    parallel: str | None = None
    tribe: str | None = None


class Page(BaseModel):
    items: list[Student]
    next: str | None = None


class Facet(BaseModel):
    value: str
    count: int


class Facets(BaseModel):
    campuses: list[Facet]
    waves: list[Facet]
    tribes: list[Facet]


def searchable():
    # An administrator may hide a student; unhiding never switches search on.
    return {
        "is_verified": True,
        "search_enabled_at": {"$lte": now()},
        "search_hidden": {"$ne": True},
    }


def parallel_kind(value):
    if not value:
        return None
    return "core" if value == CORE else "intensive"


def parallel_query(kind):
    return CORE if kind == "core" else {"$nin": [None, "", CORE]}


def campus_of(user):
    return (user.get("campus") or {}).get("short_name") or None


def tribes_of(db, users):
    """Tribe name per user id: fresh School 21 membership wins over admin lists."""
    campuses = {u["_id"]: campus_of(u) for u in users}
    ids = list(campuses)
    result = {}
    for row in db.web_tribes.find({"members": {"$in": ids}}):
        for uid in row["members"]:
            if campuses.get(uid) == row["campus"]:
                result[uid] = row["name"]
    for row in db.web_school_tribe_memberships.find(
        {"_id": {"$in": ids}, "expires_at": {"$gt": now()}}
    ):
        if campuses[row["_id"]] == row["campus"]:
            result[row["_id"]] = row["tribe_name"]
    return result


def tribe_condition(db, tribe):
    fresh = {"expires_at": {"$gt": now()}}
    school = db.web_school_tribe_memberships
    named = school.distinct("_id", {**fresh, "tribe_name": tribe})
    overridden = school.distinct("_id", {**fresh, "tribe_name": {"$ne": tribe}})
    manual = [
        {
            "campus.short_name": row["campus"],
            "_id": {"$in": row.get("members", []), "$nin": overridden},
        }
        for row in db.web_tribes.find({"name": tribe})
    ]
    return {"$or": [{"_id": {"$in": named}}, *manual]}


def published_name(db, user):
    """The real name, only when the owner published it on their public profile."""
    uid = user["_id"]
    if not db.web_public_profiles.find_one(
        {"_id": uid, "enabled": True, "show_name": True}, {"_id": 1}
    ):
        return None
    profile = db.web_profiles.find_one({"_id": uid}, {"name": 1, "surname": 1}) or {}
    return full_name(user, profile)


def full_name(user, profile):
    return (
        " ".join(
            value
            for field in ("name", "surname")
            if (value := profile.get(field, user.get(field)))
        )
        or None
    )


def name_matches(db, term):
    published = db.web_public_profiles.distinct(
        "_id", {"enabled": True, "show_name": True}
    )
    if not published:
        return []
    words = term.casefold().split()
    pattern = {"$regex": re.escape(term.split()[0]), "$options": "i"}
    query = {
        "_id": {"$in": published},
        "$or": [{"name": pattern}, {"surname": pattern}],
    }
    fields = {"name": 1, "surname": 1}
    candidates = {row["_id"] for row in db.web_profiles.find(query, {"_id": 1})}
    candidates.update(row["_id"] for row in db.user.find(query, {"_id": 1}))
    if not candidates:
        return []
    ids = list(candidates)
    profiles = {
        row["_id"]: row for row in db.web_profiles.find({"_id": {"$in": ids}}, fields)
    }
    result = []
    for user in db.user.find({"_id": {"$in": ids}}, fields):
        name = (full_name(user, profiles.get(user["_id"], {})) or "").casefold()
        if all(word in name for word in words):
            result.append(user["_id"])
    return result


def blocked_either_way(db, viewer):
    mine = db.user_blocks.distinct(
        "blocked_id", {"user_id": viewer, "blocked_kind": "user"}
    )
    theirs = db.user_blocks.distinct(
        "user_id", {"blocked_id": viewer, "blocked_kind": "user"}
    )
    return mine + theirs


def text_condition(db, term, viewer):
    if term.startswith("@"):
        value = term[1:]
        # Without a signed-in student the owner's sharing and blocks cannot apply.
        if viewer is None or not re.fullmatch(r"[A-Za-z0-9_]{1,32}", value):
            raise HTTPException(
                422, {"code": "invalid_query", "message": "Check the search filters."}
            )
        # Exact match only: a prefix would let anyone spell out usernames.
        hidden = db.web_profiles.distinct("_id", {"contact_sharing.telegram": "nobody"})
        return {
            "telegram_username": {"$regex": f"^{value}$", "$options": "i"},
            "_id": {"$nin": hidden + blocked_either_way(db, viewer)},
        }
    return {
        "$or": [
            {"nickname": {"$regex": "^" + re.escape(term.lower())}},
            {"_id": {"$in": name_matches(db, term)}},
        ]
    }


def encode_cursor(user):
    value = [user["nickname"], str(user["_id"])]
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode()


def after_condition(cursor):
    try:
        nickname, key = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        if not isinstance(nickname, str):
            raise ValueError
        uid = ObjectId(key)
    except ValueError, TypeError, InvalidId:
        raise HTTPException(
            422, {"code": "invalid_cursor", "message": "Refresh the list."}
        ) from None
    return {
        "$or": [
            {"nickname": {"$gt": nickname}},
            {"nickname": nickname, "_id": {"$gt": uid}},
        ]
    }


def search(
    state,
    *,
    viewer=None,
    q="",
    campus=None,
    wave=None,
    tribe=None,
    parallel=None,
    after=None,
    limit=20,
):
    """One directory page. Callers authenticate and rate-limit."""
    db = state.db
    conditions = [searchable(), {"nickname": {"$type": "string"}}]
    if campus:
        conditions.append({"campus.short_name": campus})
    if wave:
        conditions.append({"wave_name": wave})
    if parallel:
        conditions.append({"parallel": parallel_query(parallel)})
    if tribe:
        conditions.append(tribe_condition(db, tribe))
    if term := q.strip():
        conditions.append(text_condition(db, term, viewer))
    if after:
        conditions.append(after_condition(after))
    rows = list(
        db.user.find({"$and": conditions}, STUDENT_FIELDS)
        .sort([("nickname", 1), ("_id", 1)])
        .limit(limit + 1)
    )
    page = rows[:limit]
    tribes = tribes_of(db, page)
    photos = {
        row["_id"]: row["photo"]
        for row in db.web_profiles.find(
            {"_id": {"$in": [u["_id"] for u in page]}, "photo": {"$type": "string"}},
            {"photo": 1},
        )
    }
    return {
        "items": [
            student(state, u, tribes.get(u["_id"]), photos.get(u["_id"])) for u in page
        ],
        "next": encode_cursor(page[-1]) if len(rows) > limit else None,
    }


def student(state, user, tribe, photo):
    """The fields every signed-in student may see."""
    return {
        "nickname": user["nickname"],
        "photo_url": photo_url(state, photo),
        "campus": campus_of(user),
        "wave": user.get("wave_name") or None,
        "parallel": parallel_kind(user.get("parallel")),
        "tribe": tribe,
    }


def throttle(state, key, seconds):
    try:
        limited(state, key, seconds)
    except HTTPException as error:
        if error.status_code != 429:
            raise
        raise HTTPException(
            429, {"code": "rate_limited", "message": "Please wait a moment."}
        ) from None


@router.get("", response_model=Page)
def directory(
    request: Request,
    q: str = Query("", max_length=80),
    campus: str | None = Query(None, max_length=120),
    wave: str | None = Query(None, max_length=120),
    tribe: str | None = Query(None, max_length=120),
    parallel: str | None = Query(None, pattern=r"^(core|intensive)?$"),
    after: str | None = Query(None, max_length=200),
    limit: int = Query(20, ge=1, le=50),
):
    uid = current(request)[2]["_id"]
    throttle(request.app.state, f"directory:{uid}", 1)
    return search(
        request.app.state,
        viewer=uid,
        q=q,
        campus=campus,
        wave=wave,
        tribe=tribe,
        parallel=parallel,
        after=after,
        limit=limit,
    )


def facet(counter):
    return [
        {"value": value, "count": count}
        for value, count in sorted(counter.items(), key=lambda item: item[0])
    ]


@router.get("/facets", response_model=Facets)
def facets(request: Request):
    uid = current(request)[2]["_id"]
    state = request.app.state
    throttle(state, f"directory-facets:{uid}", 1)
    users = list(state.db.user.find(searchable(), {"campus": 1, "wave_name": 1}))
    return {
        "campuses": facet(Counter(c for u in users if (c := campus_of(u)))),
        "waves": facet(Counter(w for u in users if (w := u.get("wave_name")))),
        "tribes": facet(Counter(tribes_of(state.db, users).values())),
    }
