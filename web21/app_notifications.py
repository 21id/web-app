"""Reviewed, literal-only application notices; delivery is exclusively outboxed."""

import hashlib
import json
import math
import re
import unicodedata
from datetime import timedelta
from typing import Literal
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, model_validator
from pymongo.errors import DuplicateKeyError
from redis.exceptions import RedisError

from .administration import (
    Input,
    audit,
    matching,
    operator,
    revision,
    revision_changed,
)
from .developers import Problem
from .developers import actor as acting_student
from .developers import audit as app_event
from .onboarding import check_budget, spend_budget
from .sessions import now

router = APIRouter(prefix="/api")
PLACEHOLDER = re.compile(r"{{([A-Za-z_][A-Za-z0-9_]{0,39})}}")
# Requests are retained for at least 30 days; durable outbox fingerprints also
# prevent replay after request expiry, including jobs still waiting for delivery.
REQUEST_RETENTION = timedelta(days=30)
# Values may not carry anything a chat app would turn into a link: schemes,
# domains in any alphabet (punycode included), IPv4 and IPv6 addresses.
URL_VALUE = re.compile(
    r"(?i)(?:[a-z][a-z0-9+.-]*:|www\.|@|[/\\]{2}|^[/\\]"
    r"|[^\s./]\.(?:xn--[a-z0-9-]+|[^\W\d_]{2,})(?![\w-])"
    r"|(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\.?\d)"
    r"|[0-9a-f]{0,4}::[0-9a-f]{0,4}|(?:[0-9a-f]{1,4}:){3,}[0-9a-f]{1,4})"
)
# The template content a reviewer decides on.
REVIEWED = ("text", "fields")
PENDING_LIMIT = 5
# Refused sends an app may make per hour; after that it learns nothing more.
REFUSED_LIMIT = 60
REFUSED_WINDOW = 3600
PAGE = 100


def indexes(db):
    db.web_app_notice_templates.create_index([("app_id", 1), ("created_at", -1)])
    db.web_app_notice_templates.create_index([("status", 1), ("created_at", 1)])
    db.web_app_notice_requests.create_index("expires_at", expireAfterSeconds=0)
    db.web_app_notice_quotas.create_index("expires_at", expireAfterSeconds=0)
    db.web_delivery_outbox.create_index([("status", 1), ("created_at", 1)])


class Scalar(Input):
    type: Literal["string", "integer", "number", "boolean"]
    max_length: int = Field(default=200, ge=1, le=1000, strict=True)
    minimum: float = Field(
        default=-1000000, ge=-1000000, le=1000000, allow_inf_nan=False
    )
    maximum: float = Field(
        default=1000000, ge=-1000000, le=1000000, allow_inf_nan=False
    )

    @model_validator(mode="after")
    def bounds(self):
        if self.minimum > self.maximum:
            raise ValueError("Invalid scalar range")
        return self


class TemplateCreate(Input):
    text: str = Field(min_length=1, max_length=3000)
    fields: dict[str, Scalar] = Field(max_length=30)

    @model_validator(mode="after")
    def literal_template(self):
        remainder = PLACEHOLDER.sub("", self.text)
        if any(c in remainder for c in "{}") or "{%" in self.text or "{#" in self.text:
            raise ValueError("Only literal {{identifier}} placeholders are allowed")
        if set(PLACEHOLDER.findall(self.text)) != set(self.fields):
            raise ValueError("Schema must exactly match placeholders")
        if any(ord(c) < 32 and c != "\n" for c in self.text):
            raise ValueError("Plain text required")
        return self


class TemplateView(TemplateCreate):
    id: UUID
    app_id: UUID
    app_name: str
    status: Literal["pending", "approved", "rejected", "revoked"]
    revision: str


class Decision(Input):
    revision: str = Field(max_length=64)


class Send(Input):
    template_id: UUID
    recipient: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    values: dict[str, str | int | float | bool] = Field(max_length=30)
    idempotency_key: UUID


class SendView(Input):
    status: Literal["accepted"] = "accepted"


class Preference(Input):
    app_messages: bool = Field(strict=True)


