"""Explicitly opted-in, provider-backed student directory (never a roster scrape)."""

import re
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import school
from .onboarding import limited
from .sessions import current, now

router = APIRouter(prefix="/api/directory")
PublicField = Literal["tribe", "campus", "wave", "intensive", "level", "xp", "projects"]


class Visibility(BaseModel):
    model_config = ConfigDict(extra="forbid")
    visible: StrictBool = False
    fields: list[PublicField] = Field(default_factory=list, max_length=7)


class Project(BaseModel):
    id: int
    name: str | None = None
    status: str | None = None
    final_percentage: float | None = None


class Student(BaseModel):
    nickname: str
    tribe: str | None = None
    campus: str | None = None
    wave: str | None = None
    intensive: str | None = None
    level: float | None = None
    xp: float | None = None
    projects: list[Project] | None = None


class Page(BaseModel):
    items: list[Student]
    limit: int
    offset: int
    has_more: bool


def text(value):
    return value if isinstance(value, str) and 0 < len(value) <= 120 else None


def number(value):
    return value if type(value) in (int, float) and 0 <= value <= 1e12 else None


@router.get("/visibility", response_model=Visibility)
def visibility(request: Request):
    uid = current(request)[2]["_id"]
    row = request.app.state.db.web_directory.find_one({"_id": uid}) or {}
    return Visibility(visible=row.get("visible") is True, fields=row.get("fields", []))


@router.patch("/visibility", response_model=Visibility)
def update_visibility(payload: Visibility, request: Request):
    user = current(request)[2]
    nickname = user.get("nickname", "")
    if not re.fullmatch(r"[A-Za-z]{1,8}", nickname):
        raise HTTPException(422, "Invalid School 21 nickname")
    collection = request.app.state.db.web_directory
    previous = collection.find_one({"_id": user["_id"]})
    renamed = previous is not None and previous.get("nickname") != nickname
    fields = [] if renamed else list(dict.fromkeys(payload.fields))
    visible = False if renamed else payload.visible
    update: dict[str, Any] = {
        "$set": {
            "visible": visible,
            "fields": fields,
            "nickname": nickname,
            "nickname_key": nickname.lower(),
        }
    }
    if renamed:
        update["$unset"] = {"stats": "", "refreshed_at": ""}
    collection.update_one({"_id": user["_id"]}, update, upsert=True)
    return Visibility(visible=visible, fields=fields)


@router.post("/refresh", response_model=Student)
def refresh(
    request: Request, resource: Literal["profile", "projects", "coalition"] = "profile"
):
    user = current(request)[2]
    nickname = user.get("nickname", "")
    if not re.fullmatch(r"[A-Za-z]{1,8}", nickname):
        raise HTTPException(422, "Invalid School 21 nickname")
    limited(request.app.state, "directory-refresh:" + str(user["_id"]), 5)
    suffix = "" if resource == "profile" else "/" + resource
    projects_selector = {"limit": 100, "offset": 0} if resource == "projects" else None
    raw = school.call(
        request, f"/v1/participants/{nickname}{suffix}", projects_selector
    )
    if not isinstance(raw, dict):
        raise HTTPException(502, "Invalid School 21 response")
    values = {}
    if resource == "profile":
        # Copy only provider fields; no local identity/contact fields or derived metrics.
        campus = raw.get("campus")
        values = {
            "campus": text(campus.get("shortName"))
            if isinstance(campus, dict)
            else None,
            "wave": text(raw.get("wave")),
            "intensive": text(raw.get("intensive")),
            "level": number(raw.get("level")),
            "xp": number(raw.get("expValue")),
        }
    elif resource == "coalition":
        values = {"tribe": text(raw.get("name"))}
    else:
        projects = raw.get("projects")
        if not isinstance(projects, list) or len(projects) > 100:
            raise HTTPException(502, "Invalid School 21 projects response")
        values["projects"] = [
            Project(
                id=p["id"],
                name=text(p.get("name")),
                status=text(p.get("status")),
                final_percentage=number(p.get("finalPercentage")),
            ).model_dump()
            for p in projects
            if isinstance(p, dict) and type(p.get("id")) is int and p["id"] > 0
        ]
    db = request.app.state.db
    # Replacing a nickname invalidates old snapshots; data never follows a different login.
    previous = db.web_directory.find_one({"_id": user["_id"]}) or {}
    renamed = bool(previous) and previous.get("nickname") != nickname
    stats = previous.get("stats", {}) if not renamed else {}
    stats.update(values)
    snapshot: dict[str, Any] = {
        "nickname": nickname,
        "nickname_key": nickname.lower(),
        "stats": stats,
        "refreshed_at": now(),
    }
    update: dict[str, Any] = {"$set": snapshot}
    if renamed:
        snapshot.update({"visible": False, "fields": []})
    else:
        update["$setOnInsert"] = {"visible": False, "fields": []}
    db.web_directory.update_one({"_id": user["_id"]}, update, upsert=True)
    return Student(nickname=nickname, **stats)


@router.get("", response_model=Page)
def directory(
    request: Request,
    q: str = Query("", max_length=8),
    campus: str | None = Query(None, min_length=1, max_length=120),
    tribe: str | None = Query(None, min_length=1, max_length=120),
    sort: Literal["nickname", "-nickname"] = "nickname",
    limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0, le=10000),
):
    limited(
        request.app.state,
        "directory:" + (request.client.host if request.client else "unknown"),
        2,
    )
    if q and not re.fullmatch(r"[A-Za-z]{1,8}", q):
        raise HTTPException(422, "Use a School 21 nickname prefix")
    match: dict[str, Any] = {
        "visible": True,
        "nickname_key": {"$regex": "^" + re.escape(q.lower())},
        "nickname": {"$regex": "^[A-Za-z]{1,8}$"},
    }
    for key, value in (("campus", campus), ("tribe", tribe)):
        if value is not None:
            match["stats." + key] = value
            match.setdefault("fields", {})["$all"] = [
                k for k, v in (("campus", campus), ("tribe", tribe)) if v is not None
            ]
    # One bounded aggregation joins only current verified accounts, before pagination.
    rows = list(
        request.app.state.db.web_directory.aggregate(
            [
                {"$match": match},
                {
                    "$lookup": {
                        "from": "user",
                        "localField": "_id",
                        "foreignField": "_id",
                        "as": "owner",
                    }
                },
                {"$unwind": "$owner"},
                {
                    "$match": {
                        "owner.is_verified": True,
                        "$expr": {"$eq": ["$owner.nickname", "$nickname"]},
                    }
                },
                {
                    "$sort": {
                        "nickname_key": -1 if sort.startswith("-") else 1,
                        "_id": 1,
                    }
                },
                {"$skip": offset},
                {"$limit": limit + 1},
                {"$project": {"nickname": 1, "fields": 1, "stats": 1}},
            ]
        )
    )
    items = []
    for row in rows[:limit]:
        allowed = set(row.get("fields", [])) & set(Student.model_fields) - {"nickname"}
        items.append(
            Student(
                nickname=row["nickname"],
                **{k: v for k, v in row.get("stats", {}).items() if k in allowed},
            )
        )
    return Page(items=items, limit=limit, offset=offset, has_more=len(rows) > limit)
