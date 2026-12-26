"""Restricted administrative card registry. Reviews go through /api/physical/{id}."""

import re
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request

from .administration import (
    Input,
    audit,
    day_range,
    events,
    oid,
    operator,
    photo,
    revision,
    student_search,
)
from .cards import display_document, parallel_query
from .directory import tribe_condition
from .physical import REVIEWED, actions

router = APIRouter(prefix="/api/admin")
Kind = Literal["applications", "digital", "physical"]
Status = Literal[
    "all",
    "pending",
    "submitted",
    "approved",
    "production",
    "issued",
    "active",
    "rejected",
    "revoked",
]


class RegistryRow(Input):
    id: str
    application_id: str | None = None
    user_id: str | None = None
    name: str = ""
    surname: str = ""
    nickname: str = ""
    campus: str = ""
    wave: str = ""
    card_status: str = ""
    actions: list[str] = []
    revision: str = ""
    document: str | None = None
    status: str
    payment_status: str
    order_id: str | None = None
    pickup_campus: str | None = None
    price_tiyin: int | None = None
    legacy: bool = False
    created_at: datetime | None = None
    approved_details_at: datetime | None = None
    issued_at: datetime | None = None
    activated_at: datetime | None = None
    revoked_at: datetime | None = None
    paid_at: datetime | None = None
    bought_at: datetime | None = None
    printed_at: datetime | None = None
    delivered_at: datetime | None = None


class RegistryPage(Input):
    kind: Kind
    offset: int
    limit: int
    total: int
    rows: list[RegistryRow]


def physical_pipeline(kind, match, offset, limit):
    # Paid orders and provisioned legacy cards are physical cards, not unpaid applications.
    physical = {
        "$or": [
            {"orders.payment_status": "paid"},
            {"key_ref": {"$nin": [None, ""], "$exists": True}},
        ]
    }
    return [
        {"$match": match},
        {"$addFields": {"application_id": {"$toString": "$_id"}}},
        {
            "$lookup": {
                "from": "web_card_orders",
                "localField": "application_id",
                "foreignField": "application_id",
                "as": "orders",
            }
        },
        {"$match": physical if kind == "physical" else {"$nor": [physical]}},
        {"$sort": {"approved_details_at": -1, "_id": -1}},
        {
            "$facet": {
                "total": [{"$count": "value"}],
                "rows": [{"$skip": offset}, {"$limit": limit}],
            }
        },
    ]


def present(row, kind, users, profiles):
    digital = kind == "digital"
    subject = row["_id"] if digital else row.get("subject")
    user = users.get(subject, {})
    profile = profiles.get(subject, {})
    details = row.get("details") or {}
    orders = row.get("orders", [])
    # Prefer the paid order even when a newer cancelled reservation exists.
    order = max(
        orders,
        key=lambda item: (
            item.get("payment_status") == "paid",
            str(item.get("created_at", "")),
            str(item["_id"]),
        ),
        default={},
    )
    legacy = (
        not digital
        and bool(row.get("key_ref"))
        and not any(item.get("payment_status") == "paid" for item in orders)
    )
    document = row.get("document")
    values = {
        field: row.get(field)
        for field in (
            "created_at",
            "approved_details_at",
            "issued_at",
            "activated_at",
            "revoked_at",
        )
    }
    values.update(
        {
            field: order.get(field)
            for field in ("paid_at", "bought_at", "printed_at", "delivered_at")
        }
    )
    return RegistryRow(
        id=str(row["_id"]),
        application_id=None if digital else str(row["_id"]),
        user_id=str(subject) if subject else None,
        name=details.get("name") or profile.get("name") or user.get("name", ""),
        surname=details.get("surname")
        or profile.get("surname")
        or user.get("surname", ""),
        nickname=user.get("nickname") or details.get("nickname", ""),
        campus=details.get("campus")
        or (user.get("campus") or {}).get("short_name", ""),
        wave=user.get("wave_name") or "",
        card_status="" if digital else row.get("status", "submitted"),
        actions=[] if digital else actions(row, orders),
        revision="" if digital else revision(row, REVIEWED),
        document=display_document(document) if document else None,
        status=("revoked" if row.get("revoked_at") else row.get("status", "active"))
        if digital
        else order.get("status", row.get("status", "submitted")),
        payment_status="not_applicable"
        if digital
        else order.get("payment_status", "legacy" if legacy else "unpaid"),
        order_id=str(order["_id"]) if order else None,
        pickup_campus=order.get("pickup_campus"),
        price_tiyin=order.get("price_tiyin"),
        legacy=legacy,
        **values,
    )


