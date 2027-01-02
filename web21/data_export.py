"""The signed-in student's data as JSON and photos in one ZIP.

Built on request, stored for a short time and reached by a short-lived link. Fields are
chosen one by one: nothing about another person, no secret and no face template.
"""

import json
import logging
import zipfile
from datetime import datetime, timedelta
from io import BytesIO
from uuid import uuid4

from botocore.exceptions import BotoCoreError, ClientError
from bson import ObjectId
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from pymongo.errors import OperationFailure

from . import app_files
from .account_deletion import record
from .apps import grants
from .sessions import device_filter, now, require_recent

router = APIRouter()
log = logging.getLogger(__name__)

DAILY_EXPORTS = 3
DAY = timedelta(days=1)
LINK = 600
# App files put into one export.
APP_FILES_LIMIT = 100 * 1024 * 1024


class Export(BaseModel):
    url: str
    filename: str
    size: int
    expires_at: datetime


def rows(db, collection, query, *fields):
    """Only the named fields of the matching documents."""
    projection = {"_id": 0, **{f: 1 for f in fields}}
    return list(db[collection].find(query, projection).limit(5000))


def one(db, collection, key, *fields):
    return db[collection].find_one({"_id": key}, {"_id": 0, **{f: 1 for f in fields}})


def messages(db, uid):
    """Both directions, without saying who the other student is."""
    found = []
    for name, extra in (
        ("delegated_messages", ("app_id", "values", "status")),
        ("peer_actions", ("kind", "status")),
    ):
        for row in db[name].find({"$or": [{"from_user_id": uid}, {"to_user_id": uid}]}):
            sent = row.get("from_user_id") == uid
            found.append(
                {
                    "type": name,
                    "direction": "sent" if sent else "received",
                    "created_at": row.get("created_at"),
                    # What another student wrote is theirs.
                    **{k: row.get(k) for k in extra if sent or k != "values"},
                }
            )
    return found + moderated(db, uid)


def moderated(db, uid):
    """What the student wrote, and their guesses; never who wrote to them."""
    found = []
    for row in db.moderated_messages.find({"author_id": uid}):
        fields = ["app_id", "audience", "text", "signed", "status", "reason"]
        # One reader's counts would show a block or an opt-out.
        if row["audience"]["type"] != "user":
            fields += ["recipients", "delivered"]
        found.append(
            {
                "type": "moderated_messages",
                "direction": "sent",
                "created_at": row.get("created_at"),
                **{k: row.get(k) for k in fields},
            }
        )
    found += [
        {"type": "moderated_deliveries", "direction": "received", **row}
        for row in rows(
            db,
            "moderated_deliveries",
            {"user_id": uid},
            "message_id",
            "status",
            "guesses",
            "guessed_at",
            "finished_at",
        )
    ]
    return found


def communities(db, user):
    uid = user["_id"]
    memberships = rows(
        db,
        "community_membership",
        {"user_id": uid},
        "community_id",
        "is_current",
        "joined_at",
        "left_at",
        "announcements_opt_in",
    )
    titles = {
        c["community_id"]: c.get("title")
        for c in db.chat.find(
            {
                "community_id": {
                    "$in": [m["community_id"] for m in memberships]
                    + user.get("communities", [])
                }
            },
            {"community_id": 1, "title": 1},
        )
    }
    return {
        "memberships": [
            {**m, "title": titles.get(m["community_id"])} for m in memberships
        ],
        "listed": [titles.get(c) or c for c in user.get("communities", [])],
        "managed": [
            c.get("title")
            for c in db.chat.find(
                {"$or": [{"manager_ids": uid}, {"telegram_manager_ids": uid}]},
                {"title": 1},
            )
        ],
        "warnings": rows(
            db,
            "community_warnings",
            {"telegram_id": user.get("telegram_id", 0)},
            "reason",
            "at",
            "created_at",
            "active",
        ),
        "suggestions": rows(
            db,
            "community_suggestions",
            {"user_id": uid},
            "title",
            "link",
            "description",
            "status",
            "created_at",
        ),
    }


