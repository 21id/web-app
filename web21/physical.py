"""Physical issuance is independent of the digital identity card."""

import re
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field
from pymongo.errors import DuplicateKeyError

from .administration import Input, audit, events, oid, operator, photo
from .cards import display_document, next_number
from .hardware import call
from .sessions import now

router = APIRouter(prefix="/api/physical")
TYPES = {"21ID Original": "MIFARE Ultralight C"}


def snapshot(state, uid):
    db = state.db
    user = db.user.find_one({"_id": uid, "is_verified": True}) or {}
    profile = db.web_profiles.find_one({"_id": uid}) or {}
    card = db.web_cards.find_one({"_id": uid}) or {}
    return {
        "name": profile.get("name") or user.get("name", ""),
        "surname": profile.get("surname") or user.get("surname", ""),
        "photo": profile.get("photo", ""),
        "nickname": user.get("nickname", ""),
        "student_id": card.get("student_id", ""),
        "document": display_document(card.get("document", "")),
        "campus": (user.get("campus") or {}).get("short_name", ""),
    }


def backfill_document(db, row):
    if row.get("document"):
        return row["document"]
    details = row.get("details", {})
    match = re.fullmatch(r"[ASD]([A-Z]{3}) ?([0-9]{6})", details.get("document", ""))
    if not match:
        return None
    code, serial = match.groups()
    campus = details.get("campus")
    if not campus:
        return None
    counter = f"physical:{campus}"
    # Reserve the legacy serial before publishing it, so new applications cannot reuse it.
    try:
        db.web_counters.update_one(
            {"_id": counter}, {"$max": {"value": int(serial)}}, upsert=True
        )
    except DuplicateKeyError:
        db.web_counters.update_one({"_id": counter}, {"$max": {"value": int(serial)}})
    document = f"C{code} {serial}"
    while True:
        try:
            updated = db.physical_cards.update_one(
                {"_id": row["_id"], "document": {"$exists": False}},
                {"$set": {"document": document}},
            )
            if updated.matched_count:
                return document
            current = db.physical_cards.find_one({"_id": row["_id"]})
            return current.get("document") if current else None
        except DuplicateKeyError:
            document = f"C{code} {next_number(db, counter, 999999):06}"


def preview(state, data):
    return {**data, "photo_url": photo(state, data["photo"]), "photo": ""}


@router.get("")
def cards(request: Request, admin: bool = False):
    state, actor = operator(request, required=admin)
    db = state.db
    current = snapshot(state, actor)
    rows = []
    if admin:
        audit(state, actor, "cards.list", "registry")
    for row in db.physical_cards.find({} if admin else {"subject": actor}).sort(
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
            )
        }
        item["document"] = backfill_document(db, row)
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
    data = snapshot(state, actor)
    if not all(data.values()) or version(data) != payload.version:
        raise HTTPException(
            409,
            "Complete your profile, upload a photo and review the latest card details",
        )
    if db.physical_cards.find_one({"open_subject": actor}):
        raise HTTPException(409, "An application or card already exists")
    site = db.web_campuses.find_one({"_id": data["campus"]})
    if not site:
        raise HTTPException(409, "Campus not configured")
    serial = next_number(db, f"physical:{data['campus']}", 999999)
    document = f"C{site['code']} {serial:06}"
    key = f"profiles/print/{uuid4()}.jpg"
    bucket = state.settings.s3_bucket
    stream = state.s3.get_object(Bucket=bucket, Key=data["photo"])["Body"]
    try:
        state.s3.put_object(
            Bucket=bucket, Key=key, Body=stream.read(), ContentType="image/jpeg"
        )
    finally:
        stream.close()
    try:
        result = db.physical_cards.insert_one(
            dict(
                subject=actor,
                open_subject=actor,
                details={**data, "photo": key, "document": document},
                document=document,
                approved_details_at=now(),
                card_type=payload.card_type,
                technology=TYPES[payload.card_type],
                status="submitted",
            )
        )
    except DuplicateKeyError:
        state.s3.delete_object(Bucket=bucket, Key=key)
        raise HTTPException(409, "An application already exists") from None
    audit(state, actor, "card.applied", result.inserted_id)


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
    audit(state, actor, "card.request." + action, key)
    if action == "provision" and status == "production" and not row.get("key_ref"):
        call(
            state,
            "card/issue",
            subject=str(row["subject"]),
            card_id=key,
            uid=row["uid"],
        )
        audit(state, actor, "card.provision", key)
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
    values = {"status": target, target + "_at": now()}
    update = {"$set": values}
    if target == "production":
        if not payload.uid:
            raise HTTPException(422, "Enter the seven-byte card UID")
        values["uid"] = payload.uid.upper()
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
    audit(state, actor, "card." + action, key)