def accepts_messages(user):
    """Messages from apps are on unless the student turned them off.

    The bot applies the same rule. `app_invites_opt_in` is the older switch: only
    students wrote it, so its "off" still counts.
    """
    return user.get("app_messages", user.get("app_invites_opt_in")) is not False


def refuse_unwanted(state, app_id, nickname):
    """Tell an app that a student refuses app messages, before any quota is used.

    Blocks and unknown students stay hidden. The nickname is not stored.
    """

    def spent():
        return Problem(
            429,
            "rate_limited",
            "Too many refused messages. Try again later.",
            headers={"Retry-After": str(REFUSED_WINDOW)},
            retry_after=REFUSED_WINDOW,
        )

    key = "app-refused:" + str(app_id)
    try:
        # Checked before the lookup, so the answer does not depend on the student.
        check_budget(state, key, REFUSED_LIMIT)
    except HTTPException as error:
        if error.status_code != 429:
            raise
        raise spent() from None
    student = state.db.user.find_one(
        {"nickname": nickname, "is_verified": True},
        {"app_messages": 1, "app_invites_opt_in": 1},
    )
    if student and not accepts_messages(student):
        if spend_budget(state, key, REFUSED_WINDOW) > REFUSED_LIMIT:
            raise spent()
        raise Problem(
            409, "recipient_refused", "This student does not accept messages from apps."
        )


@router.get("/app-notifications/preference", response_model=Preference)
def preference(request: Request):
    state, actor = operator(request, required=False)
    user = state.db.user.find_one({"_id": actor}) or {}
    return Preference(app_messages=accepts_messages(user))


@router.patch("/app-notifications/preference", response_model=Preference)
def set_preference(payload: Preference, request: Request):
    state, actor = operator(request, required=False)
    values = payload.model_dump()
    if not payload.app_messages:
        # Read by the previous release, so that going back to it keeps this choice.
        values["app_invites_opt_in"] = False
    state.db.user.update_one({"_id": actor}, {"$set": values})
    return payload


def view(db, row):
    app = db.web_apps.find_one({"_id": row["app_id"]}, {"name": 1}) or {}
    return TemplateView(
        id=row["_id"],
        app_id=row["app_id"],
        app_name=app.get("name", ""),
        text=row["text"],
        fields=row["fields"],
        status=row["status"],
        revision=revision(row, REVIEWED),
    )


def render(template, values):
    if set(values) != set(template.fields):
        raise HTTPException(422, "Values must exactly match the template schema")
    for key, rule in template.fields.items():
        value = values[key]
        valid = {
            "string": type(value) is str,
            "integer": type(value) is int,
            "number": type(value) in (int, float),
            "boolean": type(value) is bool,
        }[rule.type]
        if not valid:
            raise HTTPException(422, "Invalid scalar type")
        if isinstance(value, str) and (
            len(value) > rule.max_length
            or any(
                unicodedata.category(c).startswith("C") or c in "\u2028\u2029"
                for c in value
            )
            or URL_VALUE.search(
                unicodedata.normalize("NFKC", value).replace("\u3002", ".")
            )
        ):
            raise HTTPException(422, "Invalid string value")
        if type(value) in (int, float) and (
            (type(value) is float and not math.isfinite(value))
            or not rule.minimum <= value <= rule.maximum
        ):
            raise HTTPException(422, "Numeric value outside approved range")
    text = PLACEHOLDER.sub(lambda match: str(values[match[1]]), template.text)
    if len(text) > 4000:
        raise HTTPException(422, "Rendered notice is too long")
    return text