def apps(state, uid):
    db = state.db
    owned = list(db.web_apps.find({"owner": uid}))
    ids = [a["_id"] for a in owned]
    try:
        connected = [
            {"name": g.get("client_name"), "scopes": g.get("scopes")}
            for g in grants(state.hydra, str(uid))
        ]
    except HTTPException:
        connected = None
    return {
        "connected": connected,
        "mini_app_permissions": rows(
            db, "mini_consents", {"user_id": uid}, "app_id", "scopes", "granted_at"
        ),
        "files": [
            {"app_id": r["app_id"], **app_files.file_view(r)}
            for r in db.app_files.find({"user_id": uid})
        ],
        # Without the addresses: they are data of the people invited.
        "mail_invitations": rows(
            db,
            "app_mail_invites",
            {"inviter_id": uid},
            "app_id",
            "starts_at",
            "ends_at",
            "created_at",
        ),
        "ai_use": rows(
            db,
            "ai_usage",
            {"user_id": uid},
            "app_id",
            "model",
            "input_tokens",
            "output_tokens",
            "cost_usd_micros",
            "status",
            "created_at",
        ),
        "owned": [
            {
                k: a.get(k)
                for k in (
                    "name",
                    "description",
                    "url",
                    "domain",
                    "redirect_uri",
                    "scopes",
                    "privacy_url",
                    "tos_url",
                    "status",
                    "created_at",
                )
            }
            for a in owned
        ],
        "api_keys": rows(
            db, "app_api_keys", {"app_id": {"$in": ids}}, "label", "created_at"
        ),
        "widgets": rows(db, "web_widgets", {"app_id": {"$in": ids}}, "key", "title"),
        "reports": rows(
            db, "mini_reports", {"user_id": uid}, "app_id", "reason", "created_at"
        ),
        "widget_caches": rows(
            # An app's cache may hold other people's data: only that there is one.
            db,
            "web_widget_data",
            {"user_id": uid},
            "app_id",
            "at",
        ),
    }


def history(db, uid):
    """Security history. Address and browser only where the student acted."""
    ids = [uid, str(uid)]
    found = rows(
        db,
        "security_events",
        {"subject_id": {"$in": ids}},
        "at",
        "action",
        "outcome",
        "method",
        "actor_id",
        "ip",
        "user_agent",
    )
    for row in found:
        if row.pop("actor_id", None) not in ids:
            row.pop("ip", None)
            row.pop("user_agent", None)
    return found


def attempts(db, key):
    """A pending or refused attempt may be a stranger's: its origin is left out."""
    found = rows(
        db,
        "auth_attempt",
        {"user_id": key},
        "method",
        "status",
        "created_at",
        "context",
    )
    for row in found:
        if row.get("status") != "approved":
            row.pop("context", None)
    return found


def listing(db, user):
    """What the administrators' list and invitations hold about the student."""
    nickname = user["nickname"]
    fields = ("campus", "name", "surname", "wave", "added_at", "joined_at", "check")
    try:
        return {
            "student_list": one(db, "web_roster", nickname, *fields),
            "invitations": rows(
                db, "web_invites", {"nickname": nickname}, "status", "sent_at"
            ),
        }
    except OperationFailure:
        # Without the right nothing could have been written there.
        return {}


def collect(state, user):
    db = state.db
    uid = user["_id"]
    key = str(uid)
    profile = db.web_profiles.find_one({"_id": uid}) or {}
    cards = list(db.physical_cards.find({"subject": uid}))
    return {
        **listing(db, user),
        "account": {
            k: user.get(k)
            for k in (
                "nickname",
                "account_type",
                "name",
                "surname",
                "phone_number",
                "personal_email",
                "campus",
                "wave_name",
                "parallel",
                "language",
                "telegram_id",
                "telegram_username",
                "is_verified",
                "created_at",
                "verified_at",
                "app_messages",
                "notification_send_paused_until",
                "notification_receive_paused_until",
            )
        },
        "profile": {
            k: profile.get(k)
            for k in (
                "name",
                "surname",
                "phone_number",
                "personal_email",
                "isic",
                "contacts",
                "contact_sharing",
            )
        },
        "face_id": {
            "template_stored": "face_reference" in profile,
            "note": "The biometric template is stored encrypted and is not exported.",
            "consent_at": profile.get("face_consent_at"),
            "terminals_on": "face_room_at" in profile,
        },
        "public_page": one(db, "web_public_profiles", uid, "enabled", "modules"),
        "home_page": one(db, "web_dashboards", uid, "items"),
        "digital_card": one(
            db, "web_cards", uid, "document", "student_id", "issued_at"
        ),
        "physical_cards": [
            {
                **{k: c.get(k) for k in ("card_type", "status", "document")},
                "printed_details": {
                    k: v for k, v in (c.get("details") or {}).items() if k != "photo"
                },
            }
            for c in cards
        ],
        "orders": rows(
            db,
            "web_card_orders",
            {"owner": uid},
            "status",
            "payment_status",
            "price_tiyin",
            "pickup_campus",
            "created_at",
            "paid_at",
            "delivered_at",
            "offer_version",
            "agreed_at",
        ),
        "passkeys": rows(
            db,
            "auth_passkeys",
            {"subject": key},
            "label",
            "created_at",
            "last_used_at",
            "revoked_at",
        ),
        "sessions": rows(db, "web_devices", device_filter(user), "label", "last_seen"),
        "communities": communities(db, user),
        "apps": apps(state, uid),
        "messages": messages(db, uid),
        "blocks_set": db.user_blocks.count_documents({"user_id": uid}),
        "reports_filed": rows(
            db, "peer_reports", {"reporter_id": uid}, "reason", "created_at"
        ),
        "broadcasts_received": rows(
            db,
            "broadcast_deliveries",
            {"user_id": uid},
            "broadcast_id",
            "status",
            "created_at",
        ),
        "security_history": history(db, uid),
        "consent_history": rows(
            db, "audit", {"user_id": key}, "event", "client_id", "scopes", "at"
        ),
        "sign_in_attempts": attempts(db, key),
    }


