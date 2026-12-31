"""Paid physical-card allocation; digital-card activation remains independent."""

import csv
import logging
import re
import zipfile
from datetime import datetime, timedelta
from functools import partial
from io import BytesIO, StringIO
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from botocore.exceptions import ClientError
from bson import ObjectId
from fastapi import APIRouter, HTTPException, Query, Request, Response, UploadFile
from pydantic import Field, field_validator, model_validator
from pymongo.errors import DuplicateKeyError

from . import cards, photos, security_events, sessions
from .administration import (
    Input,
    Reason,
    action_unavailable,
    audit,
    oid,
    operator,
    photo,
    problem,
    reason_required,
    revision,
    revision_changed,
)
from .onboarding import limited
from .photos import drop_portrait
from .physical import REVIEWED, TYPES, copy_portrait, snapshot, version
from .sessions import now
from .spreadsheet import cell

router = APIRouter()
# The only provider status known to mean "not paid": the one a payment starts with.
# Failure states are not documented, so any other status may still become a payment.
UNPAID = "draft"
ORDER_LIFETIME = timedelta(hours=24)
# How long, and how often, a cancelled order is still checked for a late payment.
LATE_PAYMENT = timedelta(days=7)
LATE_CHECK = timedelta(hours=1)
# Cards in one print export: the photos are held in memory.
EXPORT_SIZE = 100
CARD_TYPE = "21ID Original"
# New orders a student may start in 24 hours: each one opens a payment that is then
# rechecked for a week. Opening an existing order again does not count.
DAILY_ORDERS = 5


def indexes(db):
    db.web_card_orders.create_index("active_key", unique=True, sparse=True)
    db.web_card_orders.create_index("owner_series", unique=True, sparse=True)
    db.web_card_orders.create_index("paid_application", unique=True, sparse=True)
    db.web_card_orders.create_index("payment_id", unique=True, sparse=True)
    db.web_card_orders.create_index("pending_uid", unique=True, sparse=True)
    db.web_card_orders.create_index([("owner", 1), ("created_at", -1)])
    db.web_card_orders.create_index([("series_id", 1), ("status", 1)])
    db.web_delivery_outbox.create_index([("status", 1), ("created_at", 1)])


def transaction(db, operation):
    # No nontransactional fallback: reservations, counters and outbox must commit together.
    with db.client.start_session() as session:
        return session.with_transaction(operation)


def staff_account(db, actor):
    user = db.user.find_one({"_id": actor}, {"account_type": 1})
    return cards.is_staff(user or {})


def buyer(request):
    """The signed-in student; staff have no student card to order."""
    state, actor = operator(request, required=False)
    if staff_account(state.db, actor):
        raise cards.not_a_student()
    return state, actor


class SeriesCreate(Input):
    name: str = Field(min_length=1, max_length=120)
    limit: int = Field(gt=0, strict=True)
    price_tiyin: int = Field(gt=0, strict=True)
    pickup_campuses: list[str] = Field(min_length=1, max_length=100)
    details_deadline: datetime
    offer_url: str = Field(max_length=2048)
    offer_version: str = Field(pattern=r"^[a-zA-Z0-9._-]{1,80}$")
    audience: Literal["all_verified", "submitted"] = "all_verified"

    @field_validator("offer_url")
    @classmethod
    def secure_offer(cls, value):
        url = urlsplit(value)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.password
            or url.fragment
        ):
            raise ValueError(
                "An HTTPS offer URL without credentials or fragment is required"
            )
        return value

    @model_validator(mode="after")
    def versioned_offer(self):
        if self.details_deadline.tzinfo is None:
            raise ValueError("Deadline must include a timezone")
        if self.offer_version not in urlsplit(self.offer_url).path.split("/"):
            raise ValueError("Offer URL path must contain its immutable version")
        if len(set(self.pickup_campuses)) != len(self.pickup_campuses):
            raise ValueError("Pickup campuses must be distinct")
        return self


State = Literal["draft", "open", "full", "closed"]


class SeriesView(SeriesCreate):
    id: str
    reserved: int
    paid: int
    announced_at: datetime | None = None
    state: State
    left: int


class PublicSeries(Input):
    """What the link shows before sign-in; no counts of who paid."""

    id: str
    name: str
    price_tiyin: int
    pickup_campuses: list[str]
    details_deadline: datetime
    offer_url: str
    offer_version: str
    state: State
    left: int


class Counts(Input):
    unpaid: int = 0
    photo_review: int = 0
    photo_rejected: int = 0
    to_print: int = 0
    printed: int = 0
    handed_over: int = 0
    cancelled: int = 0
    needs_refund: int = 0


class AdminSeries(SeriesView):
    link: str = Field(description="The page to share with students")
    opened_at: datetime | None = None
    closed_at: datetime | None = None
    counts: Counts


class Place(Input):
    series_id: str = Field(max_length=64)
    pickup_campus: str = Field(max_length=80)
    offer_version: str = Field(max_length=80)
    details_version: str = Field(
        max_length=64, description="`version` of the details the student looked at"
    )
    agree_offer: Literal[True]
    agree_print: Literal[True]
    method: Literal["uzum", "payme"] = "uzum"


class CardDetails(Input):
    name: str = ""
    surname: str = ""
    nickname: str = ""
    campus: str = ""
    photo_url: str | None = None


class CardDraft(CardDetails):
    student_id: str | None = None
    version: str
    missing: list[Literal["name", "photo"]]
    photo_rules: dict


class OrderView(Input):
    id: str
    series_id: str
    application_id: str
    status: Literal["reserved", "paid", "bought", "printed", "delivered", "cancelled"]
    payment_status: str
    price_tiyin: int
    pickup_campus: str
    offer_url: str
    offer_version: str
    checkout_url: str | None = None
    payment_view_url: str | None = None
    receipt_url: str | None = None
    uid: str | None = None
    ready_to_print: bool = False
    created_at: datetime
    can_cancel: bool = Field(False, description="The student can cancel it")
    expires_at: datetime | None = Field(
        None, description="An order that is still unpaid is cancelled after this time"
    )
    needs_refund: bool = Field(
        False, description="Money arrived after the order was cancelled"
    )


class PrintedCard(CardDetails):
    document: str | None = Field(None, description="Assigned after payment")


class Step(Input):
    step: Literal["ordered", "paid", "photo", "printed", "handed_over", "cancelled"]
    state: Literal["done", "current", "todo", "problem"]
    at: datetime | None = None


class OrderStatus(OrderView):
    series_name: str = ""
    details_deadline: datetime | None = None
    photo_status: Literal["pending", "approved", "rejected"] | None = Field(
        None, description="`null`: ordered before photos were reviewed"
    )
    photo_reason: str | None = None
    can_change_details: bool = False
    card: PrintedCard | None = None
    timeline: list[Step] = []


class Student(Input):
    id: str
    nickname: str


class AdminOrder(OrderStatus):
    student: Student
    revision: str = Field(description="Send it back with the photo decision")


class PhotoDecision(Input):
    decision: Literal["approve", "reject"]
    revision: str = Field(max_length=64)
    reason: str = Field("", max_length=240)


