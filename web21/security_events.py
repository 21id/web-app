"""Security audit trail shared with auth-api and the bot, and the student's view of it."""

import logging
from datetime import UTC, datetime
from uuid import uuid4

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Query, Request, Response
from pymongo.errors import PyMongoError

from .client_ip import client_ip

router = APIRouter(prefix="/api/me")

RETENTION = 365 * 86400
PAGE = 30
# Meta keys that could carry a credential, a contact, message text or biometrics.
_PRIVATE = (
    "token",
    "code",
    "secret",
    "password",
    "cookie",
    "key",
    "mac",
    "phone",
    "email",
    "contact",
    "text",
    "message",
    "video",
    "embedding",
    "reference",
    "capture",
    "init_data",
)
_SAFE_KEYS = {"error_code", "reason_code", "key_id", "template_id", "message_id"}


def _clean(meta):
    result = {}
    for key, value in (meta or {}).items():
        if key not in _SAFE_KEYS and any(word in key.lower() for word in _PRIVATE):
            continue
        if isinstance(value, str):
            result[key] = value[:200]
        elif value is None or isinstance(value, (bool, int, float, ObjectId)):
            result[key] = value
        elif isinstance(value, (list, tuple)):
            result[key] = [str(item)[:100] for item in value[:50]]
    return result


async def indexes(db):
    db.web_known_browsers.create_index("expires_at", expireAfterSeconds=0)
    events = db.security_events
    events.create_index("at", expireAfterSeconds=RETENTION)
    for field in ("subject_id", "actor_id", "action"):
        events.create_index([(field, 1), ("at", -1)])


async def record(
    db,
    *,
    action,
    outcome="ok",
    actor_id=None,
    subject_id=None,
    request=None,
    method=None,
    meta=None,
):
    write(
        db,
        action=action,
        outcome=outcome,
        actor_id=actor_id,
        subject_id=subject_id,
        request=request,
        method=method,
        meta=meta,
    )


def write(
    db,
    *,
    action,
    outcome="ok",
    actor_id=None,
    subject_id=None,
    request=None,
    method=None,
    meta=None,
):
    """`record` for synchronous request handlers. Never fails the audited request."""
    headers = request.headers if request is not None else {}
    try:
        db.security_events.insert_one(
            {
                "_id": str(uuid4()),
                "at": datetime.now(UTC),
                "actor_id": actor_id,
                "subject_id": subject_id,
                "action": action,
                "outcome": outcome,
                "service": "web",
                "method": method,
                "ip": client_ip(request) if request is not None else None,
                "user_agent": headers.get("user-agent", "")[:200] or None,
                "device_id": getattr(
                    getattr(request, "state", None), "device_id", None
                ),
                "request_id": headers.get("x-request-id", "")[:64] or None,
                "meta": _clean(meta),
            }
        )
    except PyMongoError:
        logging.getLogger(__name__).exception("Security event was not stored")


def _present(row, uid):
    # Another person's address and browser are not part of the student's history.
    own = row.get("actor_id") in (uid, None)
    return {
        "id": str(row["_id"]),
        "at": row["at"],
        "action": row["action"],
        "outcome": row.get("outcome", "ok"),
        "service": row.get("service"),
        "method": row.get("method"),
        "ip": row.get("ip") if own else None,
        "user_agent": row.get("user_agent") if own else None,
        "device_id": row.get("device_id") if own else None,
    }


@router.get("/security-events")
def mine(request: Request, after: str | None = Query(default=None, max_length=80)):
    from .sessions import current

    uid = current(request)[2]["_id"]
    events = request.app.state.db.security_events
    # auth-api and the bot may store the id as a string.
    ids = [uid, str(uid)]
    query = {"$or": [{"subject_id": {"$in": ids}}, {"actor_id": {"$in": ids}}]}
    if after:
        millis, _, key = after.partition(".")
        if not millis.isdigit() or len(millis) > 14 or not key:
            raise HTTPException(422, "after: invalid")
        at = datetime.fromtimestamp(int(millis) / 1000, UTC)
        if ObjectId.is_valid(key):
            key = ObjectId(key)
        query = {
            "$and": [
                query,
                {"$or": [{"at": {"$lt": at}}, {"at": at, "_id": {"$lt": key}}]},
            ]
        }
    rows = list(events.find(query).sort([("at", -1), ("_id", -1)]).limit(PAGE + 1))
    last = rows[PAGE - 1] if len(rows) > PAGE else None
    return {
        "items": [
            _present(row, row["actor_id"] if row.get("actor_id") in ids else uid)
            for row in rows[:PAGE]
        ],
        "next": f"{round(last['at'].timestamp() * 1000)}.{last['_id']}"
        if last
        else None,
    }


@router.post("/sessions/end")
def end_sessions(request: Request, response: Response):
    """End every session of the active account, and this browser for all its accounts."""
    from .app_logins import sign_out
    from .sessions import current, end_all

    user = current(request)[2]
    event = {
        "action": "auth.sessions.end_all",
        "actor_id": user["_id"],
        "subject_id": user["_id"],
        "request": request,
    }
    try:
        end_all(request.app.state, user)
    except HTTPException:
        write(request.app.state.db, outcome="failed", **event)
        raise
    sign_out(request, response)
    write(request.app.state.db, **event)
    return {"ok": True, "signed_out": True}