def photo_keys(db, uid):
    profile = db.web_profiles.find_one({"_id": uid}) or {}
    named = {"profile": profile.get("photo"), "card": profile.get("card_photo")}
    for number, card in enumerate(
        db.physical_cards.find({"subject": uid}, {"details": 1}), 1
    ):
        named[f"physical-card-{number}"] = (card.get("details") or {}).get("photo")
    return {name: key for name, key in named.items() if key}


def encode(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, ObjectId):
        return str(value)
    raise TypeError(type(value).__name__)


def add_app_files(state, uid, archive):
    """Files that apps keep for the student, up to a total; `data.json` lists all."""
    room = APP_FILES_LIMIT
    for row in state.db.app_files.find({"user_id": uid}).sort("size", 1):
        if row["size"] > room:
            break
        room -= row["size"]
        body = app_files.storage(state).get_object(
            Bucket=app_files.bucket(state), Key=row["key"]
        )["Body"]
        archive.writestr(f"files/{row['app_id']}/{row['path']}", body.read())


def build(state, user):
    output = BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "data.json",
            json.dumps(
                collect(state, user), default=encode, ensure_ascii=False, indent=2
            ),
        )
        for name, key in photo_keys(state.db, user["_id"]).items():
            body = state.s3.get_object(Bucket=state.settings.s3_bucket, Key=key)
            # Already compressed.
            archive.writestr(
                f"photos/{name}.jpg", body["Body"].read(), zipfile.ZIP_STORED
            )
        add_app_files(state, user["_id"], archive)
    return output.getvalue()


def unavailable():
    return HTTPException(
        503, {"code": "export_unavailable", "message": "Could not build the file."}
    )


@router.post("/api/me/export", response_model=Export)
def export(request: Request):
    user = require_recent(request)
    state = request.app.state
    uid = user["_id"]
    db = state.db
    stamp = now()
    name = str(uuid4())
    # Counted before building, so parallel requests cannot pass the limit.
    db.data_exports.insert_one({"_id": name, "user_id": uid, "created_at": stamp})
    recent = list(
        db.data_exports.find(
            {"user_id": uid, "created_at": {"$gt": stamp - DAY}}, {"created_at": 1}
        ).sort("created_at", 1)
    )
    if len(recent) > DAILY_EXPORTS:
        db.data_exports.delete_one({"_id": name})
        wait = int((recent[0]["created_at"] + DAY - stamp).total_seconds()) + 1
        raise HTTPException(
            429,
            {
                "code": "export_limit",
                "message": "You can download your data 3 times a day.",
                "retry_after": wait,
            },
            {"Retry-After": str(wait)},
        )
    key = f"exports/{name}.zip"
    filename = f"21id-{user['nickname']}-{stamp:%Y-%m-%d}.zip"
    try:
        content = build(state, user)
        # Named before the upload, so that a failure leaves nothing untracked.
        db.data_exports.update_one({"_id": name}, {"$set": {"key": key}})
        state.s3.put_object(
            Bucket=state.settings.s3_bucket,
            Key=key,
            Body=content,
            ContentType="application/zip",
            ContentDisposition=f'attachment; filename="{filename}"',
        )
        # The account may have been erased while the file was being built.
        if not db.data_exports.find_one({"_id": name}, {"_id": 1}):
            state.s3.delete_object(Bucket=state.settings.s3_bucket, Key=key)
            raise unavailable()
        url = state.s3.generate_presigned_url(
            "get_object",
            Params={"Bucket": state.settings.s3_bucket, "Key": key},
            ExpiresIn=LINK,
        )
    except BotoCoreError, ClientError:
        log.exception("Export was not built")
        db.data_exports.delete_one({"_id": name, "key": {"$exists": False}})
        raise unavailable() from None
    record(state, request, "account.data.export", uid)
    return Export(
        url=url,
        filename=filename,
        size=len(content),
        expires_at=stamp + timedelta(seconds=LINK),
    )


def cleanup(state):
    """Remove export files whose link has expired; records stay a day for the limit."""
    db = state.db
    stamp = now()
    for row in list(
        db.data_exports.find(
            {
                "key": {"$exists": True},
                "created_at": {"$lte": stamp - timedelta(seconds=LINK)},
            }
        ).limit(200)
    ):
        state.s3.delete_object(Bucket=state.settings.s3_bucket, Key=row["key"])
        db.data_exports.update_one({"_id": row["_id"]}, {"$unset": {"key": ""}})
    db.data_exports.delete_many(
        {"created_at": {"$lte": stamp - DAY}, "key": {"$exists": False}}
    )