class Bulk(Input):
    order_ids: list[str] = Field(min_length=1, max_length=100)
    status: Literal["bought", "printed", "delivered"]


class BulkResult(Input):
    id: str
    ok: bool
    code: str | None = None
    message: str | None = None


class BulkResults(Input):
    results: list[BulkResult]


class AdminCancel(Reason):
    confirm_unknown: bool = Field(
        False,
        strict=True,
        description="Cancel although the payment was never confirmed as created",
    )


class Fulfillment(Input):
    status: Literal["bought", "printed", "delivered"]
    uid: str = Field("", pattern=r"^(?:04[0-9a-fA-F]{12})?$")


class Prepare(Input):
    uid: str = Field(pattern=r"^04[0-9a-fA-F]{12}$")


class Reconcile(Input):
    payment_uuid: UUID
    merchant_match_reference: str = Field(
        min_length=1,
        max_length=500,
        pattern=r"\S",
        description="External merchant evidence reference uniquely matching this payment to this order; "
        "same-value or otherwise ambiguous matches must remain reserved.",
    )
    merchant_match_confirmed: Literal[True] = Field(
        description="Administrator attests the external evidence uniquely identifies this order. "
        "This is a privileged manual decision, not provider-verified order correlation.",
    )


class AnnouncementView(Input):
    queued: int


class Announcement(Input):
    expected: int | None = Field(
        None, ge=0, description="The count the administrator confirmed"
    )


class Audience(Input):
    count: int = Field(description="Students an announcement would message now")


def series_left(row):
    return max(0, row["limit"] - row["reserved"] - row["paid"])


def series_state(row) -> State:
    if not (row.get("opened_at") or row.get("announced_at")):
        return "draft"
    if row.get("closed_at") or row["details_deadline"] <= now():
        return "closed"
    return "open" if series_left(row) else "full"


def series_values(row):
    return dict(
        id=row["_id"],
        **{k: row[k] for k in SeriesCreate.model_fields},
        reserved=row["reserved"],
        paid=row["paid"],
        announced_at=row.get("announced_at"),
        state=series_state(row),
        left=series_left(row),
    )


def series_view(row):
    return SeriesView(**series_values(row))


def series_not_found():
    return problem(404, "series_not_found", "This series does not exist.")


def series_counts(db, keys):
    """How far the orders of each series are, in one query."""
    result = {key: Counts() for key in keys}
    fields = ("series_id", "status", "payment_status", "photo_status", "needs_refund")
    for group in db.web_card_orders.aggregate(
        [
            {"$match": {"series_id": {"$in": list(keys)}}},
            {"$group": {"_id": {f: f"${f}" for f in fields}, "count": {"$sum": 1}}},
        ]
    ):
        row, count = group["_id"], group["count"]
        counts = result[row["series_id"]]
        status = row.get("status")
        if status in ("paid", "bought"):
            name = {"approved": "to_print", "rejected": "photo_rejected"}.get(
                row.get("photo_status"), "photo_review"
            )
        else:
            name = {"reserved": "unpaid", "delivered": "handed_over"}.get(
                status, status
            )
        setattr(counts, name, getattr(counts, name) + count)
        if row.get("needs_refund"):
            counts.needs_refund += count
    return result


def admin_series_views(state, rows):
    counts = series_counts(state.db, [row["_id"] for row in rows])
    origin = getattr(state.settings, "portal_origin", "https://app.21id.uz")
    return [
        AdminSeries(
            **series_values(row),
            link=f"{origin.rstrip('/')}/physical?series={row['_id']}",
            opened_at=row.get("opened_at"),
            closed_at=row.get("closed_at"),
            counts=counts[row["_id"]],
        )
        for row in rows
    ]


def photo_state(row):
    """The review of the photo to print. An order without one counts as not reviewed:
    the older checkout stored none. Printed and cancelled cards need no review."""
    if row["status"] in ("printed", "delivered", "cancelled"):
        return row.get("photo_status")
    return row.get("photo_status") or "pending"


def order_view(row):
    values = {k: row.get(k) for k in OrderView.model_fields if k != "id"}
    if row["status"] not in ("printed", "delivered"):
        values["uid"] = None
    values["ready_to_print"] = bool(
        row["status"] == "bought"
        and row.get("bound_uid")
        and row.get("pending_uid") == row["bound_uid"]
    )
    needs_refund = bool(row.get("needs_refund"))
    values["needs_refund"] = needs_refund
    values["payment_view_url"] = (
        f"https://checkout.multicard.uz/check/{row['payment_id']}"
        if row.get("payment_id") and (row["payment_status"] == "paid" or needs_refund)
        else None
    )
    unpaid = row["status"] == "reserved" and bool(row.get("payment_id"))
    values["can_cancel"] = unpaid
    values["expires_at"] = row["created_at"] + ORDER_LIFETIME if unpaid else None
    if row["status"] == "cancelled":
        values["checkout_url"] = None
    return OrderView(id=row["_id"], **values)


def timeline(row):
    """Where the order is; the first step that is not done is the current one."""
    if row["status"] == "cancelled":
        return [
            Step(step="ordered", state="done", at=row["created_at"]),
            Step(step="cancelled", state="done", at=row.get("cancelled_at")),
        ]
    printed = row.get("printed_at")
    reached: list[tuple[Any, datetime | None]] = [
        ("ordered", row["created_at"]),
        ("paid", row.get("paid_at")),
        ("photo", row.get("photo_reviewed_at") or printed),
        ("printed", printed),
        ("handed_over", row.get("delivered_at")),
    ]
    photo_status = photo_state(row)
    if photo_status is None:
        reached = [item for item in reached if item[0] != "photo"]
    steps, current = [], True
    for step, at in reached:
        done = bool(at) and not (step == "photo" and photo_status != "approved")
        state = "done" if done else "current" if current else "todo"
        if step == "photo" and photo_status == "rejected" and state == "current":
            state = "problem"
        current = current and done
        steps.append(Step(step=step, state=state, at=at if done else None))
    return steps


def status_values(state, rows):
    """The student's view of each order, with its series and card read in two queries."""
    db = state.db
    series = {
        s["_id"]: s
        for s in db.web_issuance_series.find(
            {"_id": {"$in": [row["series_id"] for row in rows]}}
        )
    }
    ids = [oid(row["application_id"]) for row in rows]
    physical = {c["_id"]: c for c in db.physical_cards.find({"_id": {"$in": ids}})}
    for row, key in zip(rows, ids, strict=True):
        batch = series.get(row["series_id"], {})
        card = physical.get(key)
        details = (card or {}).get("details", {})
        deadline = batch.get("details_deadline")
        # After a cancellation the application may already belong to a newer order.
        own = card is not None and card.get("issuance_order_id") == row["_id"]
        yield (
            card,
            dict(
                order_view(row),
                series_name=batch.get("name", ""),
                details_deadline=deadline,
                photo_status=photo_state(row),
                photo_reason=row.get("photo_reason"),
                can_change_details=row["status"] in ("reserved", "paid", "bought")
                and (
                    row.get("photo_status") == "rejected"
                    or bool(deadline and deadline > now())
                ),
                timeline=timeline(row),
                card=PrintedCard(
                    **{k: details.get(k) or "" for k in PRINTED},
                    photo_url=photo(state, details.get("photo")) or None,
                    document=card.get("document"),
                )
                if own
                else None,
            ),
        )