@router.post("/apps/{app_id}/notification-templates", response_model=TemplateView)
def submit(app_id: UUID, payload: TemplateCreate, request: Request):
    state, actor = request.app.state, acting_student(request)
    app = state.db.web_apps.find_one(
        {"_id": str(app_id), "owner": actor, "status": "approved"}
    )
    if not app:
        raise HTTPException(404, "Approved owned application not found")
    pending = {"app_id": str(app_id), "status": "pending"}
    row = {
        "_id": str(uuid4()),
        "app_id": str(app_id),
        "owner": actor,
        **payload.model_dump(),
        "status": "pending",
        "created_at": now(),
    }

    def add(session):
        db = state.db
        # Concurrent submits conflict on this write, so the count cannot be stale.
        db.web_app_notice_quotas.update_one(
            {"_id": "pending:" + str(app_id)},
            {
                "$inc": {"count": 1},
                "$set": {"expires_at": now() + timedelta(days=1)},
            },
            upsert=True,
            session=session,
        )
        templates = db.web_app_notice_templates
        if templates.count_documents(pending, session=session) >= PENDING_LIMIT:
            raise Problem(429, "too_many_templates", "Wait for the review first")
        templates.insert_one(row, session=session)

    transaction(state.db, add)
    app_event(request, "app.template.submit", str(app_id), template_id=row["_id"])
    return view(state.db, row)


@router.get("/apps/{app_id}/notification-templates", response_model=list[TemplateView])
def list_templates(app_id: UUID, request: Request):
    state, actor = request.app.state, acting_student(request)
    app = state.db.web_apps.find_one(
        {"_id": str(app_id), "owner": actor, "status": "approved"}
    )
    if not app:
        raise HTTPException(404, "Approved owned application not found")
    rows = state.db.web_app_notice_templates.find(
        {"app_id": str(app_id), "owner": actor}
    )
    return [view(state.db, row) for row in rows.sort("created_at", -1).limit(100)]


@router.get("/admin/notification-templates", response_model=list[TemplateView])
def review_queue(
    request: Request,
    status: Literal["pending", "approved", "rejected", "revoked"] | None = None,
    after: UUID | None = None,
):
    state, _ = operator(request)
    templates = state.db.web_app_notice_templates
    # Independent bounds keep approved templates reachable even with a full
    # pending queue. A page holds at most 100 templates of one status; `after`
    # is the last template id of the previous page.
    statuses = (status,) if status else ("pending", "approved")
    later = {}
    if after:
        last = templates.find_one({"_id": str(after)})
        if not status or not last:
            raise HTTPException(422, "Refresh the list")
        later = {
            "$or": [
                {"created_at": {"$gt": last["created_at"]}},
                {"created_at": last["created_at"], "_id": {"$gt": last["_id"]}},
            ]
        }
    return [
        view(state.db, row)
        for selected in statuses
        for row in templates.find({"status": selected, **later})
        .sort([("created_at", 1), ("_id", 1)])
        .limit(PAGE)
    ]


@router.post(
    "/admin/notification-templates/{template_id}/{decision}",
    response_model=TemplateView,
)
def review(
    template_id: UUID,
    decision: Literal["approve", "reject", "revoke"],
    payload: Decision,
    request: Request,
):
    state, actor = operator(request)
    status = {"approve": "approved", "reject": "rejected", "revoke": "revoked"}[
        decision
    ]
    previous = "approved" if decision == "revoke" else "pending"
    templates = state.db.web_app_notice_templates
    seen = templates.find_one({"_id": str(template_id)})
    if seen and payload.revision != revision(seen, REVIEWED):
        raise revision_changed()
    row = templates.find_one_and_update(
        {
            "_id": str(template_id),
            "status": previous,
            **(matching(seen, REVIEWED) if seen else {}),
        },
        {"$set": {"status": status, "reviewed_by": actor, "reviewed_at": now()}},
        return_document=True,
    )
    if not row:
        raise HTTPException(409, "Template is not eligible for this decision")
    audit(state, actor, "app_notice." + decision, template_id)
    return view(state.db, row)


def bearer(state, request):
    authorization = request.headers.get("Authorization", "")
    if (
        not authorization.startswith("Bearer ")
        or not authorization[7:]
        or len(authorization) > 8192
    ):
        raise HTTPException(401, "Active application bearer required")
    try:
        token = (
            state.hydra.post(
                "/admin/oauth2/introspect", data={"token": authorization[7:]}
            )
            .raise_for_status()
            .json()
        )
    except httpx.HTTPError, ValueError:
        raise HTTPException(503, "Token introspection unavailable") from None
    if not isinstance(token, dict) or token.get("active") is not True:
        raise HTTPException(401, "Active application bearer required")
    app = (
        state.db.web_apps.find_one(
            {"client_id": token.get("client_id"), "status": "approved"}
        )
        if isinstance(token.get("client_id"), str)
        else None
    )
    if not app or token.get("sub") != str(app["owner"]):
        raise HTTPException(403, "Application owner bearer required")
    return app