def presented(db, rows, kind):
    """Batch the joined students: lists never query per row."""
    key = "_id" if kind == "digital" else "subject"
    query = {"_id": {"$in": [row.get(key) for row in rows]}}
    users = {
        u["_id"]: u
        for u in db.user.find(
            query,
            {"name": 1, "surname": 1, "nickname": 1, "campus": 1, "wave_name": 1},
        )
    }
    profiles = {
        p["_id"]: p for p in db.web_profiles.find(query, {"name": 1, "surname": 1})
    }
    return [present(row, kind, users, profiles) for row in rows]


def filters(db, kind, q, status, campus, wave, parallel=None, tribe="", created=None):
    match: dict = {}
    subject = "_id" if kind == "digital" else "subject"
    users = {}
    if campus:
        users["campus.short_name"] = campus
    if wave:
        users["wave_name"] = wave
    if parallel:
        users["parallel"] = parallel_query(parallel)
    if tribe:
        users.update(tribe_condition(db, tribe))
    if created:
        match["issued_at" if kind == "digital" else "created_at"] = created
    if users:
        match[subject] = {"$in": db.user.distinct("_id", users)}
    if q.strip():
        found = db.user.distinct("_id", student_search(db, q))
        number = {"$regex": re.escape(q.strip()[:64]), "$options": "i"}
        match["$or"] = [{subject: {"$in": found}}, {"document": number}]
    if status == "all":
        return match
    if status == "pending":
        status = "submitted"
    if kind != "digital":
        match["status"] = status
    elif status in ("active", "revoked"):
        match["revoked_at"] = None if status == "active" else {"$ne": None}
    else:
        match["_id"] = {"$in": []}
    return match


@router.get("/card-registry", response_model=RegistryPage)
def registry(
    request: Request,
    kind: Kind = "applications",
    q: str = Query("", max_length=64),
    status: Status | None = None,
    campus: str = Query("", max_length=80),
    wave: str = Query("", max_length=80),
    parallel: Literal["intensive", "core"] | None = None,
    tribe: str = Query("", max_length=120),
    created_from: date | None = None,
    created_to: date | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
):
    state, actor = operator(request)
    db = state.db
    # The applications queue shows what still waits for a decision.
    status = status or ("pending" if kind == "applications" else "all")
    created = day_range(created_from, created_to)
    match = filters(db, kind, q, status, campus, wave, parallel, tribe, created)
    if kind == "digital":
        total = db.web_cards.count_documents(match)
        rows = list(
            db.web_cards.find(match)
            .sort([("issued_at", -1), ("_id", -1)])
            .skip(offset)
            .limit(limit)
        )
    else:
        result = next(
            iter(
                db.physical_cards.aggregate(
                    physical_pipeline(kind, match, offset, limit)
                )
            )
        )
        total = result["total"][0]["value"] if result["total"] else 0
        rows = result["rows"]
    page = RegistryPage(
        kind=kind,
        offset=offset,
        limit=limit,
        total=total,
        rows=presented(db, rows, kind),
    )
    audit(
        state,
        actor,
        "card_registry.read",
        "registry",
        kind=kind,
        offset=offset,
        limit=limit,
    )
    return page


class Application(RegistryRow):
    photo_url: str
    card_type: str
    technology: str
    uid: str | None
    provisioned: bool
    review_reason: str
    history: list[dict]


@router.get("/card-registry/{key}", response_model=Application)
def application(key: str, request: Request):
    """One application with its print snapshot, portrait and history."""
    state, actor = operator(request)
    db = state.db
    row = db.physical_cards.find_one({"_id": oid(key)})
    if not row:
        raise HTTPException(404, "Unknown card")
    row["orders"] = list(
        db.web_card_orders.find({"application_id": {"$in": [key, row["_id"]]}})
    )
    kind = (
        "physical"
        if row.get("key_ref")
        or any(o.get("payment_status") == "paid" for o in row["orders"])
        else "applications"
    )
    item = presented(db, [row], kind)[0]
    audit(state, actor, "card.view", key, subject=row.get("subject"))
    return Application(
        **item.model_dump(),
        photo_url=photo(state, (row.get("details") or {}).get("photo")),
        card_type=row.get("card_type", ""),
        technology=row.get("technology", ""),
        uid=row.get("uid"),
        provisioned=bool(row.get("key_ref")),
        review_reason=row.get("review_reason", ""),
        history=events(db.admin_audit.find({"target": key}).sort("at", -1))
        + events(db.audit.find({"factor_id": key}).sort("at", -1)),
    )