PRINTED = ("name", "surname", "nickname", "campus")


def status_view(state, row):
    [(_, values)] = status_values(state, [row])
    return OrderStatus(**values)


def tell(db, key, row, event, session):
    """Queue a bot message about the student's own order, once per `key`."""
    fields = {"subject": row["owner"], "order_id": row["_id"], "event": event}
    queue(db, key, "card_order", fields, session)


def queue(db, key, kind, fields, session):
    """Queue a message the bot words itself, in the student's language, when it sends."""
    row = {"kind": kind, **fields, "status": "pending", "created_at": now()}
    db.web_delivery_outbox.update_one(
        {"_id": key}, {"$setOnInsert": row}, upsert=True, session=session
    )


def outbox(db, key, kind, payload, session):
    db.web_delivery_outbox.update_one(
        {"_id": key},
        {
            "$setOnInsert": {
                "kind": kind,
                "payload": payload,
                "status": "pending",
                "created_at": now(),
                **(
                    {
                        "subject": payload["subject"],
                        "text": payload["text"],
                        "url": payload["url"],
                        **(
                            {"receipt_url": payload["receipt_url"]}
                            if "receipt_url" in payload
                            else {}
                        ),
                        **(
                            {
                                "order_id": payload["order_id"],
                                "student_name": payload["student_name"],
                            }
                            if kind == "issuance_paid"
                            else {}
                        ),
                    }
                    if kind == "issuance_paid"
                    else {}
                ),
            }
        },
        upsert=True,
        session=session,
    )


def owned(request, key):
    state, actor = operator(request, required=False)
    row = state.db.web_card_orders.find_one({"_id": key, "owner": actor})
    if not row:
        raise HTTPException(404, "Unknown order")
    return state, row


def provider(state):
    client = getattr(state, "multicard", None)
    if client is None:
        raise HTTPException(503, "Payment service is not configured")
    return client


@router.get("/api/issuance/series", response_model=list[SeriesView])
def list_series(request: Request):
    state, actor = operator(request, required=False)
    if staff_account(state.db, actor):
        return []
    return [
        series_view(row)
        for row in state.db.web_issuance_series.find(
            {"details_deadline": {"$gt": now()}}
        ).sort("created_at", -1)
        if series_state(row) == "open"
    ]


@router.get("/api/issuance/series/{key}", response_model=PublicSeries)
def shared_series(key: str, request: Request):
    """The page behind the shared link. Works without a session, also when it is over."""
    row = request.app.state.db.web_issuance_series.find_one({"_id": key})
    if not row or series_state(row) == "draft":
        raise series_not_found()
    values = series_values(row)
    return PublicSeries(**{k: values[k] for k in PublicSeries.model_fields})


@router.get("/api/admin/issuance/series", response_model=list[AdminSeries])
def admin_series(request: Request):
    state, _ = operator(request)
    rows = list(state.db.web_issuance_series.find().sort("created_at", -1))
    return admin_series_views(state, rows)


def switch_series(request, key, field, action):
    """Set `opened_at` or `closed_at` once; repeating it changes nothing."""
    state, actor = operator(request)
    series = state.db.web_issuance_series
    if not series.find_one({"_id": key}, {"_id": 1}):
        raise series_not_found()
    if series.update_one(
        {"_id": key, field: None}, {"$set": {field: now()}}
    ).modified_count:
        audit(state, actor, action, key)
    return admin_series_views(state, [series.find_one({"_id": key})])[0]


@router.post("/api/admin/issuance/series/{key}/open", response_model=AdminSeries)
def open_series(key: str, request: Request):
    """Make the link work without messaging anybody."""
    return switch_series(request, key, "opened_at", "issuance.series.open")


@router.post("/api/admin/issuance/series/{key}/close", response_model=AdminSeries)
def close_series(key: str, request: Request):
    """Take no new orders. Orders that exist are paid, printed and handed over."""
    return switch_series(request, key, "closed_at", "issuance.series.close")


@router.post("/api/admin/issuance/series", response_model=SeriesView)
def create_series(payload: SeriesCreate, request: Request):
    state, actor = operator(request)
    if payload.details_deadline <= now():
        raise HTTPException(422, "Details deadline must be in the future")
    if state.db.web_campuses.count_documents(
        {"_id": {"$in": payload.pickup_campuses}}
    ) != len(payload.pickup_campuses):
        raise HTTPException(422, "Choose configured pickup campuses")
    row = dict(
        _id=str(uuid4()),
        **payload.model_dump(),
        reserved=0,
        paid=0,
        announced_at=None,
        created_at=now(),
        created_by=actor,
    )
    # Series terms have no update route; accepted versions can never be rewritten.
    state.db.web_issuance_series.insert_one(row)
    return series_view(row)


def recipients_of(db, row, session=None):
    """Who an announcement of this series messages."""
    audience: dict = {"is_verified": True, "telegram_id": {"$gt": 0}, **cards.STUDENTS}
    if row.get("audience") == "submitted":
        applicants = db.physical_cards.distinct(
            "subject", {"status": "submitted"}, session=session
        )
        audience["_id"] = {"$in": applicants}
    return {u["_id"] for u in db.user.find(audience, {"_id": 1}, session=session)}


@router.get("/api/admin/issuance/series/{key}/audience", response_model=Audience)
def audience(key: str, request: Request):
    """How many students an announcement would message. Sends nothing."""
    state, _ = operator(request)
    row = state.db.web_issuance_series.find_one({"_id": key})
    if not row:
        raise problem(404, "series_not_found", "This series does not exist.")
    return Audience(count=len(recipients_of(state.db, row)))


@router.post(
    "/api/admin/issuance/series/{key}/announce", response_model=AnnouncementView
)
def announce(key: str, request: Request, payload: Announcement | None = None):
    state, actor = operator(request)
    db = state.db

    def commit(session):
        row = db.web_issuance_series.find_one({"_id": key}, session=session)
        if not row:
            raise HTTPException(404, "Unknown series")
        if row.get("announced_at"):
            return AnnouncementView(queued=0)
        if row.get("closed_at"):
            raise series_closed()
        recipients = recipients_of(db, row, session)
        if payload and payload.expected not in (None, len(recipients)):
            raise HTTPException(
                409,
                {
                    "code": "audience_changed",
                    "message": "The number of students changed. Confirm again.",
                    "count": len(recipients),
                },
            )
        for subject in recipients:
            fields = {"subject": subject, "series_id": key}
            queue(db, f"series:{key}:{subject}", "card_series", fields, session)
        db.web_issuance_series.update_one(
            {"_id": key},
            {"$set": {"announced_at": now(), "announced_by": actor}},
            session=session,
        )
        return AnnouncementView(queued=len(recipients))

    return transaction(db, commit)


def series_closed():
    return problem(409, "series_closed", "This series is closed.")