def transaction(db, operation):
    with db.client.start_session() as session:
        return session.with_transaction(operation)


@router.post("/app-notifications/send", response_model=SendView)
def send(payload: Send, request: Request):
    state = request.app.state
    app = bearer(state, request)
    # Apply to every authenticated attempt, including unknown/opted-out users
    # and retries, before any idempotency or quota record can be written.
    try:
        allowed = state.redis.set(
            "rl:web:app-notice:" + str(app["_id"]), "1", nx=True, ex=1
        )
    except RedisError:
        raise HTTPException(
            503, "Notification ingress temporarily unavailable"
        ) from None
    if not allowed:
        raise HTTPException(429, "Please wait before trying again.")
    db = state.db
    template = db.web_app_notice_templates.find_one(
        {
            "_id": str(payload.template_id),
            "app_id": app["_id"],
            "owner": app["owner"],
            "status": "approved",
        }
    )
    if not template:
        raise HTTPException(404, "Approved template not found")
    text = render(
        TemplateCreate(text=template["text"], fields=template["fields"]), payload.values
    )
    fingerprint = hashlib.sha256(
        json.dumps(
            payload.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()
    key = "app_notice:" + str(app["_id"]) + ":" + str(payload.idempotency_key)

    def replayed(session=None):
        existing = db.web_app_notice_requests.find_one(
            {"_id": key}, session=session
        ) or db.web_delivery_outbox.find_one({"_id": key}, session=session)
        if existing and existing["fingerprint"] != fingerprint:
            raise HTTPException(409, "Idempotency key already used")
        return bool(existing)

    if replayed():
        return SendView()
    refuse_unwanted(state, app["_id"], payload.recipient.lower())

    def enqueue(session):
        if replayed(session):
            return
        stamp = now()
        db.web_app_notice_requests.insert_one(
            {
                "_id": key,
                "fingerprint": fingerprint,
                "created_at": stamp,
                "expires_at": stamp + REQUEST_RETENTION,
            },
            session=session,
        )
        recipient = db.user.find_one(
            {"nickname": payload.recipient.lower(), "is_verified": True},
            session=session,
        )
        if not recipient or db.user_blocks.find_one(
            {
                "user_id": recipient["_id"],
                "blocked_kind": "app",
                "blocked_id": app["_id"],
            },
            session=session,
        ):
            # Deliberately indistinguishable from accepted delivery; never expose directory membership.
            return
        stamp = now()
        for quota_key, limit in (
            (str(app["_id"]), 100),
            (str(app["_id"]) + ":" + str(recipient["_id"]), 3),
        ):
            quota_key += ":" + stamp.strftime("%Y-%m-%d")
            counter = db.web_app_notice_quotas.find_one(
                {"_id": quota_key}, session=session
            )
            if counter and counter["count"] >= limit:
                return
            db.web_app_notice_quotas.update_one(
                {"_id": quota_key},
                {
                    "$inc": {"count": 1},
                    "$setOnInsert": {"expires_at": stamp + timedelta(days=2)},
                },
                upsert=True,
                session=session,
            )
        db.web_delivery_outbox.insert_one(
            {
                "_id": key,
                "kind": "app_notice",
                "subject": recipient["_id"],
                "text": text,
                "app_id": app["_id"],
                "owner": app["owner"],
                "template_id": str(payload.template_id),
                "status": "pending",
                "created_at": stamp,
                "fingerprint": fingerprint,
            },
            session=session,
        )

    try:
        transaction(db, enqueue)
    except DuplicateKeyError:
        existing = db.web_app_notice_requests.find_one(
            {"_id": key}
        ) or db.web_delivery_outbox.find_one({"_id": key})
        if not existing or existing.get("fingerprint") != fingerprint:
            raise HTTPException(
                409, "Concurrent notification request; retry with the same key"
            ) from None
    return SendView()
