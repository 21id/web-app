"""Security audit search for global administrators."""

import re
from datetime import UTC, datetime
from typing import Annotated, Literal

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Query, Request

from .administration import audit, operator

router = APIRouter(prefix="/api/admin")


def people(db, value):
    """Ids matching a user id or nickname. Some services store ids as strings."""
    if ObjectId.is_valid(value):
        return [ObjectId(value), value]
    ids = [
        u["_id"]
        for u in db.user.find({"nickname": value.lstrip("@").lower()}, {"_id": 1})
    ]
    return ids + [str(uid) for uid in ids]


def cursor_filter(after):
    millis, _, key = after.partition(".")
    if not millis.isdigit() or len(millis) > 14 or not key:
        raise HTTPException(422, "after: invalid")
    at = datetime.fromtimestamp(int(millis) / 1000, UTC)
    if ObjectId.is_valid(key):
        key = ObjectId(key)
    return {"$or": [{"at": {"$lt": at}}, {"at": at, "_id": {"$lt": key}}]}


@router.get("/audit")
def search(
    request: Request,
    actor: str = Query("", max_length=64),
    subject: str = Query("", max_length=64),
    action: str = Query("", max_length=80),
    service: Literal["web", "auth", "bot"] | None = None,
    since: Annotated[datetime | None, Query(alias="from")] = None,
    until: Annotated[datetime | None, Query(alias="to")] = None,
    after: str = Query("", max_length=80),
    limit: int = Query(50, ge=1, le=100),
):
    state, admin = operator(request)
    db = state.db
    query: dict = {}
    if actor:
        query["actor_id"] = {"$in": people(db, actor)}
    if subject:
        query["subject_id"] = {"$in": people(db, subject)}
    if action:
        query["action"] = {"$regex": "^" + re.escape(action)}
    if service:
        query["service"] = service
    if since or until:
        query["at"] = {
            **({"$gte": since} if since else {}),
            **({"$lte": until} if until else {}),
        }
    if after:
        query = {"$and": [query, cursor_filter(after)]}
    rows = list(
        db.security_events.find(query).sort([("at", -1), ("_id", -1)]).limit(limit + 1)
    )
    last = rows[limit - 1] if len(rows) > limit else None
    rows = rows[:limit]
    ids = {
        ObjectId(value)
        for row in rows
        for value in (row.get("actor_id"), row.get("subject_id"))
        if value and ObjectId.is_valid(value)
    }
    nicknames = {
        str(u["_id"]): u.get("nickname")
        for u in db.user.find({"_id": {"$in": list(ids)}}, {"nickname": 1})
    }
    audit(state, admin, "audit.view", "audit")

    def present(row):
        actor_id, subject_id = (
            str(row[key]) if row.get(key) else None
            for key in ("actor_id", "subject_id")
        )
        return dict(
            id=str(row["_id"]),
            at=row["at"],
            actor_id=actor_id,
            actor=nicknames.get(actor_id),
            subject_id=subject_id,
            subject=nicknames.get(subject_id),
            meta={
                k: str(v) if isinstance(v, ObjectId) else v
                for k, v in (row.get("meta") or {}).items()
            },
            **{
                k: row.get(k)
                for k in (
                    "action",
                    "outcome",
                    "service",
                    "method",
                    "ip",
                    "user_agent",
                )
            },
        )

    return dict(
        items=[present(row) for row in rows],
        next=f"{round(last['at'].timestamp() * 1000)}.{last['_id']}" if last else None,
    )