def hold(db, session, *, actor, application, choice):
    """Take one place in the series; returns the order with what was accepted."""
    series = db.web_issuance_series.find_one({"_id": choice.series_id}, session=session)
    state = series_state(series) if series else "draft"
    if state == "draft":
        raise series_not_found()
    if state == "closed":
        raise series_closed()
    if choice.offer_version != series["offer_version"]:
        raise problem(409, "offer_changed", "Review the current offer.")
    if choice.pickup_campus not in series["pickup_campuses"]:
        raise problem(422, "pickup_not_available", "Choose a campus of this series.")
    campus = db.web_campuses.find_one({"_id": choice.pickup_campus}, session=session)
    if not campus or not re.fullmatch(r"[A-Z]{3}", campus.get("code", "")):
        raise HTTPException(409, "Pickup campus code is not configured")
    if not db.user.find_one(
        {"_id": actor, "is_verified": True, **cards.STUDENTS}, session=session
    ):
        raise HTTPException(403, "A verified linked account is required")
    # Orders counted before an account was deleted and registered again.
    holder = db.user.find_one({"_id": actor}, {"carried_orders": 1}, session=session)
    carry = (holder or {}).get("carried_orders") or {}
    carried = carry["count"] if carry and carry["until"] > now() else 0
    recent = list(
        db.web_card_orders.find(
            {"owner": actor, "created_at": {"$gt": now() - timedelta(days=1)}},
            {"created_at": 1},
            session=session,
        ).sort("created_at", 1)
    )
    if len(recent) + carried >= DAILY_ORDERS:
        free = (
            recent[-DAILY_ORDERS]["created_at"] + timedelta(days=1)
            if len(recent) >= DAILY_ORDERS
            else carry["until"]
        ) - now()
        wait = max(1, int(free.total_seconds()) + 1)
        raise HTTPException(
            429,
            {
                "code": "order_limit",
                "message": "Too many new orders today. Try again later.",
                "retry_after": wait,
            },
            {"Retry-After": str(wait)},
        )
    if not db.web_issuance_series.update_one(
        {
            "_id": series["_id"],
            "closed_at": None,
            "$expr": {"$lt": [{"$add": ["$reserved", "$paid"]}, "$limit"]},
        },
        {"$inc": {"reserved": 1}},
        session=session,
    ).modified_count:
        raise problem(409, "series_full", "No cards are left in this series.")
    stamp = now()
    return dict(
        _id=str(uuid4()),
        owner=actor,
        series_id=series["_id"],
        application_id=application,
        active_key=application,
        owner_series=f"{series['_id']}:{actor}",
        status="reserved",
        payment_status="creating",
        photo_status="pending",
        price_tiyin=series["price_tiyin"],
        pickup_campus=choice.pickup_campus,
        pickup_campus_code=campus["code"],
        offer_url=series["offer_url"],
        offer_version=series["offer_version"],
        agreed_at=stamp,
        agreed_by=actor,
        created_at=stamp,
        payment_method=choice.method,
    )


def attach(db, session, card, order, **values):
    """Tie an existing application to its order, unless it changed or has one."""
    if not db.physical_cards.update_one(
        {
            "_id": card["_id"],
            "status": card["status"],
            "issuance_order_id": {"$exists": False},
        },
        {
            "$set": {"status": "approved", "issuance_order_id": order["_id"], **values},
        },
        session=session,
    ).modified_count:
        raise HTTPException(409, "Physical card changed or is already reserved")


def reserve_order(db, actor, choice, details):
    """Application and order in one transaction; returns (order, whether it is new)."""

    def commit(session):
        card = db.physical_cards.find_one({"open_subject": actor}, session=session)
        existing = card and db.web_card_orders.find_one(
            {"active_key": str(card["_id"]), "owner": actor}, session=session
        )
        if existing and existing["status"] != "delivered":
            if existing["series_id"] == choice.series_id:
                return existing, False
            raise HTTPException(
                409,
                {
                    "code": "order_exists",
                    "message": "You already have an open order.",
                    "order_id": existing["_id"],
                },
            )
        if card and (existing or card["status"] not in ("submitted", "approved")):
            raise problem(409, "card_exists", "You already have a physical card.")
        application = card["_id"] if card else ObjectId()
        row = hold(
            db, session, actor=actor, application=str(application), choice=choice
        )
        # What was on the card before, such as a legacy document number, stays.
        kept = card.get("details", {}) if card else {}
        values = {
            "details": {**kept, **details},
            "approved_details_at": row["agreed_at"],
        }
        if card:
            attach(db, session, card, row, **values)
        else:
            db.physical_cards.insert_one(
                dict(
                    _id=application,
                    subject=actor,
                    open_subject=actor,
                    card_type=CARD_TYPE,
                    technology=TYPES[CARD_TYPE],
                    status="approved",
                    issuance_order_id=row["_id"],
                    **values,
                ),
                session=session,
            )
        db.web_card_orders.insert_one(row, session=session)
        return row, True

    try:
        return transaction(db, commit)
    except DuplicateKeyError:
        # The same student sent it twice: the second attempt finds the first order.
        return transaction(db, commit)


def payment_ready(state, method):
    """The provider and the receipt line, or why nobody can pay now."""
    client = provider(state)
    if method not in getattr(state, "issuance_payment_methods", ("uzum",)):
        raise HTTPException(422, "Payment method is not enabled")
    ofd = getattr(state, "issuance_ofd", None)
    if not ofd:
        raise HTTPException(503, "Merchant receipt configuration is unavailable")
    return client, ofd


def create_payment(state, client, ofd, row):
    # Never retry creation after an ambiguous upstream failure: it could charge twice.
    # Reservations remain held until the provider proves payment impossible.
    from .multicard import MulticardError

    db = state.db
    key = row["_id"]
    try:
        payment = client.create(
            row["price_tiyin"],
            row["payment_method"],
            [{**ofd, "price": row["price_tiyin"], "qty": 1}],
        )
    except MulticardError, ValueError:
        db.web_card_orders.update_one(
            {"_id": key}, {"$set": {"payment_status": "unknown"}}
        )
        raise HTTPException(
            503,
            "Payment creation could not be confirmed; do not create another payment",
        ) from None
    db.web_card_orders.update_one(
        {"_id": key, "payment_status": "creating"},
        {
            "$set": {
                "payment_id": payment["uuid"],
                "checkout_url": payment["checkout_url"],
                "payment_status": "pending",
            }
        },
    )
    return db.web_card_orders.find_one({"_id": key})


def card_details(state, uid):
    """What will be printed. Only a photo made for the card counts, not the profile's."""
    details = snapshot(state, uid)
    profile = state.db.web_profiles.find_one({"_id": uid}, {"card_photo": 1}) or {}
    return {**details, "photo": profile.get("card_photo") or ""}


@router.get("/api/issuance/card", response_model=CardDraft)
def card_draft(request: Request):
    state, actor = buyer(request)
    details = card_details(state, actor)
    digital = state.db.web_cards.find_one({"_id": actor}, {"student_id": 1}) or {}
    return CardDraft(
        **{k: details[k] for k in PRINTED},
        photo_url=photo(state, details["photo"]) or None,
        student_id=digital.get("student_id"),
        version=version(details),
        missing=[k for k in ("name", "photo") if not details[k]],
        photo_rules=photos.CARD_PHOTO,
    )


