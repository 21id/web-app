"""Physical issuance is independent of the digital identity card."""

from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field
from pymongo.errors import DuplicateKeyError

from . import sessions
from .administration import (
    Input,
    audit,
    events,
    matching,
    oid,
    operator,
    photo,
    reason_required,
    revision,
    revision_changed,
)
from .cards import is_staff, not_a_student
from .hardware import call
from .photos import drop_portrait
from .sessions import now

router = APIRouter(prefix="/api/physical")
TYPES = {"21ID Original": "MIFARE Ultralight C"}
# What an administrator looks at before approving or rejecting an application.
REVIEWED = ("details", "card_type")


def snapshot(state, uid):
    db = state.db
    user = db.user.find_one({"_id": uid, "is_verified": True}) or {}
    profile = db.web_profiles.find_one({"_id": uid}) or {}
    return {
        "name": " ".join((profile.get("name") or user.get("name", "")).split()),
        "surname": " ".join(
            (profile.get("surname") or user.get("surname", "")).split()
        ),
        "photo": (profile.get("card_photo") or profile.get("photo") or "").strip(),
        "nickname": user.get("nickname", ""),
        "campus": (user.get("campus") or {}).get("short_name", ""),
    }


def preview(state, data):
    return {**data, "photo_url": photo(state, data["photo"]), "photo": ""}


@router.get("")
def cards(request: Request):
    """The caller's own applications. Administrators use the card registry."""
    state, actor = operator(request, required=False)
    db = state.db
    current = snapshot(state, actor)
    rows = []
    for row in db.physical_cards.find({"subject": actor}).sort(
        "approved_details_at", -1
    ):
        item = {
            k: row.get(k)
            for k in (
                "document",
                "card_type",
                "technology",
                "status",
                "issued_at",
                "activated_at",
                "approved_details_at",
                "revoked_at",
                "uid",
                "review_reason",
            )
        }
        item.update(
            id=str(row["_id"]),
            details=preview(state, row["details"]),
            provisioned=bool(row.get("key_ref")),
            history=events(
                db.admin_audit.find({"target": str(row["_id"])}).sort("at", -1)
            )
            + events(db.audit.find({"factor_id": str(row["_id"])}).sort("at", -1)),
        )
        rows.append(item)
    return dict(
        rows=rows,
        preview=preview(state, current),
        version=version(current),
        types=TYPES,
    )


def version(details):
    import hashlib
    import json

    return hashlib.sha256(json.dumps(details, sort_keys=True).encode()).hexdigest()


class Apply(Input):
    approve: Literal[True]
    version: str
    card_type: Literal["21ID Original"]


@router.post("")
def apply(payload: Apply, request: Request):
    state, actor = operator(request, required=False)
    db = state.db
    user = db.user.find_one({"_id": actor, "is_verified": True})
    if user and is_staff(user):
        raise not_a_student()
    data = snapshot(state, actor)
    if (
        not user
        or not all(data.get(k) for k in ("name", "photo"))
        or version(data) != payload.version
    ):
        raise HTTPException(
            409,
            "Complete your profile, upload a photo and review the latest card details",
        )
    if db.physical_cards.find_one({"open_subject": actor}):
        raise HTTPException(409, "An application or card already exists")
    key = copy_portrait(state, data["photo"])
    bucket = state.settings.s3_bucket
    try:
        result = db.physical_cards.insert_one(
            dict(
                subject=actor,
                open_subject=actor,
                details={**data, "photo": key},
                approved_details_at=now(),
                card_type=payload.card_type,
                technology=TYPES[payload.card_type],
                status="submitted",
            )
        )
    except DuplicateKeyError:
        state.s3.delete_object(Bucket=bucket, Key=key)
        raise HTTPException(409, "An application already exists") from None
    audit(state, actor, "card.applied", result.inserted_id, subject=actor)


def copy_portrait(state, source):
    key = f"profiles/print/{uuid4()}.jpg"
    bucket = state.settings.s3_bucket
    stream = state.s3.get_object(Bucket=bucket, Key=source)["Body"]
    try:
        state.s3.put_object(
            Bucket=bucket, Key=key, Body=stream.read(), ContentType="image/jpeg"
        )
    finally:
        stream.close()
    return key


