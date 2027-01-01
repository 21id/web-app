import re
import secrets
from datetime import UTC, datetime

from fastapi import HTTPException
from pymongo import ReturnDocument

# School 21's parallel name for the core programme; any other parallel is an intensive.
CORE = "Core program"
# Intensives are not numbered: their students get wave 000 on the card.
NO_WAVE = {"number": 0}
# A `user` condition: everybody except staff, whose `account_type` is set.
STUDENTS = {"account_type": None}


def is_staff(user):
    return bool(user.get("account_type"))


def not_a_student():
    return HTTPException(
        403,
        {
            "code": "not_a_student",
            "message": "Staff accounts have no School 21 data or student card.",
        },
    )


def parallel_kind(value):
    if not value:
        return None
    return "core" if value == CORE else "intensive"


def parallel_query(kind):
    return CORE if kind == "core" else {"$nin": [None, "", CORE]}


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
    # One index over members.<account id>, so one account's sessions are not a scan.
    db.web_devices.create_index([("members.$**", 1)])
    db.web_confirmed.create_index("expires_at", expireAfterSeconds=0)
    db.web_confirmations.create_index("expires_at", expireAfterSeconds=0)
    db.terminal_sessions.create_index("expires", expireAfterSeconds=0)
    db.terminal_sessions.create_index("subject")
    db.web_cli_logins.create_index("subject")
    # Risk records carry no images and are kept 90 days.
    db.web_face_risk.create_index("expires_at", expireAfterSeconds=0)
    db.web_face_locks.create_index("expires_at", expireAfterSeconds=0)
    db.web_terminal_faces.create_index("expires_at", expireAfterSeconds=0)
    for key in ("number", "code"):
        db.web_campuses.create_index(key, unique=True)
    db.web_waves.create_index([("campus", 1), ("number", 1)], unique=True)
    db.web_waves.create_index([("campus", 1), ("wave", 1)], unique=True)
    for key in ("student_id", "document"):
        db.web_cards.create_index(key, unique=True)
    db.web_apps.create_index("owner")
    db.web_apps.create_index([("status", 1), ("created_at", 1)])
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
    db.chat.create_index("visibility")
    db.web_tribes.create_index([("campus", 1), ("name", 1)], unique=True)
    db.web_school_tribe_memberships.create_index("expires_at", expireAfterSeconds=0)
    db.web_community_join_link_jobs.create_index(
        [("community_id", 1), ("created_at", -1)]
    )
    from . import app_notifications, issuance

    issuance.indexes(db)
    app_notifications.indexes(db)
    db.web_card_orders.create_index([("application_id", 1), ("created_at", -1)])
    db.user.create_index(
        [("is_verified", 1), ("nickname", 1), ("_id", 1), ("search_enabled_at", 1)]
    )
    db.peer_actions.create_index([("from_user_id", 1), ("created_at", -1)])
    db.peer_actions.create_index([("status", 1), ("created_at", 1)])
    db.user_blocks.create_index(
        [("user_id", 1), ("blocked_kind", 1), ("blocked_id", 1)], unique=True
    )
    db.community_suggestions.create_index([("user_id", 1), ("created_at", -1)])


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
        raise HTTPException(
            409,
            {
                "code": "card_numbers_exhausted",
                "message": "No card numbers left. Contact support.",
            },
        )
    return counter["value"]


def display_document(document):
    match = re.fullmatch(r"[ASD]([A-Z]{3}) ?([0-9]{6})", document)
    return f"D{match[1]} {match[2]}" if match else document


def display_card(card):
    if card and card.get("document"):
        return {**card, "document": display_document(card["document"])}
    return card


def numbering(db, user, session=None):
    """The configured campus and wave of a student, each None when missing.

    Only core-programme waves are numbered; an intensive student gets `NO_WAVE`."""
    campus = (user.get("campus") or {}).get("short_name")
    if not campus or is_staff(user):
        return None, None
    site = db.web_campuses.find_one({"_id": campus}, session=session)
    if parallel_kind(user.get("parallel")) == "intensive":
        return site, NO_WAVE
    return site, db.web_waves.find_one(
        {"campus": campus, "wave": user.get("wave_name")}, session=session
    )


def issue_card(db, user):
    """Issue once in a transaction; repeated calls return the same card."""
    with db.client.start_session() as session:
        return session.with_transaction(lambda s: issue(db, user, s))


def issue(db, user, session):
    uid = user["_id"]
    card = db.web_cards.find_one({"_id": uid}, session=session)
    if card:
        return display_card(card)
    site, wave = numbering(db, user, session)
    if not site or not wave:
        raise HTTPException(
            409,
            {
                "code": "card_not_configured",
                "message": "Cards aren't set up for your campus or wave yet.",
            },
        )
    campus = site["_id"]
    if wave is NO_WAVE:
        serial = next_number(db, f"intensive:{campus}", 999999, session)
    else:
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


def public_profile(state, user):
    """What the QR on the card leads to; only the owner may see this."""
    from .public_profile import get_settings

    enabled = get_settings(state.db, user["_id"]).enabled
    origin = getattr(state.settings, "mini_public_origin", "https://21id.uz")
    url = f"{origin.rstrip('/')}/{user['nickname'].lower()}" if enabled else None
    return {"enabled": enabled, "url": url}