@router.put("/api/issuance/photo", response_model=CardDraft)
def put_card_photo(file: UploadFile, request: Request):
    state, actor = buyer(request)
    limited(state, "card-photo:" + str(actor), 2)
    photos.save_card_photo(state, actor, file.file.read(photos.MAX_BYTES + 1))
    return card_draft(request)


@router.post("/api/issuance/orders", response_model=OrderStatus)
def place(payload: Place, request: Request):
    """Apply, reserve and open the payment in one step."""
    state, actor = buyer(request)
    client, ofd = payment_ready(state, payload.method)
    details = card_details(state, actor)
    if not details["photo"]:
        raise problem(409, "photo_required", "Add a photo for the card first.")
    if not details["name"] or version(details) != payload.details_version:
        raise problem(409, "details_changed", "Check your card details again.")
    # The personal number is printed on the card: nobody pays for one without it.
    user = state.db.user.find_one({"_id": actor, "is_verified": True})
    if not user:
        raise HTTPException(403, "A verified linked account is required")
    transaction(state.db, lambda session: cards.issue(state.db, user, session))
    before = state.db.physical_cards.find_one(
        {"subject": actor}, {"details.photo": 1}, sort=[("_id", -1)]
    )
    portrait = copy_portrait(state, details["photo"])
    created = False
    try:
        row, created = reserve_order(
            state.db,
            actor,
            payload,
            {**details, "photo": portrait},
        )
    finally:
        # Refused, or an order that already has its own copy.
        if not created:
            state.s3.delete_object(Bucket=state.settings.s3_bucket, Key=portrait)
    if created:
        drop_portrait(state, ((before or {}).get("details") or {}).get("photo"))
        row = create_payment(state, client, ofd, row)
    return status_view(state, row)


@router.get("/api/issuance/orders", response_model=list[OrderStatus])
def orders(request: Request):
    state, actor = operator(request, required=False)
    rows = list(state.db.web_card_orders.find({"owner": actor}).sort("created_at", -1))
    return [OrderStatus(**values) for _, values in status_values(state, rows)]


@router.get("/api/issuance/orders/{key}", response_model=OrderStatus)
def status(key: str, request: Request):
    return status_view(*owned(request, key))


@router.post("/api/issuance/orders/{key}/refresh", response_model=OrderStatus)
def refresh(key: str, request: Request):
    state, row = owned(request, key)
    if row["payment_status"] == "paid":
        prepare_paid_keys(state, row)
        return status_view(state, row)
    if row["status"] == "cancelled":
        return status_view(state, row)
    if not row.get("payment_id"):
        raise HTTPException(409, "Payment creation is awaiting reconciliation")
    from .multicard import MulticardError

    try:
        payment = provider(state).status(
            row["payment_id"], row["price_tiyin"], row["payment_method"]
        )
    except MulticardError, ValueError:
        raise HTTPException(503, "Payment verification unavailable") from None
    return status_view(state, settle_payment(state, row, payment))


def payment_unknown(status=503):
    return problem(
        status,
        "payment_status_unknown",
        "The payment could not be checked, so nothing was changed.",
    )


def already_paid():
    return problem(409, "order_already_paid", "This order is already paid.")


def release(state, row, action, actor, **details):
    """Cancel an unpaid order and give back its slot, card and unique keys.

    Returns the stored order: a payment that got there first is left alone. The
    payment id stays, because the old payment page may still accept money.
    """
    db = state.db
    key = row["_id"]

    def commit(session):
        current = db.web_card_orders.find_one({"_id": key}, session=session)
        if current["status"] != "reserved":
            return current
        # Attached after the caller asked the provider: that answer is about nothing.
        if current.get("payment_id") != row.get("payment_id"):
            raise payment_unknown()
        values = {"status": "cancelled", "cancelled_at": now(), "cancelled_by": actor}
        db.web_card_orders.update_one(
            {"_id": key},
            {"$set": values, "$unset": {"active_key": "", "owner_series": ""}},
            session=session,
        )
        db.web_issuance_series.update_one(
            {"_id": current["series_id"]}, {"$inc": {"reserved": -1}}, session=session
        )
        db.physical_cards.update_one(
            {"_id": oid(current["application_id"]), "issuance_order_id": key},
            {"$unset": {"issuance_order_id": ""}},
            session=session,
        )
        db.admin_audit.insert_one(
            {"actor": actor, "action": action, "target": key, "at": now(), **details},
            session=session,
        )
        return {**current, **values}

    return transaction(db, commit)


def cancel_order(request, state, row, actor, *, confirm_unknown=False, **details):
    """Ask the provider first; only an order known to be unpaid is released."""
    from .multicard import MulticardError

    if row["payment_status"] == "paid":
        raise already_paid()
    if row["status"] == "cancelled":
        return row
    if row.get("payment_id"):
        try:
            payment = provider(state).status(
                row["payment_id"], row["price_tiyin"], row["payment_method"]
            )
        except MulticardError, ValueError, HTTPException, httpx.HTTPError:
            raise payment_unknown() from None
        if payment["status"] == "success":
            if settle_payment(state, row, payment)["payment_status"] == "paid":
                raise already_paid()
        elif payment["status"] != UNPAID:
            raise payment_unknown()
    elif not confirm_unknown:
        # Asking again cannot help: there is no payment to ask about.
        raise payment_unknown(409)
    details["confirm_unknown"] = confirm_unknown
    result = release(state, row, "issuance.cancel", actor, **details)
    if result["payment_status"] == "paid":
        raise already_paid()
    security_events.write(
        state.db,
        action="issuance.cancel",
        actor_id=actor,
        subject_id=row["owner"],
        request=request,
        meta={"target": row["_id"]},
    )
    return result


@router.post("/api/issuance/orders/{key}/cancel", response_model=OrderStatus)
def cancel(key: str, request: Request):
    state, row = owned(request, key)
    return status_view(state, cancel_order(request, state, row, row["owner"]))


@router.post("/api/admin/card-orders/{key}/cancel", response_model=OrderView)
def admin_cancel(key: str, payload: AdminCancel, request: Request):
    state, actor = operator(request)
    row = state.db.web_card_orders.find_one({"_id": key})
    if not row:
        raise HTTPException(404, "Unknown order")
    return order_view(cancel_order(request, state, row, actor, **payload.model_dump()))