@router.patch("/{key}")
def refresh_details(key: str, payload: Apply, request: Request):
    state, actor = operator(request, required=False)
    db = state.db
    row = db.physical_cards.find_one({"_id": oid(key), "subject": actor})
    if not row:
        raise HTTPException(404, "Unknown application")
    data = snapshot(state, actor)
    if (
        not db.user.find_one({"_id": actor, "is_verified": True})
        or not all(data.get(k) for k in ("name", "photo"))
        or version(data) != payload.version
    ):
        raise HTTPException(409, "Review your latest name and uploaded photo")
    if row["card_type"] != payload.card_type:
        raise HTTPException(409, "Card type cannot be changed")
    portrait = copy_portrait(state, data["photo"])
    from .issuance import transaction

    def commit(session):
        current = db.physical_cards.find_one(
            {"_id": row["_id"], "subject": actor}, session=session
        )
        if not current or current["status"] not in (
            "submitted",
            "approved",
            "production",
        ):
            raise HTTPException(409, "Card details can no longer be changed")
        orders = list(
            db.web_card_orders.find(
                {"application_id": str(row["_id"])}, session=session
            )
        )
        stamp = now()
        for order in orders:
            if order["status"] == "cancelled":
                continue
            if order.get("printed_at") or order["status"] in ("printed", "delivered"):
                raise HTTPException(409, "Card has already been printed")
            series = db.web_issuance_series.find_one(
                {"_id": order["series_id"]}, session=session
            )
            # A rejected photo has to be replaceable, or a paid order would be stuck.
            if order.get("photo_status") != "rejected" and (
                not series or series["details_deadline"] <= stamp
            ):
                raise HTTPException(409, "Photo and name deadline has passed")
            # Serialize against checkout/fulfillment transactions on this order.
            changed: dict = {"$set": {"details_updated_at": stamp}}
            changed["$set"]["photo_status"] = "pending"
            changed["$unset"] = {"photo_reason": "", "photo_reviewed_at": ""}
            db.web_card_orders.update_one(
                {"_id": order["_id"]}, changed, session=session
            )
        if current.get("printed_at"):
            raise HTTPException(409, "Card has already been printed")
        details = {**current["details"], **data, "photo": portrait}
        db.physical_cards.update_one(
            {"_id": row["_id"], "subject": actor},
            {"$set": {"details": details, "approved_details_at": stamp}},
            session=session,
        )

    try:
        transaction(db, commit)
    except Exception:
        state.s3.delete_object(Bucket=state.settings.s3_bucket, Key=portrait)
        raise
    drop_portrait(state, (row.get("details") or {}).get("photo"))
    audit(state, actor, "card.details.refreshed", key, subject=actor)


LEGACY_PROTECTED = (
    "uid",
    "key_ref",
    "settled_at",
    "paid_at",
    "paid_application",
    "payment_id",
    "settlement_id",
    "order_id",
)


def legacy_unpaid_filter():
    return {
        "status": "production",
        **{field: {"$exists": False} for field in LEGACY_PROTECTED},
    }


def legacy_unpaid_numbers(db, *, keys=None, session=None):
    """Read-only proposal; retain even ambiguous payment/order associations."""
    query = legacy_unpaid_filter()
    if keys is not None:
        query["_id"] = {"$in": [oid(key) for key in keys]}
    candidates = []
    for row in db.physical_cards.find(query, session=session):
        if db.web_card_orders.find_one(
            {"application_id": {"$in": [str(row["_id"]), row["_id"]]}},
            session=session,
        ):
            continue
        fields = [
            field for field in ("document", "student_id", "number") if field in row
        ]
        fields.extend(
            "details." + field
            for field in ("document", "student_id", "number")
            if field in row.get("details", {})
        )
        if fields:
            candidates.append({"id": str(row["_id"]), "unset": fields})
    return candidates


def unset_legacy_numbers(db, keys: list[str], *, dry_run: bool = True):
    """Explicit reviewed IDs only; never called by startup or an HTTP endpoint.

    Return eligible count in dry-run mode, modified count on explicit execution.
    Counters, records, credentials and all non-number fields remain untouched.
    """
    if dry_run:
        return len(legacy_unpaid_numbers(db, keys=keys))
    from .issuance import transaction

    def commit(session):
        count = 0
        # Recheck order association inside the same transaction as each guarded write.
        for candidate in legacy_unpaid_numbers(db, keys=keys, session=session):
            query = {**legacy_unpaid_filter(), "_id": oid(candidate["id"])}
            count += db.physical_cards.update_one(
                query,
                {"$unset": {field: "" for field in candidate["unset"]}},
                session=session,
            ).modified_count
        return count

    return transaction(db, commit)


def standing(orders):
    """Orders that still count: a cancelled, unpaid one released the card."""
    return [
        order
        for order in orders
        if order.get("status") != "cancelled" or order.get("payment_status") == "paid"
    ]


