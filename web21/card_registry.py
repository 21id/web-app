"""Restricted, read-only administrative card registry."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Query, Request

from .administration import Input, audit, operator
from .cards import display_document

router = APIRouter(prefix="/api/admin")
Kind = Literal["applications", "digital", "physical"]


class RegistryRow(Input):
    id: str
    application_id: str | None = None
    name: str = ""
    surname: str = ""
    nickname: str = ""
    campus: str = ""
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


def physical_pipeline(kind, offset, limit):
    # Paid orders and provisioned legacy cards are physical cards, not unpaid applications.
    physical = {
        "$or": [
            {"orders.payment_status": "paid"},
            {"key_ref": {"$nin": [None, ""], "$exists": True}},
        ]
    }
    return [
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


def present(db, row, kind):
    digital = kind == "digital"
    subject = row["_id"] if digital else row.get("subject")
    user = (
        db.user.find_one(
            {"_id": subject}, {"name": 1, "surname": 1, "nickname": 1, "campus": 1}
        )
        or {}
    )
    profile = (
        db.web_profiles.find_one({"_id": subject}, {"name": 1, "surname": 1}) or {}
    )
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
        name=details.get("name") or profile.get("name") or user.get("name", ""),
        surname=details.get("surname")
        or profile.get("surname")
        or user.get("surname", ""),
        nickname=user.get("nickname") or details.get("nickname", ""),
        campus=details.get("campus")
        or (user.get("campus") or {}).get("short_name", ""),
        document=display_document(document) if document else None,
        status=row.get("status", "active")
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


@router.get("/card-registry", response_model=RegistryPage)
def registry(
    request: Request,
    kind: Kind = "applications",
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
):
    state, actor = operator(request)
    db = state.db
    if kind == "digital":
        total = db.web_cards.count_documents({})
        rows = (
            db.web_cards.find({})
            .sort([("issued_at", -1), ("_id", -1)])
            .skip(offset)
            .limit(limit)
        )
    else:
        result = next(
            iter(db.physical_cards.aggregate(physical_pipeline(kind, offset, limit)))
        )
        total = result["total"][0]["value"] if result["total"] else 0
        rows = result["rows"]
    page = RegistryPage(
        kind=kind,
        offset=offset,
        limit=limit,
        total=total,
        rows=[present(db, row, kind) for row in rows],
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
