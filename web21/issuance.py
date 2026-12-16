"""Paid physical-card allocation; digital-card activation remains independent."""

import re
from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, field_validator, model_validator
from pymongo.errors import DuplicateKeyError

from . import cards
from .administration import Input, oid, operator
from .sessions import now

router = APIRouter()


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


class SeriesView(SeriesCreate):
    id: str
    reserved: int
    paid: int
    announced_at: datetime | None = None


class Checkout(Input):
    series_id: str
    application_id: str
    pickup_campus: str
    offer_version: str
    agree: Literal[True]
    method: Literal["uzum", "payme"] = "uzum"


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


def series_view(row):
    return SeriesView(
        id=row["_id"],
        **{k: row[k] for k in SeriesCreate.model_fields},
        reserved=row["reserved"],
        paid=row["paid"],
        announced_at=row.get("announced_at"),
    )


def order_view(row):
    values = {k: row.get(k) for k in OrderView.model_fields if k != "id"}
    if row["status"] not in ("printed", "delivered"):
        values["uid"] = None
    values["ready_to_print"] = bool(
        row["status"] == "bought"
        and row.get("bound_uid")
        and row.get("pending_uid") == row["bound_uid"]
    )
    values["payment_view_url"] = (
        f"https://checkout.multicard.uz/check/{row['payment_id']}"
        if row.get("payment_id") and row["payment_status"] == "paid"
        else None
    )
    return OrderView(id=row["_id"], **values)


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
                            {"preview_url": payload["preview_url"]}
                            if "preview_url" in payload
                            else {}
                        ),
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
                    if kind in ("issuance_notice", "issuance_paid")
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
    state, _ = operator(request, required=False)
    return [
        series_view(row)
        for row in state.db.web_issuance_series.find(
            {
                "announced_at": {"$ne": None},
                "details_deadline": {"$gt": now()},
                "$expr": {"$lt": [{"$add": ["$reserved", "$paid"]}, "$limit"]},
            }
        ).sort("created_at", -1)
    ]


@router.get("/api/admin/issuance/series", response_model=list[SeriesView])
def admin_series(request: Request):
    state, _ = operator(request)
    return [
        series_view(row)
        for row in state.db.web_issuance_series.find().sort("created_at", -1)
    ]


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


@router.post(
    "/api/admin/issuance/series/{key}/announce", response_model=AnnouncementView
)
def announce(key: str, request: Request):
    state, actor = operator(request)
    db = state.db

    def commit(session):
        row = db.web_issuance_series.find_one({"_id": key}, session=session)
        if not row:
            raise HTTPException(404, "Unknown series")
        if row.get("announced_at"):
            return AnnouncementView(queued=0)
        audience = {"is_verified": True, "telegram_id": {"$gt": 0}}
        if row.get("audience") == "submitted":
            applicants = db.physical_cards.distinct(
                "subject", {"status": "submitted"}, session=session
            )
            audience["_id"] = {"$in": applicants}
        recipients = {
            u["_id"] for u in db.user.find(audience, {"_id": 1}, session=session)
        }
        for subject in recipients:
            outbox(
                db,
                f"series:{key}:{subject}",
                "issuance_notice",
                {
                    "subject": subject,
                    "series_id": key,
                    "text": f"Physical card applications are open: {row['name']}",
                    "url": "https://app.21id.uz/cards",
                    "preview_url": "https://app.21id.uz/issuance-preview.png",
                },
                session,
            )
        db.web_issuance_series.update_one(
            {"_id": key},
            {"$set": {"announced_at": now(), "announced_by": actor}},
            session=session,
        )
        return AnnouncementView(queued=len(recipients))

    return transaction(db, commit)