def actions(row, orders):
    """Administrator actions `transition` accepts for this card right now."""
    status = row.get("status", "submitted")
    orders = standing(orders)
    # A reserved or paid order has to be delivered or resolved before closing.
    delivered = all(order.get("status") == "delivered" for order in orders)
    own_stock = not orders and bool(row.get("uid"))
    provisioned = bool(row.get("key_ref"))
    result = []
    if status == "submitted":
        result = ["approve"] + (["reject"] if delivered else [])
    elif status == "approved" and own_stock:
        result = ["produce"]
    elif status == "production":
        if own_stock and not provisioned:
            result = ["provision"]
        elif provisioned and delivered:
            result = ["issue"]
    elif status == "issued" and provisioned and delivered:
        result = ["activate"]
    if delivered and status in ("approved", "production", "issued", "active"):
        result += ["revoke", "replace"]
    return result


class Transition(Input):
    action: Literal[
        "approve",
        "reject",
        "produce",
        "provision",
        "issue",
        "activate",
        "revoke",
        "replace",
    ]
    uid: str = Field("", pattern=r"^(?:04[0-9a-fA-F]{12})?$")
    reason: str = Field("", max_length=240)
    revision: str = Field("", max_length=64)


@router.post("/{key}")
def transition(key: str, payload: Transition, request: Request):
    state, actor = operator(request)
    collection = state.db.physical_cards
    row = collection.find_one({"_id": oid(key)})
    if not row:
        raise HTTPException(404, "Unknown card")
    status = row["status"]
    action = payload.action
    query = {"_id": row["_id"], "status": status}
    if action in ("reject", "revoke", "replace") and len(payload.reason) < 4:
        raise reason_required()
    if action in ("revoke", "replace"):
        sessions.require_recent(request)
    subject = row.get("subject")
    audit(state, actor, "card.request." + action, key, subject=subject)
    orders = standing(
        state.db.web_card_orders.find({"application_id": {"$in": [key, row["_id"]]}})
    )
    if action in ("reject", "revoke", "replace"):
        query["issuance_order_id"] = (
            row["issuance_order_id"]
            if "issuance_order_id" in row
            else {"$exists": False}
        )
        if any(order.get("status") != "delivered" for order in orders):
            raise HTTPException(409, "Deliver or resolve the reserved paid order first")
    if payload.uid and row.get("uid") and payload.uid.upper() != row["uid"].upper():
        raise HTTPException(409, "Card UID cannot be changed")
    if action in ("produce", "provision") and (orders or not row.get("uid")):
        raise HTTPException(409, "Use paid issuance to produce and provision this card")
    if action in ("issue", "activate") and any(
        order.get("status") != "delivered" for order in orders
    ):
        raise HTTPException(409, "Deliver the paid order before issuing or activating")
    if action == "provision" and status == "production" and not row.get("key_ref"):
        call(
            state,
            "card/issue",
            subject=str(row["subject"]),
            card_id=key,
            uid=row["uid"],
        )
        audit(state, actor, "card.provision", key, subject=subject)
        return
    steps = {
        ("submitted", "approve"): "approved",
        ("submitted", "reject"): "rejected",
        ("approved", "produce"): "production",
        ("production", "issue"): "issued",
        ("issued", "activate"): "active",
    }
    target = steps.get((status, action))
    if action in ("revoke", "replace") and status in (
        "approved",
        "production",
        "issued",
        "active",
    ):
        target = "revoked"
    if not target:
        raise HTTPException(409, "Invalid card status transition")
    if action in ("approve", "reject"):
        if payload.revision != revision(row, REVIEWED):
            raise revision_changed()
        query.update(matching(row, REVIEWED))
    values = {"status": target, target + "_at": now()}
    if payload.reason:
        values["review_reason"] = payload.reason
    update = {"$set": values}
    if target == "production":
        query["uid"] = row["uid"]
    if target in ("issued", "active") and not row.get("key_ref"):
        raise HTTPException(
            409, "Provision the card through the authentication service first"
        )
    if target in ("revoked", "rejected"):
        update["$unset"] = {"open_subject": ""}
    if action == "replace":
        values["replacement_requested"] = True
    try:
        if not collection.update_one(query, update).matched_count:
            raise HTTPException(409, "Card status changed")
    except DuplicateKeyError:
        raise HTTPException(409, "Card UID already registered") from None
    audit(
        state,
        actor,
        "card." + action,
        key,
        subject=subject,
        before_status=status,
        after_status=target,
        reason=payload.reason,
    )