def settle_payment(state, row, payment):
    db = state.db
    key = row["_id"]

    def settle(session):
        current = db.web_card_orders.find_one(
            {"_id": key, "owner": row["owner"]}, session=session
        )
        if current["payment_status"] == "paid" or current.get("needs_refund"):
            return current
        if payment["status"] != "success":
            db.web_card_orders.update_one(
                {"_id": key}, {"$set": {"payment_checked_at": now()}}, session=session
            )
            return current
        if current["status"] == "cancelled":
            # The slot may belong to somebody else by now: refund, never revive.
            late = {"needs_refund": True, "late_payment_at": now()}
            db.web_card_orders.update_one({"_id": key}, {"$set": late}, session=session)
            db.admin_audit.insert_one(
                {
                    "actor": None,
                    "action": "issuance.late_payment",
                    "target": key,
                    "at": now(),
                },
                session=session,
            )
            return {**current, **late}
        values = {
            "payment_status": "paid",
            "status": "paid",
            "paid_at": now(),
            "paid_application": current["application_id"],
            "receipt_url": payment.get("receipt_url"),
        }
        db.web_card_orders.update_one({"_id": key}, {"$set": values}, session=session)
        db.web_issuance_series.update_one(
            {"_id": current["series_id"]},
            {"$inc": {"reserved": -1, "paid": 1}},
            session=session,
        )
        physical = db.physical_cards.find_one(
            {"_id": oid(current["application_id"])}, session=session
        )
        if (
            not physical
            or physical.get("status") in ("rejected", "expired", "revoked")
            or physical.get("issuance_order_id") != key
        ):
            raise HTTPException(409, "Physical card is unavailable")
        document = physical.get("document") or physical.get("details", {}).get(
            "document"
        )
        if not document:
            serial = cards.next_number(
                db, f"document:{current['pickup_campus']}", 999999, session
            )
            document = f"D{current['pickup_campus_code']} {serial:06}"
        fenced = db.physical_cards.update_one(
            {
                "_id": physical["_id"],
                "status": physical["status"],
                "issuance_order_id": key,
            },
            {"$set": {"document": document, "details.document": document}},
            session=session,
        )
        if not fenced.matched_count:
            raise HTTPException(409, "Physical card changed during payment settlement")
        details = physical.get("details", {})
        student_name = " ".join(
            details.get(field) or "" for field in ("name", "surname")
        ).strip()
        payload = {
            "order_id": key,
            "subject": current["owner"],
            "application_id": current["application_id"],
            "student_name": student_name,
            "text": f"Physical card payment confirmed: {student_name}. Order {key}.",
            "url": "https://app.21id.uz/cards",
            "receipt_url": f"https://checkout.multicard.uz/check/{current['payment_id']}",
        }
        outbox(db, f"paid:{key}", "issuance_paid", payload, session)
        outbox(
            db,
            f"vault:{key}",
            "issuance.keys.prepare",
            {"order_id": key, "application_id": current["application_id"]},
            session,
        )
        return {**current, **values}

    try:
        result = transaction(db, settle)
    except DuplicateKeyError:
        report_conflict(db, key)
        raise problem(
            409,
            "document_conflict",
            "Your payment is kept. An administrator has to check the card number.",
        ) from None
    if result["payment_status"] == "paid":
        prepare_paid_keys(state, result)
    return result


def report_conflict(db, key):
    """Money arrived but the card's number belongs to another card. The order stays
    reserved, so nothing prints or releases it; every later check tries again."""
    logging.getLogger(__name__).error("Card number conflict on order %s", key)
    if db.web_card_orders.update_one(
        {"_id": key, "document_conflict_at": None},
        {"$set": {"document_conflict_at": now()}},
    ).modified_count:
        db.admin_audit.insert_one(
            {
                "actor": None,
                "action": "issuance.document_conflict",
                "target": key,
                "at": now(),
            }
        )


def prepare_paid_keys(state, row):
    from . import issuance_keys

    job = state.db.web_delivery_outbox.find_one(
        {"_id": f"vault:{row['_id']}", "status": "pending"}
    )
    if not job:
        return
    try:
        issuance_keys.prepare(state, row["application_id"])
    except HTTPException, httpx.HTTPError, ValueError:
        state.db.web_delivery_outbox.update_one(
            {"_id": job["_id"], "status": "pending"}, {"$set": {"attempted_at": now()}}
        )
        return
    state.db.web_delivery_outbox.update_one(
        {"_id": job["_id"]}, {"$set": {"status": "done", "completed_at": now()}}
    )


def reconcile_pending(state, limit=50):
    """One bounded timer pass; ambiguous creation never causes a second charge."""
    from .multicard import MulticardError

    db = state.db
    rows = (
        db.web_card_orders.find(
            {
                "payment_id": {"$exists": True},
                "payment_status": {"$ne": "paid"},
                "$or": [
                    {"status": "reserved"},
                    {
                        "status": "cancelled",
                        "needs_refund": {"$ne": True},
                        "cancelled_at": {"$gt": now() - LATE_PAYMENT},
                        "payment_checked_at": {"$not": {"$gt": now() - LATE_CHECK}},
                    },
                ],
            }
        )
        .sort([("payment_checked_at", 1), ("created_at", 1)])
        .limit(max(1, min(limit, 100)))
    )
    attempted = set()
    for row in rows:
        attempted.add(row["_id"])
        try:
            payment = provider(state).status(
                row["payment_id"], row["price_tiyin"], row["payment_method"]
            )
            settle_payment(state, row, payment)
            if (
                payment["status"] == UNPAID
                and row["status"] == "reserved"
                and row["created_at"] <= now() - ORDER_LIFETIME
            ):
                release(state, row, "issuance.expire", None)
        except MulticardError, ValueError, HTTPException, httpx.HTTPError:
            db.web_card_orders.update_one(
                {"_id": row["_id"]}, {"$set": {"payment_checked_at": now()}}
            )
            continue
    for job in (
        db.web_delivery_outbox.find(
            {"kind": "issuance.keys.prepare", "status": "pending"}
        )
        .sort("created_at", 1)
        .limit(max(1, min(limit, 100)))
    ):
        if job["payload"]["order_id"] in attempted:
            continue
        row = db.web_card_orders.find_one(
            {
                "_id": job["payload"]["order_id"],
                "payment_status": "paid",
            }
        )
        if row:
            prepare_paid_keys(state, row)


@router.post("/api/admin/issuance/orders/{key}/reconcile", response_model=OrderView)
def reconcile(key: str, payload: Reconcile, request: Request):
    state, actor = operator(request)
    db = state.db
    row = db.web_card_orders.find_one({"_id": key})
    if not row:
        raise HTTPException(404, "Unknown order")
    eligible = {
        "_id": key,
        "status": "reserved",
        "payment_status": {"$in": ["creating", "unknown"]},
        "payment_id": {"$exists": False},
    }
    if not db.web_card_orders.find_one(eligible):
        raise HTTPException(
            409, "Only ambiguous reservations without a payment can be reconciled"
        )
    payment_id = str(payload.payment_uuid)
    from .multicard import MulticardError

    try:
        # The adapter verifies the configured merchant, UUID, method and exact total.
        payment = provider(state).status(
            payment_id, row["price_tiyin"], row["payment_method"]
        )
    except MulticardError, ValueError, httpx.HTTPError:
        raise HTTPException(
            503, "Payment verification unavailable; reservation retained"
        ) from None
    if payment["status"] != "success":
        raise HTTPException(409, "Provider has not confirmed successful payment")
    paid_at = payment.get("payment_time")
    try:
        verified_time = (
            paid_at
            if isinstance(paid_at, datetime)
            else datetime.fromisoformat(paid_at.replace("Z", "+00:00"))
        )
        if verified_time.tzinfo is None or verified_time < row["created_at"]:
            raise ValueError
    except AttributeError, TypeError, ValueError:
        raise HTTPException(
            409, "Provider payment time cannot establish a payment after this order"
        ) from None

    def attach(session):
        current = db.web_card_orders.find_one(eligible, session=session)
        if not current:
            raise HTTPException(409, "Order changed during reconciliation")
        if db.web_card_orders.find_one({"payment_id": payment_id}, session=session):
            raise HTTPException(409, "Payment is already attached")
        db.web_card_orders.update_one(
            eligible,
            {
                "$set": {
                    "payment_id": payment_id,
                    "payment_status": "pending",
                    "reconciled_at": now(),
                    "reconciled_by": actor,
                    "merchant_match_reference": payload.merchant_match_reference,
                }
            },
            session=session,
        )
        db.admin_audit.insert_one(
            {
                "actor": actor,
                "action": "issuance.reconcile",
                "mode": "manual_external_merchant_match",
                "target": key,
                "payment_id": payment_id,
                "merchant_match_reference": payload.merchant_match_reference,
                "merchant_match_confirmed": True,
                "at": now(),
            },
            session=session,
        )
        return {**current, "payment_id": payment_id, "payment_status": "pending"}

    try:
        attached = transaction(db, attach)
    except DuplicateKeyError:
        raise HTTPException(409, "Payment is already attached") from None
    return order_view(settle_payment(state, attached, payment))


