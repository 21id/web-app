import re
import secrets
from datetime import UTC, datetime

from fastapi import HTTPException
from pymongo import ReturnDocument


def indexes(db):
    for col in (db.web_devices, db.web_proofs):
        col.create_index("expires", expireAfterSeconds=0)
    for name in (
        "web_logins",
        "web_handoffs",
        "web_auth_photos",
        "web_verifications",
        "web_test_tokens",
    ):
        db[name].create_index("expires_at", expireAfterSeconds=0)
    db.web_test_invites.create_index([("app_id", 1), ("subject", 1)], unique=True)
    db.web_devices.create_index("secret", unique=True)
    for key in ("number", "code"):
        db.web_campuses.create_index(key, unique=True)
    db.web_waves.create_index([("campus", 1), ("number", 1)], unique=True)
    db.web_waves.create_index([("campus", 1), ("wave", 1)], unique=True)
    for key in ("student_id", "document"):
        db.web_cards.create_index(key, unique=True)
    db.web_apps.create_index("owner")
    db.physical_cards.create_index("document", unique=True, sparse=True)
    db.physical_cards.create_index("uid", unique=True, sparse=True)
    db.physical_cards.create_index("open_subject", unique=True, sparse=True)
    db.community_drafts.create_index("expires_at", expireAfterSeconds=0)
    db.admin_audit.create_index([("target", 1), ("at", -1)])
    db.web_apps.create_index("test_client_id", unique=True, sparse=True)
    db.web_verifications.create_index("hash", unique=True)
    db.web_test_tokens.create_index("hash", unique=True)
    for field in ("nickname", "telegram_username", "campus.short_name"):
        db.user.create_index([("is_verified", 1), (field, 1)])
    db.community_membership.create_index([("user_id", 1), ("is_current", 1)])
    db.chat.create_index([("listed", 1), ("category", 1)])
    db.web_tribes.create_index([("campus", 1), ("name", 1)], unique=True)
    db.web_school_tribe_memberships.create_index("expires_at", expireAfterSeconds=0)
    db.web_community_join_link_jobs.create_index(
        [("community_id", 1), ("created_at", -1)]
    )
    from . import app_notifications, issuance

    issuance.indexes(db)
    app_notifications.indexes(db)
    db.web_card_orders.create_index([("application_id", 1), ("created_at", -1)])
    db.web_directory.create_index([("visible", 1), ("nickname_key", 1), ("_id", 1)])
    for field in ("campus", "tribe"):
        db.web_directory.create_index(
            [("visible", 1), ("stats." + field, 1), ("nickname_key", 1), ("_id", 1)]
        )


def configure(db, campus, code, wave, number):
    # Never renumber existing campuses or waves.
    existing = db.web_campuses.find_one({"_id": campus})
    if not existing:
        serial = next_number(db, "campuses", 99)
        db.web_campuses.insert_one({"_id": campus, "number": serial, "code": code})
    elif existing["code"] != code:
        raise ValueError("Campus already has a different code")
    db.web_waves.update_one(
        {"campus": campus, "wave": wave, "number": number},
        {"$setOnInsert": {"number": number}},
        upsert=True,
    )


def next_number(db, key, limit, session=None):
    counter = db.web_counters.find_one_and_update(
        {"_id": key},
        {"$inc": {"value": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
        session=session,
    )
    if counter["value"] > limit:
        raise HTTPException(409, "Number range exhausted")
    return counter["value"]


def display_document(document):
    match = re.fullmatch(r"[ASD]([A-Z]{3}) ?([0-9]{6})", document)
    return f"D{match[1]} {match[2]}" if match else document


def display_card(card):
    if card and card.get("document"):
        return {**card, "document": display_document(card["document"])}
    return card


def issue(db, user, session):
    uid = user["_id"]
    card = db.web_cards.find_one({"_id": uid}, session=session)
    if card:
        return display_card(card)
    campus = user["campus"]["short_name"]
    site = db.web_campuses.find_one({"_id": campus}, session=session)
    wave = db.web_waves.find_one(
        {"campus": campus, "wave": user.get("wave_name")}, session=session
    )
    if not site or not wave:
        raise HTTPException(409, "Campus or wave not configured")
    serial = next_number(db, f"wave:{wave['_id']}", 999, session)
    document = next_number(db, f"document:{campus}", 999999, session)
    card = {
        "_id": uid,
        "student_id": f"{site['number']:02} {wave['number']:03} {serial:03}",
        "document": f"D{site['code']} {document:06}",
        "issued_at": datetime.now(UTC).replace(microsecond=0),
        "spic": f"{secrets.randbelow(100000):05}",
    }
    db.web_cards.insert_one(card, session=session)
    return card
