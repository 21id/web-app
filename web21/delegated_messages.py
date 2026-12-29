"""Messages an app sends in a student's name: reviewed templates, hard limits.

An app is told only that a student refuses all app messages. The answer never reveals
whether the recipient exists or blocked the sender; every accepted message counts
against the limits for that reason.
"""

import hashlib
import json
from datetime import timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request
from pymongo.errors import DuplicateKeyError

from . import api_schemas as shape
from . import app_notifications, security_events
from .developers import Problem, own
from .platform_auth import require
from .sessions import now

router = APIRouter(prefix="/api")
LIMITS = {"per_sender": 10, "per_app": 100, "per_recipient": 3}


async def indexes(db):
    db.delegated_messages.create_index(
        [("app_id", 1), ("from_user_id", 1), ("idempotency_key", 1)], unique=True
    )
    db.delegated_quotas.create_index("expires_at", expireAfterSeconds=0)
    db.user_blocks.create_index([("user_id", 1), ("blocked_kind", 1)])


def approved_template(db, app_id, template_id):
    row = db.web_app_notice_templates.find_one(
        {"_id": str(template_id), "app_id": app_id, "status": "approved"}
    )
    if not row:
        raise Problem(404, "template_not_found", "Approved template not found")
    return app_notifications.TemplateCreate(text=row["text"], fields=row["fields"])


def paused(db, user_id):
    row = db.notification_pauses.find_one({"_id": user_id, "resolved_by": None})
    return bool(row) and (row.get("until") is None or row["until"] > now())


def quota_keys(app_id, sender_id, recipient, stamp):
    base = f"{app_id}:{stamp:%Y-%m-%d}"
    return (
        ("per_sender", f"{base}:s:{sender_id}"),
        ("per_app", base),
        ("per_recipient", f"{base}:r:{recipient}"),
    )


def count_quota(db, app_id, sender_id, recipient, session):
    stamp = now()
    keys = quota_keys(app_id, sender_id, recipient, stamp)
    for name, key in keys:
        row = db.delegated_quotas.find_one({"_id": key}, session=session)
        if row and row["count"] >= LIMITS[name]:
            raise Problem(429, "limit_" + name, "Daily message limit reached")
    for _, key in keys:
        db.delegated_quotas.update_one(
            {"_id": key},
            {
                "$inc": {"count": 1},
                "$setOnInsert": {"expires_at": stamp + timedelta(days=2)},
            },
            upsert=True,
            session=session,
        )


def blocked(db, recipient_id, sender_id, app_id, session):
    return bool(
        db.user_blocks.find_one(
            {
                "user_id": recipient_id,
                "$or": [
                    {"blocked_kind": "app", "blocked_id": app_id},
                    {"blocked_kind": "user", "blocked_id": sender_id},
                ],
            },
            session=session,
        )
    )


@router.post(
    "/v1/messages",
    status_code=202,
    responses={
        **shape.ok(shape.Accepted, 202),
        **shape.errors(
            {
                401: [shape.INVALID_TOKEN],
                403: [
                    *shape.BEARER[403][:1],
                    ("insufficient_scope", "Permission messages:send is required"),
                    ("sender_paused", "Your messages are paused for review"),
                ],
                404: [("template_not_found", "Approved template not found")],
                409: [
                    ("idempotency_conflict", "Idempotency key already used"),
                    ("retry", "Retry with the same idempotency key"),
                    (
                        "recipient_refused",
                        "This student does not accept messages from apps.",
                    ),
                ],
                429: [
                    ("rate_limited", "Too many refused messages. Try again later."),
                    ("limit_per_sender", "Daily message limit reached"),
                    ("limit_per_app", "Daily message limit reached"),
                    ("limit_per_recipient", "Daily message limit reached"),
                ],
            },
            {422: ["Values must exactly match the template schema"]},
        ),
    },
)
def send(
    payload: app_notifications.Send,
    request: Request,
    caller: tuple = Depends(require("messages:send")),
):
    user, app = caller
    state = request.app.state
    db = state.db
    sender, app_id = user["_id"], app["_id"]
    fingerprint = hashlib.sha256(
        json.dumps(payload.model_dump(mode="json"), sort_keys=True).encode()
    ).hexdigest()
    query = {
        "app_id": app_id,
        "from_user_id": sender,
        "idempotency_key": str(payload.idempotency_key),
    }

    def replay(row):
        if row["fingerprint"] != fingerprint:
            raise Problem(409, "idempotency_conflict", "Idempotency key already used")
        return {"id": row["_id"], "status": "accepted"}

    if existing := db.delegated_messages.find_one(query):
        return replay(existing)
    text = app_notifications.render(
        approved_template(db, app_id, payload.template_id), payload.values
    )
    nickname = payload.recipient.lower()
    # Before the refusal, so that a paused sender cannot ask about students. The bot
    # checks the pause and the preference again when it delivers.
    if paused(db, sender):
        raise Problem(403, "sender_paused", "Your messages are paused for review")
    app_notifications.refuse_unwanted(state, app_id, nickname)
    message_id = str(uuid4())

    def enqueue(session):
        count_quota(db, app_id, sender, nickname, session)
        recipient = db.user.find_one(
            {"nickname": nickname, "is_verified": True}, {"_id": 1}, session=session
        )
        recipient_id = recipient["_id"] if recipient else None
        deliver = recipient is not None and not blocked(
            db, recipient_id, sender, app_id, session
        )
        stamp = now()
        db.delegated_messages.insert_one(
            {
                "_id": message_id,
                **query,
                "to_user_id": recipient_id,
                "template_id": str(payload.template_id),
                "values": payload.values,
                "fingerprint": fingerprint,
                "status": "pending" if deliver else "blocked",
                "created_at": stamp,
            },
            session=session,
        )
        if deliver:
            db.web_delivery_outbox.insert_one(
                {
                    "_id": str(uuid4()),
                    "kind": "delegated_message",
                    "subject": recipient_id,
                    "message_id": message_id,
                    "app_id": app_id,
                    "app_name": app["name"],
                    "from_user_id": sender,
                    "template_id": str(payload.template_id),
                    "text": text,
                    "status": "pending",
                    "created_at": stamp,
                },
                session=session,
            )

    try:
        app_notifications.transaction(db, enqueue)
    except DuplicateKeyError:
        if existing := db.delegated_messages.find_one(query):
            return replay(existing)
        raise Problem(409, "retry", "Retry with the same idempotency key") from None
    security_events.write(
        db,
        action="message.send",
        actor_id=sender,
        request=request,
        meta={"app_id": app_id, "message_id": message_id},
    )
    return {"id": message_id, "status": "accepted"}


@router.get("/apps/{key}/message-limits")
def limits(key: UUID, request: Request):
    app = own(request, key)
    row = request.app.state.db.delegated_quotas.find_one(
        {"_id": f"{app['_id']}:{now():%Y-%m-%d}"}
    )
    return {"limits": LIMITS, "used_today": row["count"] if row else 0}