@router.get("/api/admin/issuance/orders", response_model=list[AdminOrder])
def admin_orders(request: Request, series_id: str):
    state, _ = operator(request)
    db = state.db
    rows = list(
        db.web_card_orders.find({"series_id": series_id}).sort("created_at", -1)
    )
    owners = {"_id": {"$in": [row["owner"] for row in rows]}}
    nicknames = {u["_id"]: u for u in db.user.find(owners, {"nickname": 1})}
    return [
        AdminOrder(
            **values,
            student=Student(
                id=str(row["owner"]),
                nickname=nicknames.get(row["owner"], {}).get("nickname", ""),
            ),
            revision=revision(card or {}, REVIEWED),
        )
        for row, (card, values) in zip(rows, status_values(state, rows), strict=True)
    ]


@router.post("/api/admin/issuance/orders/{key}/photo", response_model=OrderStatus)
def review_photo(key: str, payload: PhotoDecision, request: Request):
    """Approve or refuse the photo of a paid card. A refusal keeps the order."""
    state, actor = operator(request)
    db = state.db
    approved = payload.decision == "approve"
    if not approved and len(payload.reason) < 4:
        raise reason_required()

    def commit(session):
        row = db.web_card_orders.find_one({"_id": key}, session=session)
        if not row:
            raise HTTPException(404, "Unknown order")
        if row["status"] not in ("paid", "bought"):
            raise action_unavailable()
        card = db.physical_cards.find_one(
            {"_id": oid(row["application_id"])}, session=session
        )
        if payload.revision != revision(card or {}, REVIEWED):
            raise revision_changed()
        stamp = now()
        values = {
            "photo_status": "approved" if approved else "rejected",
            "photo_reason": None if approved else payload.reason,
            "photo_reviewed_at": stamp,
            "photo_reviewed_by": actor,
        }
        # A details change writes this order too, so it cannot slip in between.
        db.web_card_orders.update_one({"_id": key}, {"$set": values}, session=session)
        if not approved:
            tell(db, f"photo:{key}:{stamp.timestamp()}", row, "photo_rejected", session)
        return {**row, **values}

    row = transaction(db, commit)
    audit(state, actor, f"issuance.photo.{payload.decision}", key, subject=row["owner"])
    return status_view(state, row)


@router.post("/api/admin/issuance/orders/{key}/prepare", response_model=OrderView)
def prepare(key: str, payload: Prepare, request: Request):
    state, actor = operator(request)
    db = state.db

    def commit(session):
        row = db.web_card_orders.find_one({"_id": key}, session=session)
        if not row:
            raise HTTPException(404, "Unknown order")
        if row["status"] != "bought":
            raise HTTPException(409, "Only bought cards can be prepared")
        uid = payload.uid.upper()
        physical = db.physical_cards.find_one(
            {"_id": oid(row["application_id"])}, session=session
        )
        if not physical:
            raise HTTPException(404, "Unknown physical card")
        if physical.get("status") in ("rejected", "expired", "revoked"):
            raise HTTPException(409, "Physical card is terminal")
        if physical.get("uid") and physical["uid"] != uid:
            raise HTTPException(409, "Card UID is already bound")
        if row.get("pending_uid") and row["pending_uid"] != uid:
            raise HTTPException(409, "A different UID is already staged")
        db.physical_cards.update_one(
            {"_id": physical["_id"], "status": physical["status"]},
            {"$set": {"issuance_prepared_at": now()}},
            session=session,
        )
        db.web_card_orders.update_one(
            {"_id": key}, {"$set": {"pending_uid": uid}}, session=session
        )
        return {**row, "pending_uid": uid}

    try:
        row = transaction(db, commit)
    except DuplicateKeyError:
        raise HTTPException(
            409, "Card UID is already staged for another order"
        ) from None
    from . import issuance_keys

    issuance_keys.bind(state, row["application_id"], row["pending_uid"])
    db.web_card_orders.update_one(
        {"_id": key, "status": "bought", "pending_uid": row["pending_uid"]},
        {"$set": {"bound_uid": row["pending_uid"], "bound_at": now()}},
    )
    return order_view(db.web_card_orders.find_one({"_id": key}))


@router.post("/api/admin/issuance/orders/{key}/fulfillment", response_model=OrderView)
def fulfill(key: str, payload: Fulfillment, request: Request):
    state, actor = operator(request)
    return order_view(advance(state, actor, key, payload))


@router.post("/api/admin/issuance/orders/bulk", response_model=BulkResults)
def fulfill_many(payload: Bulk, request: Request):
    """The same step for many orders; one that cannot take it does not stop the rest."""
    state, actor = operator(request)
    step = Fulfillment(status=payload.status)
    results = []
    for key in dict.fromkeys(payload.order_ids):
        try:
            advance(state, actor, key, step)
            results.append(BulkResult(id=key, ok=True))
        except HTTPException as error:
            detail = error.detail
            coded = detail if isinstance(detail, dict) else {"message": detail}
            results.append(
                BulkResult(
                    id=key, ok=False, code=coded.get("code"), message=coded["message"]
                )
            )
    return BulkResults(results=results)


COLUMNS = (
    "order_id",
    "document",
    "student_id",
    "name",
    "surname",
    "nickname",
    "campus",
    "pickup_campus",
    "photo",
)