@router.post("/api/issuance/checkout", response_model=OrderView)
def checkout(payload: Checkout, request: Request):
    state, actor = operator(request, required=False)
    client = provider(state)
    enabled = getattr(state, "issuance_payment_methods", ("uzum",))
    if payload.method not in enabled:
        raise HTTPException(422, "Payment method is not enabled")
    ofd = getattr(state, "issuance_ofd", None)
    if not ofd:
        raise HTTPException(503, "Merchant receipt configuration is unavailable")
    db = state.db
    application = oid(payload.application_id)
    key = str(uuid4())

    def reserve(session):
        existing = db.web_card_orders.find_one(
            {"active_key": str(application), "owner": actor}, session=session
        )
        if existing:
            return existing, False
        series = db.web_issuance_series.find_one(
            {"_id": payload.series_id, "announced_at": {"$ne": None}}, session=session
        )
        if not series:
            raise HTTPException(404, "Unknown series")
        if series["details_deadline"] <= now():
            raise HTTPException(409, "Photo and name deadline has passed")
        if payload.offer_version != series["offer_version"]:
            raise HTTPException(409, "Review the current offer")
        if payload.pickup_campus not in series["pickup_campuses"]:
            raise HTTPException(422, "Choose a configured pickup campus")
        campus = db.web_campuses.find_one(
            {"_id": payload.pickup_campus}, session=session
        )
        if not campus or not re.fullmatch(r"[A-Z]{3}", campus.get("code", "")):
            raise HTTPException(409, "Pickup campus code is not configured")
        physical = db.physical_cards.find_one(
            {
                "_id": application,
                "subject": actor,
                "status": {"$in": ["submitted", "approved"]},
            },
            session=session,
        )
        if not physical or not all(
            physical.get("details", {}).get(k) for k in ("name", "photo")
        ):
            raise HTTPException(
                409, "Submit and approve your physical card details first"
            )
        if not db.user.find_one({"_id": actor, "is_verified": True}, session=session):
            raise HTTPException(403, "A verified linked account is required")
        reserved = db.web_issuance_series.update_one(
            {
                "_id": series["_id"],
                "$expr": {"$lt": [{"$add": ["$reserved", "$paid"]}, "$limit"]},
            },
            {"$inc": {"reserved": 1}},
            session=session,
        )
        if not reserved.modified_count:
            raise HTTPException(409, "Series is sold out")
        row = dict(
            _id=key,
            owner=actor,
            series_id=series["_id"],
            application_id=str(application),
            active_key=str(application),
            owner_series=f"{series['_id']}:{actor}",
            status="reserved",
            payment_status="creating",
            price_tiyin=series["price_tiyin"],
            pickup_campus=payload.pickup_campus,
            pickup_campus_code=campus["code"],
            offer_url=series["offer_url"],
            offer_version=series["offer_version"],
            agreed_at=now(),
            agreed_by=actor,
            created_at=now(),
            payment_method=payload.method,
        )
        fenced = db.physical_cards.update_one(
            {
                "_id": application,
                "subject": actor,
                "status": physical["status"],
                "issuance_order_id": {"$exists": False},
            },
            {"$set": {"status": "approved", "issuance_order_id": key}},
            session=session,
        )
        if not fenced.modified_count:
            raise HTTPException(409, "Physical card changed or is already reserved")
        db.web_card_orders.insert_one(row, session=session)
        return row, True

    try:
        row, created = transaction(db, reserve)
    except DuplicateKeyError:
        raise HTTPException(
            409, "An order already exists for this application"
        ) from None
    if not created:
        return order_view(row)
    # Never retry creation after an ambiguous upstream failure: it could charge twice.
    # Reservations remain held until the provider proves payment impossible.
    from .multicard import MulticardError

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
    return order_view(db.web_card_orders.find_one({"_id": key}))


@router.get("/api/issuance/orders", response_model=list[OrderView])
def orders(request: Request):
    state, actor = operator(request, required=False)
    return [
        order_view(row)
        for row in state.db.web_card_orders.find({"owner": actor}).sort(
            "created_at", -1
        )
    ]


@router.get("/api/issuance/orders/{key}", response_model=OrderView)
def status(key: str, request: Request):
    _, row = owned(request, key)
    return order_view(row)


@router.post("/api/issuance/orders/{key}/refresh", response_model=OrderView)
def refresh(key: str, request: Request):
    state, row = owned(request, key)
    if row["payment_status"] == "paid":
        prepare_paid_keys(state, row)
        return order_view(row)
    if row["status"] == "cancelled":
        return order_view(row)
    if not row.get("payment_id"):
        raise HTTPException(409, "Payment creation is awaiting reconciliation")
    from .multicard import MulticardError

    try:
        payment = provider(state).status(
            row["payment_id"], row["price_tiyin"], row["payment_method"]
        )
    except MulticardError, ValueError:
        raise HTTPException(503, "Payment verification unavailable") from None
    return order_view(settle_payment(state, row, payment))


def settle_payment(state, row, payment):
    db = state.db
    key = row["_id"]

    def settle(session):
        current = db.web_card_orders.find_one(
            {"_id": key, "owner": row["owner"]}, session=session
        )
        if current["payment_status"] == "paid" or current["status"] == "cancelled":
            return current
        if payment["status"] != "success":
            db.web_card_orders.update_one(
                {"_id": key}, {"$set": {"payment_checked_at": now()}}, session=session
            )
            return current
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

    result = transaction(db, settle)
    if result["payment_status"] == "paid":
        prepare_paid_keys(state, result)
    return result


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
                "status": "reserved",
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


@router.get("/api/admin/issuance/orders", response_model=list[OrderView])
def admin_orders(request: Request, series_id: str):
    state, _ = operator(request)
    return [
        order_view(row)
        for row in state.db.web_card_orders.find({"series_id": series_id}).sort(
            "created_at", -1
        )
    ]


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
        # Delivery never activates a credential or mutates digital-card state.
        return {**row, **values}

    return order_view(transaction(db, commit))