@router.post(
    "/api/admin/issuance/series/{key}/print-export",
    response_class=Response,
    responses={200: {"content": {"application/zip": {}}}},
)
def print_export(key: str, request: Request, after: str = Query("", max_length=64)):
    """Cards ready to print, with photos. `X-Next-After` continues a long series."""
    state, actor = operator(request)
    sessions.require_recent(request)
    db = state.db
    series = db.web_issuance_series.find_one({"_id": key})
    if not series:
        raise series_not_found()
    if series["details_deadline"] > now():
        raise problem(
            409, "details_still_open", "Students can still change photos and names."
        )
    found = list(
        db.web_card_orders.find(
            {
                "series_id": key,
                "_id": {"$gt": after},
                "payment_status": "paid",
                "status": {"$in": ["paid", "bought"]},
                "photo_status": "approved",
            }
        )
        .sort("_id", 1)
        .limit(EXPORT_SIZE + 1)
    )
    rows = found[:EXPORT_SIZE]
    ids = {"_id": {"$in": [oid(row["application_id"]) for row in rows]}}
    physical = {str(card["_id"]): card for card in db.physical_cards.find(ids)}
    owners = {"_id": {"$in": [row["owner"] for row in rows]}}
    digital = {c["_id"]: c for c in db.web_cards.find(owners, {"student_id": 1})}
    table = StringIO()
    writer = csv.DictWriter(table, COLUMNS)
    writer.writeheader()
    pack = BytesIO()
    numbers, unnumbered, unphotographed = {}, [], []
    for row in rows:
        card = digital.get(row["owner"])
        if not card:
            try:
                card = transaction(db, partial(printed_number, db, row["owner"]))
            except HTTPException as error:
                if error_code(error) != "student_number_missing":
                    raise
                unnumbered.append(row)
                continue
        numbers[row["owner"]] = card["student_id"]
    if unnumbered:
        raise print_refused(
            db,
            unnumbered,
            "student_number_missing",
            "No personal number for: {}. Set up their campus and wave in Cards, "
            "Setup, then download again.",
        )
    # Photos are compressed already.
    with zipfile.ZipFile(pack, "w", zipfile.ZIP_STORED) as archive:
        for row in rows:
            card = physical[row["application_id"]]
            details = card["details"]
            document = card.get("document") or row["_id"]
            name = f"photos/{document.replace(' ', '-')}.jpg"
            try:
                stream = state.s3.get_object(
                    Bucket=state.settings.s3_bucket, Key=details["photo"]
                )["Body"]
            except ClientError as error:
                if error.response["Error"]["Code"] not in ("NoSuchKey", "404"):
                    raise
                # The others are still read, so that one answer names them all.
                unphotographed.append(row)
                continue
            try:
                archive.writestr(name, stream.read())
            finally:
                stream.close()
            values = {
                **{field: details.get(field) for field in PRINTED},
                "order_id": row["_id"],
                "document": document,
                "student_id": numbers[row["owner"]],
                "pickup_campus": row["pickup_campus"],
                "photo": name,
            }
            writer.writerow({k: cell(v) for k, v in values.items()})
        archive.writestr("cards.csv", table.getvalue().encode("utf-8-sig"))
    if unphotographed:
        raise print_refused(
            db,
            unphotographed,
            "print_photo_missing",
            "The stored photo is missing for: {}. Reject the photo of the order "
            "so the student can upload it again.",
        )
    audit(state, actor, "issuance.export", key, count=len(rows))
    headers = {"Content-Disposition": f'attachment; filename="cards-{key[:8]}.zip"'}
    if len(found) > EXPORT_SIZE:
        headers["X-Next-After"] = rows[-1]["_id"]
    return Response(pack.getvalue(), media_type="application/zip", headers=headers)


def error_code(error: HTTPException):
    detail: object = error.detail
    return detail.get("code") if isinstance(detail, dict) else None


def printed_number(db, owner, session):
    """The digital card of the student, issued now if they have none: its personal
    number is printed on the physical one."""
    user = db.user.find_one({"_id": owner}, session=session) or {"_id": owner}
    try:
        return cards.issue(db, user, session)
    except HTTPException as error:
        if error_code(error) != "card_not_configured":
            raise
        raise problem(
            409,
            "student_number_missing",
            "No personal number: set up the student's campus and wave in Cards, Setup.",
        ) from None


def print_refused(db, rows, code, message):
    """A refusal that names every order it is about, so no file is silently short."""
    query = {"_id": {"$in": [row["owner"] for row in rows]}}
    names = {u["_id"]: u.get("nickname", "") for u in db.user.find(query)}
    orders = [
        {"id": row["_id"], "nickname": names.get(row["owner"], "")} for row in rows
    ]
    listed = ", ".join(f"{o['nickname']} (order {o['id'][:8]})" for o in orders)
    return HTTPException(
        409, {"code": code, "message": message.format(listed), "orders": orders}
    )


def advance(state, actor, key, payload):
    """One fulfillment step of one order, in its own transaction."""
    db = state.db

    def commit(session):
        row = db.web_card_orders.find_one({"_id": key}, session=session)
        if not row:
            raise HTTPException(404, "Unknown order")
        previous = {"bought": "paid", "printed": "bought", "delivered": "printed"}[
            payload.status
        ]
        if row["status"] != previous:
            raise HTTPException(409, "Invalid fulfillment transition")
        changed_at = now()
        physical = db.physical_cards.find_one(
            {"_id": oid(row["application_id"])}, session=session
        )
        if not physical or physical.get("status") in ("rejected", "expired", "revoked"):
            raise HTTPException(409, "Physical card is unavailable or terminal")
        db.physical_cards.update_one(
            {"_id": physical["_id"], "status": physical["status"]},
            {"$set": {"issuance_fulfillment_at": changed_at}},
            session=session,
        )
        if payload.status == "printed":
            if row.get("photo_status") != "approved":
                raise problem(
                    409, "photo_not_approved", "Review the photo of this card first."
                )
            series = db.web_issuance_series.find_one(
                {"_id": row["series_id"]}, session=session
            )
            if not series or series["details_deadline"] > now():
                raise HTTPException(
                    409, "Wait until the photo and name deadline before printing"
                )
            staged_uid = row.get("pending_uid")
            if (
                not staged_uid
                or row.get("bound_uid") != staged_uid
                or not physical
                or not physical.get("key_ref")
            ):
                raise HTTPException(
                    409,
                    "Prepare the UID and complete Vault provisioning before printing",
                )
            printed_number(db, row["owner"], session)
            if physical.get("uid") and physical["uid"] != staged_uid:
                raise HTTPException(409, "Existing provisioned UID cannot be replaced")
            if payload.uid and payload.uid.upper() != staged_uid:
                raise HTTPException(409, "Printed UID does not match prepared card")
            physical_values = {"uid": staged_uid, "printed_at": changed_at}
            if not physical.get("uid") and physical.get("status") in (
                "submitted",
                "approved",
            ):
                physical_values["status"] = "production"
            db.physical_cards.update_one(
                {"_id": physical["_id"]}, {"$set": physical_values}, session=session
            )
        values = {"status": payload.status, payload.status + "_at": changed_at}
        if payload.status == "printed":
            values["uid"] = row["pending_uid"]
        db.web_card_orders.update_one(
            {"_id": key, "status": previous}, {"$set": values}, session=session
        )
        db.admin_audit.insert_one(
            {
                "actor": actor,
                "action": "issuance." + payload.status,
                "target": key,
                "at": now(),
            },
            session=session,
        )
        if payload.status == "printed":
            tell(db, "printed:" + key, row, "printed", session)
        # Delivery never activates a credential or mutates digital-card state.
        return {**row, **values}

    return transaction(db, commit)
