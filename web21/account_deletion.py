"""Deleting a 21ID account and the data given to it; the open School 21 record stays.

`INVENTORY` names every collection and what happens to a student's data in it. A new
collection must be added there, or `tests/test_account_deletion.py` fails.

After a database restore the deletions made since the backup are repeated:
`python -m web21.account_deletion ledger > ledger.json` before the restore, then
`python -m web21.account_deletion replay ledger.json` after it.
"""

import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import sys
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Literal
from uuid import UUID, uuid4

import boto3
import httpx
from bson import ObjectId
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from pymongo import MongoClient, ReturnDocument
from pymongo.errors import DuplicateKeyError, OperationFailure

from . import (
    app_files,
    app_mail,
    app_visits,
    face,
    mini_apps,
    mini_hosting,
    onboarding,
    security_events,
)
from .administration import audit, global_role, operator, problem
from .issuance import DAILY_ORDERS, LATE_PAYMENT
from .mini_state import end_mini
from .sessions import (
    current,
    forget_known,
    now,
    require_recent,
    revoke_consents,
    session,
)

router = APIRouter()
log = logging.getLogger(__name__)

WAIT = timedelta(days=7)
# A claimed job is retried after this if its worker stopped.
LEASE = timedelta(minutes=5)
BOT_WAIT = timedelta(seconds=30)
MAX_BACKOFF = 3600
# A deletion still unfinished this long after it was due needs a person.
STUCK = timedelta(days=1)
# How long a refusal or an administrator's pause follows a deleted account.
KEEP_REFUSALS = timedelta(days=180)
# The emailed code that "delete now" needs.
CODE_METHOD = "delete_account"
# Kept in the open record: copied from School 21, not given to 21ID.
# `account_type` keeps a staff record from being taken for a student's.
OPEN_FIELDS = ("nickname", "campus", "wave_name", "parallel", "account_type")
# What a locked account may still change: signing in and out, and the request itself.
ALLOWED_WHILE_LOCKED = (
    "/api/me/deletion",
    "/api/me/export",
    "/api/me/reauth",
    "/api/me/sessions",
    "/api/me/language",
    "/api/login",
    "/api/logout",
    "/api/telegram-signin/",
    "/api/email/",
    "/api/devices/",
    "/api/accounts/",
)

Action = Literal["delete", "anonymise", "replace", "keep"]


# Collections the API must work without until their rights are granted.
ROSTER = ("web_roster", "web_roster_imports", "web_invite_batches", "web_invites")


def entry(
    action: Action,
    purpose,
    source="use",
    *,
    ids=(),
    telegram=(),
    nickname=(),
    refs=(),
    parts=False,
):
    """One collection of the inventory.

    Documents matched by `ids`, `telegram` or `nickname` fields are deleted. `refs`
    are fields that name a student in a record that stays; they lose the name.
    `parts` matches ids and the nickname between colons of a text `_id`.
    """
    return dict(
        action=action,
        purpose=purpose,
        source=source,
        ids=ids,
        telegram=telegram,
        nickname=nickname,
        refs=refs,
        parts=parts,
    )


INVENTORY = {
    # The student and what they gave
    "user": entry(
        "replace",
        "Student record: School 21 data, Telegram link, language, choices",
        "School 21, student",
    ),
    "web_profiles": entry(
        "delete",
        "Name, contacts, photo, card photo, sharing, Face ID template and choices",
        "student",
        ids=("_id",),
    ),
    "web_cards": entry("delete", "Digital card numbers", ids=("_id",)),
    "web_public_profiles": entry(
        "delete", "Public page: links, portfolio", "student", ids=("_id",)
    ),
    "web_dashboards": entry("delete", "Home page layout", "student", ids=("_id",)),
    "web_welcomes": entry("delete", "First-run window state", ids=("_id",)),
    "web_verifications": entry("delete", "Card check token", ids=("_id",)),
    "web_adm": entry("delete", "Administrator mark of the legacy tools", ids=("_id",)),
    # Sign-in and sessions
    "web_devices": entry("delete", "Signed-in browsers and linked accounts"),
    "web_cli_logins": entry(
        "delete", "CLI sign-ins by computer name", ids=("subject",)
    ),
    "web_confirmations": entry(
        "delete", "Confirmations waiting for a tap in Telegram", ids=("subject",)
    ),
    "web_confirmed": entry("delete", "Given confirmations", ids=("subject",)),
    "web_face_risk": entry(
        "delete", "Face ID risk scores without images; 90 days", ids=("subject",)
    ),
    "web_face_locks": entry("delete", "Face ID lockouts; a day", parts=True),
    "web_terminal_faces": entry(
        "delete", "Face sign-in running at a screen; 2 minutes", nickname=("named",)
    ),
    "auth_session_time": entry(
        "keep", "When a hashed sign-in session began; 31 days; no identity"
    ),
    "terminal_sessions": entry(
        "delete", "Short sign-ins at 21ID screens", ids=("subject",)
    ),
    "terminal_logins": entry(
        "delete",
        "Codes a screen shows for sign-in; 20 minutes",
        ids=("subject", "claimed_by"),
    ),
    "terminals": entry("keep", "21ID screens; no student", refs=("created_by",)),
    "terminal_groups": entry("keep", "Apps of a campus or place; no identity"),
    "terminal_pairings": entry("keep", "Pairing codes of screens; ten minutes"),
    "terminal_images": entry("keep", "Pictures shown on screens; ten minutes"),
    "device_releases": entry(
        "delete",
        "Device app releases of owned apps",
        refs=("submitted_by", "reviewed_by"),
    ),
    "web_handoffs": entry("delete", "One-use sign-in handoffs", ids=("subject",)),
    "web_links": entry("delete", "Telegram link tokens", ids=("subject",)),
    "web_logins": entry(
        "delete",
        "Email codes and face challenges",
        ids=("subject",),
        nickname=("nickname",),
    ),
    "web_onboarding": entry(
        "delete", "Account creation queue", ids=("subject",), nickname=("nickname",)
    ),
    "web_telegram_signins": entry(
        "delete",
        "Portal sign-ins approved in Telegram: account, device, address, place; an hour",
        ids=("subject",),
        telegram=("telegram_id",),
        nickname=("nickname",),
    ),
    "web_signin_revocations": entry(
        "delete",
        'A "this was not me" answer waiting to be reported; deleted once reported',
        ids=("subject",),
        telegram=("telegram_id",),
    ),
    "web_proofs": entry("keep", "Used Telegram login hashes, no identity; minutes"),
    "web_known_browsers": entry(
        "delete",
        "Browsers where the student signed in: hash, label, place; 1 year",
        ids=("subject",),
    ),
    "web_room_codes": entry("delete", "Room entry codes", ids=("user",)),
    "web_face_captures": entry("keep", "Keyed hashes of photos, no identity; TTL"),
    "auth_passkeys": entry("delete", "Passkeys", "student", ids=("subject",)),
    "auth_attempt": entry(
        "delete", "Sign-in attempts with address and device", ids=("user_id",)
    ),
    "auth_challenge": entry("delete", "State of those attempts"),
    "auth_hardware_ceremonies": entry(
        "delete", "Passkey and card challenges; minutes", ids=("subject",)
    ),
    "auth_portal_bindings": entry("keep", "Hashed browser binding, no identity; TTL"),
    "auth_qr": entry(
        "delete", "Terminal sign-in codes", ids=("subject",), telegram=("telegram_id",)
    ),
    "web_auth_photos": entry("delete", "Photo links given to apps", ids=("subject",)),
    # History
    "security_events": entry(
        "anonymise",
        "Security history; address and device removed, rows expire by their TTL",
        refs=("actor_id", "subject_id"),
    ),
    "audit": entry(
        "delete",
        "Consent and sign-in audit of auth-api",
        ids=("user_id", "subject"),
        refs=("actor", "actor_id"),
    ),
    "admin_audit": entry(
        "anonymise",
        "Who administered what; reason text about the student is removed",
        refs=("actor", "subject", "target"),
    ),
    "admin_notes": entry(
        "delete", "Administrator notes", ids=("subject",), refs=("author",)
    ),
    "student_events": entry("delete", "Delivery and check events", ids=("subject",)),
    "student_cancellations": entry("delete", "Cancelled actions", ids=("subject",)),
    "student_pending_migrations": entry(
        "delete", "Telegram account moves", ids=("subject",)
    ),
    "student_sync_jobs": entry(
        "delete", "School 21 refresh jobs", ids=("user_id",), refs=("requested_by",)
    ),
    # Apps, consents, widgets
    "web_apps": entry(
        "delete",
        "Apps the student owns (unpublished); manager and reviewer marks on others",
        "student",
        refs=("reviewed_by",),
    ),
    "app_actions": entry("delete", "Actions of owned apps", refs=("reviewed_by",)),
    "app_api_keys": entry(
        "delete", "Hashed API keys of owned apps", refs=("created_by",)
    ),
    "web_widgets": entry("delete", "Widgets of owned apps", refs=("reviewed_by",)),
    "web_widget_data": entry("delete", "Widget caches", ids=("user_id",)),
    "web_test_invites": entry(
        "delete", "Tester invitations", ids=("subject",), nickname=("nickname",)
    ),
    "web_test_tokens": entry("delete", "Sandbox tokens of owned apps"),
    "web_client_usage": entry("delete", "When an app last used a token", parts=True),
    "web_disconnected": entry("delete", "Apps the student disconnected", parts=True),
    "mini_consents": entry("delete", "Mini-app permissions", ids=("user_id",)),
    "mini_launches": entry("delete", "Mini-app launches", ids=("user_id",)),
    "mini_sessions": entry("delete", "Mini-app sessions", ids=("user_id",)),
    "mini_api_logs": entry("delete", "Mini-app API calls", ids=("user_id",)),
    "app_files": entry("delete", "Files apps keep for the student", ids=("user_id",)),
    "app_file_uploads": entry("delete", "Unfinished app uploads", ids=("user_id",)),
    "app_file_apps": entry("delete", "File limits and usage of apps"),
    "app_file_retired": entry("delete", "Folders of deleted apps, kept 30 days"),
    "app_mail_invites": entry(
        "delete",
        "E-mail invitations: event, times; an outside address until 30 days after it",
        "student",
        ids=("inviter_id", "recipient_id"),
    ),
    "app_mail_queue": entry(
        "delete",
        "Invitation mails to send and their result; 30 days after the event",
        ids=("inviter_id", "recipient_id"),
    ),
    "app_mail_blocks": entry(
        "keep", "Keyed hashes of addresses that want no app mail; no identity"
    ),
    "web_roster": entry(
        "delete",
        "Students listed before they signed in: name, School 21 check; 180 days",
        "School 21, an administrator",
        nickname=("_id",),
        refs=("added_by", "no_code_by"),
    ),
    "web_roster_imports": entry(
        "delete",
        "Rows of a CSV import, the student's own among them; 30 days",
        "an administrator",
        refs=("created_by",),
    ),
    "web_invite_batches": entry(
        "keep", "Invitation batches: note and state, no student", refs=("created_by",)
    ),
    "web_invites": entry(
        "delete",
        "Invitations to 21ID: nickname, status, when sent",
        nickname=("nickname",),
    ),
    "ai_usage": entry(
        "delete",
        "AI requests: model, tokens and cost, no text; 90 days",
        ids=("user_id",),
    ),
    "ai_days": entry(
        "delete", "AI requests of the day, for the limit", ids=("user_id",)
    ),
    "ai_totals": entry("delete", "Monthly AI totals of owned apps, no student"),
    "ai_settings": entry("keep", "AI settings; no identity"),
    "security_settings": entry("keep", "Security settings; no identity"),
    "mini_reports": entry(
        "delete",
        "Reports about apps",
        "student",
        ids=("user_id",),
        refs=("resolved_by",),
    ),
    "mini_domains": entry("delete", "Domains of owned apps"),
    "mini_slugs": entry("keep", "Short names stay reserved; no identity"),
    "retired_apps": entry(
        "keep", "Removed apps until the app host confirms erasure; no identity"
    ),
    "web_app_notice_templates": entry(
        "delete", "Notice texts of owned apps", refs=("owner", "reviewed_by")
    ),
    "web_app_notice_requests": entry("keep", "Hashed request keys; TTL"),
    "web_app_notice_quotas": entry("delete", "Notice counters", parts=True),
    # Messages, broadcasts, peers
    "delegated_messages": entry(
        "delete", "Messages from apps", ids=("from_user_id", "to_user_id")
    ),
    "delegated_quotas": entry("delete", "Message counters", parts=True),
    "moderated_messages": entry(
        "delete",
        "Messages an administrator approves before delivery",
        "student",
        ids=("author_id",),
        refs=("decided_by",),
    ),
    "moderated_deliveries": entry(
        "delete", "Who got such a message, and their guesses", ids=("user_id",)
    ),
    "moderated_quotas": entry("delete", "Message counters", parts=True),
    # No account id: erased with the message that carries it.
    "message_images": entry("delete", "Pictures of app messages; 30 days", "student"),
    "app_message_stats": entry("delete", "Daily message counts of owned apps"),
    "app_visit_days": entry("delete", "Daily visit totals of owned apps, no student"),
    # No account id: the row is found by the keyed hash, see `erase_records`.
    "app_visit_students": entry(
        "delete", "Last visit per app under a keyed hash; 35 days"
    ),
    "invitation_requests": entry(
        "delete",
        "Invitations an administrator asked to resend",
        ids=("user_id",),
        nickname=("nickname",),
        refs=("requested_by",),
    ),
    "mail_messages": entry(
        "delete",
        "Invitation letters as sent; 30 days",
        ids=("user_id",),
        nickname=("nickname",),
    ),
    "web_delivery_outbox": entry(
        "delete",
        "Telegram delivery queue",
        ids=("subject", "from_user_id", "to_user_id"),
    ),
    "peer_actions": entry(
        "delete", "Pings and contact requests", ids=("from_user_id", "to_user_id")
    ),
    "peer_reports": entry(
        "anonymise",
        "Abuse reports, kept without names for moderation",
        refs=("reporter_id", "sender_id"),
    ),
    "user_blocks": entry(
        "delete",
        "Own blocks; blocks others set on the student move to the open record",
        "student",
        ids=("user_id",),
    ),
    "notification_pauses": entry(
        "delete",
        "Sending pauses",
        ids=("_id", "sender_id"),
        refs=("resolved_by",),
    ),
    "notification_request": entry(
        "delete", "Legacy notification requests", ids=("sender_id", "recipient_id")
    ),
    "broadcasts": entry("keep", "Announcements to students", refs=("created_by",)),
    "broadcast_images": entry("keep", "Pictures of announcements"),
    "broadcast_deliveries": entry("delete", "Who got what", ids=("user_id",)),
    "broadcast_dismissals": entry("delete", "Dismissed notices", ids=("user_id",)),
    "broadcast_tests": entry("delete", "Test sends", ids=("user_id",)),
    # Communities
    "chat": entry(
        "anonymise", "Communities: manager lists; an owner must transfer first"
    ),
    "community_drafts": entry("delete", "Communities being created", ids=("owner_id",)),
    "community_attach": entry("delete", "Group connection codes", ids=("user_id",)),
    "community_membership": entry(
        "delete", "Memberships", ids=("user_id",), telegram=("telegram_id",)
    ),
    "community_membership_event": entry(
        "delete", "Join and leave events", ids=("user_id",), telegram=("telegram_id",)
    ),
    "community_id_post": entry(
        "delete", "ID cards posted in groups; the bot removes them", ids=("user_id",)
    ),
    "community_id_refresh": entry("delete", "ID card update queue", ids=("_id",)),
    "community_announcement": entry(
        "keep", "Announcements of communities", refs=("actor_id",)
    ),
    "community_announcement_delivery": entry(
        "delete", "Announcement delivery", ids=("user_id",)
    ),
    "community_captcha": entry("delete", "Join checks", telegram=("telegram_id",)),
    "community_warnings": entry("delete", "Group warnings", telegram=("telegram_id",)),
    "community_moderation": entry(
        "anonymise",
        "Moderation actions; names and reason removed",
        refs=("user_id", "telegram_id", "actor_id"),
    ),
    "community_suggestions": entry(
        "delete",
        "Suggested communities",
        "student",
        ids=("user_id",),
        refs=("reviewed_by",),
    ),
    "web_community_groups": entry(
        "keep", "Groups of communities", refs=("created_by",)
    ),
    "web_community_join_links": entry(
        "anonymise", "Join links and who used them", refs=("actor_id",)
    ),
    "web_community_join_link_jobs": entry(
        "anonymise", "Join link queue", refs=("actor_id",)
    ),
    "web_community_join_requests": entry(
        "delete", "Join requests", telegram=("telegram_id",)
    ),
    "mass_invite": entry("anonymise", "Invite lists with nicknames"),
    # Card orders and payments
    "web_card_orders": entry(
        "anonymise",
        "Orders and payments: amounts, dates and payment ids stay without the owner",
        refs=(
            "owner",
            "agreed_by",
            "cancelled_by",
            "photo_reviewed_by",
            "reconciled_by",
        ),
    ),
    "physical_cards": entry(
        "anonymise",
        "Card serial stays revoked; printed details and photo removed",
        "student, School 21",
        refs=("subject",),
    ),
    "web_issuance_series": entry(
        "keep", "Card series", refs=("created_by", "announced_by")
    ),
    # Open or technical data
    "web_tribes": entry("keep", "Tribe lists from School 21", "School 21"),
    "web_school_tribe_memberships": entry(
        "delete", "Cached tribe of a student", "School 21", ids=("_id",)
    ),
    "web_campuses": entry("keep", "Campus codes"),
    "web_waves": entry("keep", "Wave numbers"),
    "web_counters": entry("keep", "Card counters"),
    "migrations": entry("keep", "Schema versions"),
    # This module and the export
    "account_deletions": entry(
        "keep",
        "The request; when done only dates, source and a hash of the old record id,"
        " and the id itself until app mail is erased",
    ),
    "erased_apps": entry(
        "keep", "Ids of erased apps, so a restore erases only those; no identity"
    ),
    "data_exports": entry("delete", "Export files and daily limit", ids=("user_id",)),
}


async def indexes(db):
    db.account_deletions.create_index("subject", unique=True, sparse=True)
    db.account_deletions.create_index([("status", 1), ("scheduled_for", 1)])
    db.data_exports.create_index([("user_id", 1), ("created_at", -1)])


def subject_hash(subject):
    return hashlib.sha256(str(subject).encode()).hexdigest()


# --- Blocking cases -----------------------------------------------------------


def blocker(code, items=(), until=None):
    return {
        "code": code,
        "names": [i["name"] for i in items],
        "items": list(items),
        **({"until": until.isoformat()} if until else {}),
    }


def nicknames(db, ids):
    return [
        u["nickname"]
        for u in db.user.find(
            {"_id": {"$in": ids}, "is_verified": True}, {"nickname": 1}
        )
    ]


def app_item(db, app):
    offered = nicknames(db, [app["handover"]]) if app.get("handover") else []
    return {
        "id": app["_id"],
        "name": app.get("name") or "",
        "hosted": (app.get("mini") or {}).get("source") == "hosted",
        "managers": nicknames(db, app.get("manager_ids", [])),
        "offered_to": offered[0] if offered else None,
    }


def blockers(state, user):
    """What the student must do first, each with the names it concerns."""
    db = state.db
    uid = user["_id"]
    found = []
    if db.web_card_orders.find_one(
        {
            "owner": uid,
            "$or": [
                {"status": {"$nin": ["delivered", "cancelled"]}},
                {"needs_refund": True},
            ],
        },
        {"_id": 1},
    ):
        found.append(blocker("card_order_open"))
    elif late := list(
        db.web_card_orders.find(
            {
                "owner": uid,
                "status": "cancelled",
                "payment_id": {"$ne": None},
                "cancelled_at": {"$gt": now() - LATE_PAYMENT},
            },
            {"cancelled_at": 1},
        )
    ):
        ends = max(o["cancelled_at"] for o in late).replace(tzinfo=UTC) + LATE_PAYMENT
        found.append(blocker("card_order_late_payment", until=ends))
    if owned := list(db.chat.find({"owner_id": uid}, {"community_id": 1, "title": 1})):
        items = [
            {"id": c.get("community_id", ""), "name": c.get("title") or ""}
            for c in owned
        ]
        found.append(blocker("community_owner", items))
    if published := list(db.web_apps.find({"owner": uid, "status": "approved"})):
        found.append(blocker("app_published", [app_item(db, app) for app in published]))
    if global_role(state, uid):
        found.append(blocker("global_admin"))
    return found


class Item(BaseModel):
    id: str
    name: str
    hosted: bool = False
    managers: list[str] = []
    offered_to: str | None = None


class Blocker(BaseModel):
    items: list[Item] = []
    code: Literal[
        "card_order_open",
        "card_order_late_payment",
        "community_owner",
        "app_published",
        "global_admin",
    ]
    names: list[str]
    # When a late payment can no longer arrive.
    until: datetime | None = None


class Deletion(BaseModel):
    state: Literal["none", "scheduled", "running"]
    requested_at: datetime | None = None
    scheduled_for: datetime | None = None
    nickname: str
    blockers: list[Blocker] = []


def view(state, user, job=None):
    job = job or state.db.account_deletions.find_one({"subject": user["_id"]})
    return Deletion(
        state=job["status"] if job else "none",
        requested_at=job and job["requested_at"],
        scheduled_for=job and job["scheduled_for"],
        nickname=user["nickname"],
        blockers=[] if job else blockers(state, user),
    )


# --- Request and cancel -------------------------------------------------------

NOTICES = {
    "scheduled": {
        "en": (
            "21ID: account deletion scheduled",
            "Deletion of your 21ID account is scheduled for {date}. To cancel it, sign in to 21ID before then. If you did not ask for this, sign in, cancel it and contact support.",
        ),
        "ru": (
            "21ID: запланировано удаление аккаунта",
            "Удаление вашего аккаунта 21ID запланировано на {date}. Чтобы отменить, войдите в 21ID до этого срока. Если вы этого не просили, войдите, отмените удаление и напишите в поддержку.",
        ),
        "uz": (
            "21ID: akkauntni o‘chirish rejalashtirildi",
            "21ID akkauntingizni o‘chirish {date} sanasiga rejalashtirildi. Bekor qilish uchun shu muddatgacha 21ID’ga kiring. Agar buni so‘ramagan bo‘lsangiz, kiring, bekor qiling va yordamga yozing.",
        ),
        "uz_new": (
            "21ID: akkauntni öçiriş rejalaştirildi",
            "21ID akkauntiñizni öçiriş {date} sanasiga rejalaştirildi. Bekor qiliş uçun şu muddatgaça 21ID’ga kiriñ. Agar buni söramagan bölsañiz, kiriñ, bekor qiliñ va yordamga yoziñ.",
        ),
        "tg": (
            "21ID: нест кардани ҳисоб ба нақша гирифта шуд",
            "Нест кардани ҳисоби 21ID-и шумо ба {date} таъин шуд. Барои бекор кардан то он вақт ба 21ID ворид шавед. Агар шумо инро нахоста бошед, ворид шавед, бекор кунед ва ба дастгирӣ нависед.",
        ),
    },
    "done": {
        "en": (
            "21ID: account deleted",
            "Your 21ID account has been deleted. Your School 21 record stays. You can register again at any time.",
        ),
        "ru": (
            "21ID: аккаунт удалён",
            "Ваш аккаунт 21ID удалён. Запись School 21 остаётся. Зарегистрироваться снова можно в любое время.",
        ),
        "uz": (
            "21ID: akkaunt o‘chirildi",
            "21ID akkauntingiz o‘chirildi. School 21 yozuvingiz saqlanadi. Istalgan vaqtda qayta ro‘yxatdan o‘tishingiz mumkin.",
        ),
        "uz_new": (
            "21ID: akkaunt öçirildi",
            "21ID akkauntiñiz öçirildi. School 21 yozuviñiz saqlanadi. Istalgan vaqtda qayta röyxatdan ötişiñiz mumkin.",
        ),
        "tg": (
            "21ID: ҳисоб нест шуд",
            "Ҳисоби 21ID-и шумо нест шуд. Сабти School 21 боқӣ мемонад. Шумо метавонед ҳар вақт аз нав сабти ном кунед.",
        ),
    },
    "handover": {
        "en": (
            "21ID: you now own an app",
            "You are now the owner of {name}. Its API keys were revoked and its client secret no longer works: create new ones in 21ID.",
        ),
        "ru": (
            "21ID: теперь приложение ваше",
            "Вы стали владельцем приложения {name}. Его API-ключи отозваны, а секрет клиента больше не действует: создайте новые в 21ID.",
        ),
        "uz": (
            "21ID: ilova endi sizniki",
            "Siz {name} ilovasining egasi bo‘ldingiz. Uning API kalitlari bekor qilindi va mijoz siri endi ishlamaydi: 21ID’da yangilarini yarating.",
        ),
        "uz_new": (
            "21ID: ilova endi sizniki",
            "Siz {name} ilovasiniñ egasi böldiñiz. Uniñ API kalitlari bekor qilindi va mijoz siri endi işlamaydi: 21ID’da yañilarini yaratiñ.",
        ),
        "tg": (
            "21ID: барнома акнун аз они шумост",
            "Шумо соҳиби барномаи {name} шудед. Калидҳои API-и он бекор шуданд ва сирри муштарӣ дигар кор намекунад: дар 21ID навашро созед.",
        ),
    },
    "stuck": {
        "en": (
            "21ID: account deletions are stuck",
            "{count} deletion tasks are more than a day late. Open the deletion requests in 21ID administration; the operator can run the `stuck` command.",
        ),
        "ru": (
            "21ID: удаление аккаунтов застряло",
            "Задач удаления, просроченных больше чем на день: {count}. Откройте запросы на удаление в администрировании 21ID; оператор может выполнить команду `stuck`.",
        ),
        "uz": (
            "21ID: akkauntlarni o‘chirish to‘xtab qoldi",
            "Bir kundan ko‘p kechikkan o‘chirish vazifalari: {count}. 21ID boshqaruvida o‘chirish so‘rovlarini oching; operator `stuck` buyrug‘ini ishga tushirishi mumkin.",
        ),
        "uz_new": (
            "21ID: akkauntlarni öçiriş töxtab qoldi",
            "Bir kundan köp keçikkan öçiriş vazifalari: {count}. 21ID boşqaruvida öçiriş sörovlarini oçiñ; operator `stuck` buyruğini işga tuşirişi mumkin.",
        ),
        "tg": (
            "21ID: нест кардани ҳисобҳо боз мондааст",
            "Вазифаҳои несткунӣ, ки зиёда аз як рӯз дер мондаанд: {count}. Дархостҳои несткуниро дар идоракунии 21ID кушоед; оператор метавонад фармони `stuck`-ро иҷро кунад.",
        ),
    },
}


def alert_admins(state, count):
    """Mail every global administrator, at most once a day."""
    if not state.redis.set("alert:deletions:stuck", "1", nx=True, ex=86400):
        return
    ids = getattr(state.settings, "global_admin_ids", "").replace(" ", "").split(",")
    for admin in state.db.user.find(
        {"_id": {"$in": [ObjectId(i) for i in ids if ObjectId.is_valid(i)]}},
        {"nickname": 1, "language": 1},
    ):
        notify(state, admin["nickname"], admin.get("language"), "stuck", count=count)


def notify(state, nickname, language, kind, **values):
    """Mail the school address, a second channel besides the session."""
    if getattr(state, "synthetic_demo", False) or not getattr(
        state.settings, "smtp_host", ""
    ):
        return
    subject, body = NOTICES[kind].get(language or "en", NOTICES[kind]["en"])
    try:
        onboarding.deliver(state.settings, nickname, subject, body.format(**values))
    except HTTPException:
        log.warning("A deletion notice was not sent")


def revoke_access(state, uid):
    """End OAuth logins and every consent, and with them the apps' tokens."""
    response = state.hydra.delete(
        "/admin/oauth2/auth/sessions/login", params={"subject": str(uid)}
    )
    if not response.is_success and response.status_code != 404:
        response.raise_for_status()
    revoke_consents(state, uid)


def lock_account(state, user):
    """Refuse the account to apps and terminals at once; the portal stays for cancel."""
    db = state.db
    uid = user["_id"]
    db.user.update_one({"_id": uid}, {"$set": {"deletion_locked_at": now()}})
    try:
        revoke_access(state, uid)
    except httpx.HTTPError:
        log.warning("OAuth sessions were not ended", exc_info=True)
        db.user.update_one({"_id": uid}, {"$unset": {"deletion_locked_at": ""}})
        raise problem(
            502, "sessions_not_ended", "Could not end all sessions. Try again."
        ) from None
    db.web_handoffs.delete_many({"subject": uid})
    db.web_links.delete_many({"subject": uid})
    db.web_room_codes.delete_many({"user": uid})
    db.terminal_sessions.delete_many({"subject": uid})
    db.web_auth_photos.delete_many({"subject": uid})
    end_mini(db, user_id=uid)
    db.auth_qr.update_many(
        {"subject": str(uid), "state": "approved"}, {"$set": {"state": "denied"}}
    )


def request_deletion(
    state, user, *, source, actor=None, immediately=False, session_id=None
):
    db = state.db
    uid = user["_id"]
    if found := blockers(state, user):
        raise HTTPException(
            409,
            {
                "code": "deletion_blocked",
                "message": "Finish the listed steps, then delete the account.",
                "blockers": found,
            },
        )
    stamp = now()
    job = {
        "_id": str(uuid4()),
        "subject": uid,
        "nickname": user["nickname"],
        "telegram_id": user.get("telegram_id"),
        "language": user.get("language"),
        "status": "running" if immediately else "scheduled",
        "source": source,
        "requested_by": actor or uid,
        "requested_at": stamp,
        # The portal session that asked, for `undo_since`.
        "session": session_id,
        "scheduled_for": stamp if immediately else stamp + WAIT,
        "next_attempt_at": stamp,
        "attempts": 0,
        "steps": [],
    }
    try:
        db.account_deletions.insert_one(job)
    except DuplicateKeyError:
        raise problem(
            409, "deletion_already_requested", "Deletion is already scheduled."
        ) from None
    try:
        lock_account(state, user)
    except HTTPException:
        db.account_deletions.delete_one({"_id": job["_id"]})
        raise
    # A template is biometric data: it does not wait with the rest.
    face.revoke(db, user)
    notify(
        state,
        user["nickname"],
        user.get("language"),
        "scheduled",
        date=f"{job['scheduled_for']:%Y-%m-%d %H:%M} UTC",
    )
    return job


def cancel_deletion(state, uid):
    db = state.db
    if not db.account_deletions.delete_one(
        {"subject": uid, "status": "scheduled", "source": {"$ne": "restore"}}
    ).deleted_count:
        if db.account_deletions.find_one({"subject": uid}, {"_id": 1}):
            raise problem(409, "deletion_in_progress", "Deletion has started already.")
        raise problem(404, "deletion_not_requested", "There is no deletion request.")
    db.user.update_one({"_id": uid}, {"$unset": {"deletion_locked_at": ""}})


def undo_since(state, uid, since, session=None) -> list[str]:
    """Take back what was asked for since `since`, after a "this was not me".

    Returns what was cancelled ("deletion", "handover") and what is too late to
    cancel ("deletion_started", "handover_accepted"). Safe to repeat.
    With `session`, only what that portal session asked for.
    """
    db = state.db
    done = []
    mine = {} if session is None else {"session": session}
    offered = {} if session is None else {"handover_session": session}
    accepted = {} if session is None else {"handover_offered_by": session}
    recent = {"requested_at": {"$gte": since}, **mine}
    if db.account_deletions.delete_one(
        {"subject": uid, "status": "scheduled", "source": "student", **recent}
    ).deleted_count:
        db.user.update_one({"_id": uid}, {"$unset": {"deletion_locked_at": ""}})
        done.append("deletion")
    elif db.account_deletions.find_one(
        {
            "$or": [
                {"subject": uid, "status": "running", **recent},
                # A finished one keeps no session: it is reported either way.
                {
                    "subject_hash": subject_hash(uid),
                    "requested_at": {"$gte": since},
                },
            ],
        },
        {"_id": 1},
    ):
        done.append("deletion_started")
    if db.web_apps.update_many(
        {
            "owner": uid,
            "handover": {"$exists": True},
            "handover_at": {"$gte": since},
            **offered,
        },
        {"$unset": {"handover": "", "handover_at": "", "handover_session": ""}},
    ).modified_count:
        done.append("handover")
    if db.web_apps.find_one(
        {"handover_from": uid, "handover_offered_at": {"$gte": since}, **accepted},
        {"_id": 1},
    ):
        done.append("handover_accepted")
    return done


class Confirm(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    confirm: str = Field(max_length=32)
    immediately: bool = False
    # From POST /api/me/deletion/code; needed only to delete at once.
    code_id: str = Field("", max_length=36)
    code: str = Field("", max_length=6)


class CodeSent(BaseModel):
    id: str
    demo_code: str | None = None


def check_delete_code(request, user, payload):
    """Deleting beyond recall needs more than a signed-in session."""
    if not (payload.code_id and payload.code):
        raise problem(422, "delete_code_required", "Enter the code from your email.")
    try:
        given = onboarding.Code(id=payload.code_id, code=payload.code)
    except ValueError:
        raise problem(
            422, "delete_code_required", "Enter the code from your email."
        ) from None
    logins = request.app.state.db.web_logins
    mine = {**onboarding.match(request, given.id), "method": CODE_METHOD}
    row = logins.find_one(mine, {"subject": 1})
    if row and row["subject"] != user["_id"]:
        raise problem(422, "delete_code_required", "Request a new code.")
    onboarding.check_code(request, given, CODE_METHOD)
    if not logins.delete_one(mine).deleted_count:
        raise problem(422, "delete_code_required", "Request a new code.")


def confirmed(user, value):
    if value.lower() != user["nickname"].lower():
        raise problem(422, "confirmation_mismatch", "Type the nickname exactly.")


def record(state, request, action, uid):
    security_events.write(
        state.db,
        action=action,
        actor_id=uid,
        subject_id=uid,
        request=request,
    )


@router.get("/api/me/deletion", response_model=Deletion)
def status(request: Request):
    return view(request.app.state, current(request)[2])


@router.post(
    "/api/me/deletion/code", response_model=CodeSent, response_model_exclude_none=True
)
def send_delete_code(request: Request, response: Response):
    user = require_recent(request)
    return onboarding.send_code(
        request, response, user["nickname"], CODE_METHOD, subject=user["_id"]
    )


@router.post("/api/me/deletion", status_code=201, response_model=Deletion)
def create(payload: Confirm, request: Request, background: BackgroundTasks):
    user = require_recent(request)
    confirmed(user, payload.confirm)
    state = request.app.state
    if payload.immediately:
        check_delete_code(request, user, payload)
    record(state, request, "account.deletion.request", user["_id"])
    job = request_deletion(
        state,
        user,
        source="student",
        immediately=payload.immediately,
        session_id=request.state.device_id,
    )
    result = view(state, user, job)
    if payload.immediately:
        background.add_task(run_job, state, job["_id"])
    return result


@router.delete("/api/me/deletion", status_code=204)
def cancel(request: Request):
    user = current(request)[2]
    state = request.app.state
    cancel_deletion(state, user["_id"])
    record(state, request, "account.deletion.cancel", user["_id"])


class Offer(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    manager: str = Field(pattern=r"^[a-zA-Z]{1,8}$")


class Offered(BaseModel):
    id: str
    name: str
    owner: str


class Offers(BaseModel):
    items: list[Offered]


def published_app(db, key, uid):
    app = db.web_apps.find_one({"_id": key, "owner": uid, "status": "approved"})
    if not app:
        raise problem(404, "app_not_found", "Application not found.")
    return app


@router.post("/api/me/deletion/apps/{key}/withdraw", status_code=204)
def withdraw(key: str, payload: Confirm, request: Request):
    """The owner removes a published app, without an administrator."""
    user = require_recent(request)
    state = request.app.state
    app = published_app(state.db, key, user["_id"])
    if payload.confirm.casefold() != (app.get("name") or "").strip().casefold():
        raise problem(422, "confirmation_mismatch", "Type the app name exactly.")
    audit(state, user["_id"], "app.withdraw", key, subject=user["_id"])
    try:
        retire_app(state, app)
        if row := state.db.retired_apps.find_one({"_id": key}):
            erase_hosted(state, row)
    except httpx.HTTPError:
        raise problem(
            502, "withdraw_failed", "Could not withdraw the app. Try again."
        ) from None


@router.post("/api/me/deletion/apps/{key}/handover", status_code=204)
def offer(key: str, payload: Offer, request: Request):
    """Offer the app to one of its managers, who has to accept."""
    user = require_recent(request)
    state = request.app.state
    app = published_app(state.db, key, user["_id"])
    manager = state.db.user.find_one(
        {
            "nickname": payload.manager.lower(),
            "is_verified": True,
            "deletion_locked_at": None,
        }
    )
    if not manager or manager["_id"] not in app.get("manager_ids", []):
        raise problem(422, "not_a_manager", "Choose a manager of this app.")
    state.db.web_apps.update_one(
        {"_id": key},
        {
            "$set": {
                "handover": manager["_id"],
                "handover_at": now(),
                "handover_session": request.state.device_id,
            }
        },
    )
    audit(state, user["_id"], "app.handover.offer", key, subject=manager["_id"])


@router.get("/api/me/app-handovers", response_model=Offers)
def offers(request: Request):
    uid = current(request)[2]["_id"]
    db = request.app.state.db
    return Offers(
        items=[
            Offered(
                id=app["_id"],
                name=app.get("name") or "",
                owner="".join(nicknames(db, [app["owner"]])),
            )
            for app in db.web_apps.find({"handover": uid, "manager_ids": uid})
        ]
    )


def end_credentials(state, app):
    """The old owner knows the secret and the keys: none of them may keep working."""
    db = state.db
    key = app["_id"]
    db.app_api_keys.update_many(
        {"app_id": key, "revoked_at": None}, {"$set": {"revoked_at": now()}}
    )
    db.web_test_tokens.delete_one({"_id": key})
    if app.get("client_type") != "confidential":
        return
    for client in (app.get("client_id"), app.get("test_client_id")):
        if client:
            response = state.hydra.patch(
                "/admin/clients/" + client,
                json=[
                    {
                        "op": "add",
                        "path": "/client_secret",
                        "value": secrets.token_urlsafe(32),
                    }
                ],
            )
            if response.status_code != 404:
                response.raise_for_status()
    db.web_apps.update_one({"_id": key}, {"$set": {"secret_rotation_required": True}})


@router.post("/api/me/app-handovers/{key}/accept", status_code=204)
def accept(key: str, request: Request):
    user = require_recent(request)
    state = request.app.state
    uid = user["_id"]
    offer = {"_id": key, "handover": uid, "manager_ids": uid}
    if app := state.db.web_apps.find_one(offer):
        # First, so that a failure leaves the offer to accept again.
        try:
            end_credentials(state, app)
        except httpx.HTTPError:
            raise problem(
                502, "handover_failed", "Could not take over the app. Try again."
            ) from None
    before = state.db.web_apps.find_one_and_update(
        offer,
        {
            "$set": {
                "owner": uid,
                # For `undo_since`: who offered it and when.
                "handover_from": app and app["owner"],
                "handover_offered_at": app and app.get("handover_at"),
                "handover_offered_by": app and app.get("handover_session"),
            },
            "$unset": {"handover": "", "handover_at": "", "handover_session": ""},
            "$pull": {"manager_ids": uid},
        },
    )
    if not before:
        raise problem(404, "handover_not_found", "This offer no longer exists.")
    for name in ("web_app_notice_templates", "web_test_invites"):
        state.db[name].update_many({"app_id": key}, {"$set": {"owner": uid}})
    notify(
        state,
        user["nickname"],
        user.get("language"),
        "handover",
        name=before.get("name", ""),
    )
    audit(state, uid, "app.handover.accept", key, subject=before["owner"])


@router.post("/api/me/deletion/communities/{key}/release", status_code=204)
def release(key: str, request: Request):
    """Stop owning a community; its Telegram owner can connect it again."""
    user = require_recent(request)
    state = request.app.state
    if not state.db.chat.update_one(
        {"community_id": key, "owner_id": user["_id"]}, {"$set": {"owner_id": None}}
    ).matched_count:
        raise problem(404, "community_not_found", "Community not found.")
    audit(state, user["_id"], "community.release", key, subject=user["_id"])


async def lock(request: Request, call_next):
    """A locked account changes nothing but its session and the deletion request."""
    path = request.url.path
    if (
        request.method not in ("GET", "HEAD", "OPTIONS")
        and not path.startswith(ALLOWED_WHILE_LOCKED)
        and await asyncio.to_thread(locked, request)
    ):
        message = "Your account is scheduled for deletion."
        return JSONResponse(
            {
                "code": "account_deletion_pending",
                "message": message,
                "detail": message,
            },
            status_code=423,
        )
    return await call_next(request)


def locked(request):
    device = session(request)
    if not device or not ObjectId.is_valid(device.get("main", "")):
        return False
    return bool(
        request.app.state.db.user.find_one(
            {"_id": ObjectId(device["main"]), "deletion_locked_at": {"$ne": None}},
            {"_id": 1},
        )
    )


# --- Erasure ------------------------------------------------------------------


class Waiting(Exception):
    """Another service has its part to do first."""


class Target:
    """Every name a student's data is stored under."""

    def __init__(self, job):
        self.uid = job["subject"]
        self.ids = [self.uid, str(self.uid)]
        self.nickname = job["nickname"]
        self.telegram = [job["telegram_id"]] if job.get("telegram_id") else []
        # Stands in for the student in records that stay.
        self.tombstone = job["tombstone"]

    def values(self, spec):
        return (
            [(f, self.ids) for f in spec["ids"]]
            + [(f, self.telegram) for f in spec["telegram"] if self.telegram]
            + [(f, [self.nickname]) for f in spec["nickname"]]
        )

    def part(self):
        # The id anywhere; the nickname only where a key names a recipient, since
        # a short word can equal another part of a key.
        uid, nickname = re.escape(str(self.uid)), re.escape(self.nickname)
        return {"_id": {"$regex": f"(^|:){uid}(:|$)|:r:{nickname}$"}}


def scrub_roster(db, target):
    """The student's own name in the list of students and in what was written about it."""
    nickname = target.nickname
    imports = db.web_roster_imports.distinct("_id", {"rows.nickname": nickname})
    db.web_roster_imports.update_many({}, {"$pull": {"rows": {"nickname": nickname}}})
    db.admin_audit.update_many(
        {"$or": [{"nickname": nickname}, {"target": {"$in": imports}}]},
        {"$unset": {"nickname": "", "reason": ""}},
    )
    db.security_events.update_many(
        {"$or": [{"meta.nickname": nickname}, {"meta.target": {"$in": imports}}]},
        {"$unset": {"meta.nickname": "", "meta.reason": ""}},
    )


def owned_apps(db, target):
    return list(db.web_apps.find({"owner": target.uid}))


def month_after(moment):
    """The start of the next month: a date that does not say when this happened."""
    return datetime(
        moment.year + moment.month // 12, moment.month % 12 + 1, 1, tzinfo=UTC
    )


def carried(db, user, uid):
    """Sanctions and daily limits that deleting must not reset."""
    until = month_after(now() + KEEP_REFUSALS)
    values, pause = {}, None
    for field in (
        "notification_send_paused_until",
        "notification_receive_paused_until",
    ):
        if (end := user.get(field)) and end.replace(tzinfo=UTC) > now():
            values[field] = min(end.replace(tzinfo=UTC), until)
    row = db.notification_pauses.find_one(
        {"$or": [{"_id": uid}, {"sender_id": uid}], "resolved_by": None}
    )
    end = row and row.get("until")
    if row and (not end or end.replace(tzinfo=UTC) > now()):
        pause = {
            "until": min(end.replace(tzinfo=UTC), until) if end else until,
            # Removed by `expire_refusals` once it ends.
            "carried": True,
        }
    recent = db.web_card_orders.count_documents(
        {"owner": uid, "created_at": {"$gt": now() - timedelta(days=1)}}
    )
    if recent:
        day = (now() + timedelta(days=2)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        values["carried_orders"] = {"count": min(recent, DAILY_ORDERS), "until": day}
    return values, pause, until


def remember(state, job, target):
    """Note what later steps need once the account's records are gone."""
    db = state.db
    user = db.user.find_one({"_id": target.uid}) or {}
    profile = db.web_profiles.find_one({"_id": target.uid}) or {}
    record, choices = refusals(user, profile)
    limits, pause, until = carried(db, user, target.uid)
    record.update(limits)
    if record or choices or pause:
        record["refusals_until"] = until
    kept = {
        "pause": pause,
        "alias": "deleted_" + secrets.token_hex(6),
        "open": {
            **{k: user[k] for k in OPEN_FIELDS if k in user},
            "nickname": target.nickname,
            "is_verified": False,
            "communities": [],
            **record,
        },
        "choices": choices,
        # Independent of every other id, and of the time.
        "new_id": ObjectId(os.urandom(12)),
        "hosted": [
            app["_id"]
            for app in owned_apps(db, target)
            if (app.get("mini") or {}).get("source") == "hosted"
        ],
        "posts": [
            {"chat_id": p["chat_id"], "message_id": p["message_id"]}
            for p in db.community_id_post.find({"user_id": target.uid})
        ],
    }
    job.update(kept)
    db.account_deletions.update_one({"_id": job["_id"]}, {"$set": kept})


def end_access(state, job, target):
    """Sessions, consents and the OAuth clients of the apps that will be deleted."""
    state.db.user.update_one(
        {"_id": target.uid}, {"$set": {"deletion_locked_at": now()}}
    )
    revoke_access(state, target.uid)


def file_keys(db, target):
    profile = db.web_profiles.find_one({"_id": target.uid}) or {}
    keys = [profile.get("photo"), profile.get("card_photo")]
    for card in db.physical_cards.find({"subject": target.uid}, {"details": 1}):
        keys.append((card.get("details") or {}).get("photo"))
    keys += [row.get("key") for row in db.data_exports.find({"user_id": target.uid})]
    return [key for key in keys if key]


# The one prefix the cleanup may touch: print portraits, and nothing else under it.
PRINT_KEY = re.compile(r"profiles/print/[A-Za-z0-9._-]+\.jpg")
# Far longer than any upload takes to be recorded.
ORPHAN_AGE = timedelta(days=7)
# Above this share of the old portraits, a mistake is likelier than leftovers.
ORPHAN_SHARE = 0.2


class TooMany(Exception):
    def __init__(self, found):
        super().__init__(found)
        self.found = found


def referenced_portraits(db):
    """Every print portrait named anywhere in the database, also inside a URL.

    All collections, including ones this code does not know, and every field.
    """
    found = set()

    def walk(value):
        if isinstance(value, str):
            found.update(PRINT_KEY.findall(value))
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    for name in db.list_collection_names():
        if not name.startswith("system."):
            for row in db[name].find():
                walk(row)
    return found


def orphan_photos(state, *, apply=False, confirm=None):
    """(unreferenced old print portraits, keys deleted); deletes only with `apply`."""
    bucket = state.settings.s3_bucket
    cutoff = now() - ORPHAN_AGE
    # Listed before the records are read, so a new record is never missed.
    old = [
        item["Key"]
        for page in state.s3.get_paginator("list_objects_v2").paginate(
            Bucket=bucket, Prefix="profiles/print/"
        )
        for item in page.get("Contents", [])
        if item["LastModified"] <= cutoff and PRINT_KEY.fullmatch(item["Key"])
    ]
    orphans = sorted(set(old) - referenced_portraits(state.db))
    deleted = []
    if apply and orphans:
        if len(orphans) > ORPHAN_SHARE * len(old) and confirm != len(orphans):
            raise TooMany(len(orphans))
        for key in orphans:
            # Checked again for each key, right before it goes.
            if PRINT_KEY.fullmatch(key) and key not in referenced_portraits(state.db):
                state.s3.delete_object(Bucket=bucket, Key=key)
                deleted.append(key)
    return orphans, deleted


def erase_files(state, job, target):
    app_files.erase_user(state, target.ids)
    # Deleting an object that is already gone succeeds, so a retry is safe.
    for key in file_keys(state.db, target):
        state.s3.delete_object(Bucket=state.settings.s3_bucket, Key=key)


APP_DATA = (
    "app_actions",
    "device_releases",
    "app_api_keys",
    "web_widgets",
    "web_widget_data",
    "mini_consents",
    "mini_launches",
    "mini_sessions",
    "mini_api_logs",
    "mini_domains",
    "mini_reports",
    "web_test_invites",
    "web_app_notice_templates",
    "moderated_messages",
    "message_images",
    "app_message_stats",
    "app_visit_days",
    "app_visit_students",
    "ai_usage",
    "ai_totals",
    "ai_days",
)


def forget_messages(db, query):
    """Moderated messages with the deliveries that only point at them."""
    keys = [row["_id"] for row in db.moderated_messages.find(query, {"_id": 1})]
    db.moderated_deliveries.delete_many({"message_id": {"$in": keys}})
    db.message_images.delete_many({"_id": {"$in": keys}})
    db.moderated_messages.delete_many({"_id": {"$in": keys}})


def retire_app(state, app):
    """Remove an app and everything it holds here; its short name stays reserved."""
    db = state.db
    key = app["_id"]
    for client in (app.get("client_id"), app.get("test_client_id")):
        if client:
            response = state.hydra.delete("/admin/clients/" + client)
            if response.status_code != 404:
                response.raise_for_status()
    if app.get("icon"):
        state.s3.delete_object(Bucket=state.settings.s3_bucket, Key=app["icon"])
    if app.get("status") == "suspended":
        # Open reports stay for moderation, with nobody and no text in them.
        for report in db.mini_reports.find({"app_id": key, "open": True}, {"_id": 1}):
            db.mini_reports.update_one(
                {"_id": report["_id"]},
                {"$set": {"user_id": ObjectId(os.urandom(12)), "reason": ""}},
            )
    forget_messages(db, {"app_id": key})
    app_files.retire(db, key)
    for name in APP_DATA:
        if name == "mini_reports" and app.get("status") == "suspended":
            db[name].delete_many({"app_id": key, "open": {"$ne": True}})
            continue
        db[name].delete_many({"app_id": key})
    db.web_test_tokens.delete_one({"_id": key})
    db.user_blocks.delete_many({"blocked_kind": "app", "blocked_id": key})
    if (app.get("mini") or {}).get("source") == "hosted":
        # Kept until the app host confirms: see `erase_hosted`.
        db.retired_apps.update_one(
            {"_id": key},
            {"$setOnInsert": {"retired_at": now(), "next_attempt_at": now()}},
            upsert=True,
        )
    # Missing rights on app mail hold up nothing: `erase_late_mail` returns to it.
    late = {} if app_mail.erase(db, {"app_id": key}) else {"mail_pending": True}
    db.erased_apps.update_one({"_id": key}, {"$set": {"_id": key, **late}}, upsert=True)
    db.web_apps.delete_one({"_id": key})
    if app.get("mini"):
        # The host stops serving it now, not at its next poll.
        mini_apps.notify_host(state)


def is_uuid(value):
    try:
        UUID(value)
    except ValueError:
        return False
    return True


def erase_hosted(state, row):
    """Ask the app host to erase a removed app; the row goes only once it has."""
    db = state.db
    try:
        mini_hosting.ask(state, "DELETE", row["_id"])
    except HTTPException as error:
        attempts = row.get("attempts", 0) + 1
        delay = min(2 ** min(attempts, 12) * 30, MAX_BACKOFF)
        # The host answers 404 to an id that is not a UUID: repeating cannot help.
        # For a UUID, 404 means a host without this route yet, which is retried.
        manual = error.status_code == 404 and not is_uuid(row["_id"])
        db.retired_apps.update_one(
            {"_id": row["_id"]},
            {
                "$set": {
                    "attempts": attempts,
                    "manual": manual,
                    "next_attempt_at": now() + timedelta(seconds=delay),
                }
            },
        )
        if manual:
            log.error("The app host refused to erase %s", row["_id"])
        return False
    db.retired_apps.delete_one({"_id": row["_id"]})
    return True


def erase_apps(state, target):
    db = state.db
    for app in owned_apps(db, target):
        retire_app(state, app)
    db.web_apps.update_many({"handover": target.uid}, {"$unset": {"handover": ""}})
    db.web_apps.update_many(
        {"handover_from": target.uid},
        {
            "$unset": {
                "handover_from": "",
                "handover_offered_at": "",
                "handover_offered_by": "",
            }
        },
    )
    db.web_apps.update_many(
        {"manager_ids": {"$in": target.ids}},
        {"$pull": {"manager_ids": {"$in": target.ids}}},
    )


# Records that stay and may name the student anywhere inside them.
SCRUBBED = (
    "admin_audit",
    "web_community_join_links",
    "web_community_join_link_jobs",
)


def scrub(value, target, alias, field=""):
    """The value with every name of the student replaced, never removed.

    An empty rule list means everyone and a shorter list of uses frees one. A
    nickname or Telegram id is replaced only in a field that holds them: either can
    equal an ordinary word or number.
    """
    if isinstance(value, dict):
        return {k: scrub(v, target, alias, k) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v, target, alias, field) for v in value]
    if value == target.uid:
        return target.tombstone
    if value == str(target.uid):
        return str(target.tombstone)
    if value == target.nickname and "nickname" in field:
        return alias
    if "telegram" in field and value in target.telegram:
        return 0
    return value


def scrub_names(db, job, target):
    alias = job["alias"]
    for name in SCRUBBED:
        for row in db[name].find():
            clean = scrub(row, target, alias)
            if clean != row:
                db[name].replace_one({"_id": row["_id"]}, clean)
    mine = {"$in": target.ids}
    for field in ("meta.target", "meta.manager"):
        db.security_events.update_many(
            {field: mine}, {"$set": {field: str(target.tombstone)}}
        )


def erase_notes(db, job, target):
    """Free text written about the student: notes on orders and cards."""
    order_ids = [
        row["_id"] for row in db.web_card_orders.find({"owner": target.uid}, {"_id": 1})
    ]
    order_ids += [
        str(row["_id"])
        for row in db.physical_cards.find({"subject": target.uid}, {"_id": 1})
    ]
    db.admin_audit.update_many(
        {"target": {"$in": order_ids}}, {"$unset": {"reason": ""}}
    )
    db.web_card_orders.update_many(
        {"owner": target.uid},
        {"$unset": {"photo_reason": "", "cancel_reason": "", "refund_note": ""}},
    )
    db.physical_cards.update_many(
        {"subject": target.uid}, {"$unset": {"review_reason": "", "reason": ""}}
    )
    db.admin_audit.update_many(
        {
            "action": {"$regex": "deletion"},
            "target": {"$in": [*target.ids, job["_id"]]},
        },
        {"$unset": {"reason": ""}},
    )


def mail_of(uid):
    return {"$or": [{"inviter_id": uid}, {"recipient_id": uid}]}


def erase_late_mail(db):
    """App mail of finished deletions that the role did not let us erase then."""
    for row in list(
        db.account_deletions.find(
            {"status": "done", "mail_pending": {"$exists": True}}, {"mail_pending": 1}
        ).limit(200)
    ):
        if not app_mail.erase(db, mail_of(row["mail_pending"])):
            return
        db.account_deletions.update_one(
            {"_id": row["_id"]}, {"$unset": {"mail_pending": ""}}
        )
    for row in list(db.erased_apps.find({"mail_pending": True}).limit(200)):
        if not app_mail.erase(db, {"app_id": row["_id"]}):
            return
        db.erased_apps.update_one({"_id": row["_id"]}, {"$unset": {"mail_pending": ""}})


def erase_records(state, job, target):
    db = state.db
    uid = target.uid
    anonymous = target.tombstone
    challenges = [
        a.get("login_challenge")
        for a in db.auth_attempt.find(
            {"user_id": {"$in": target.ids}}, {"login_challenge": 1}
        )
    ]
    db.auth_challenge.delete_many({"_id": {"$in": challenges}})
    erase_apps(state, target)
    erase_notes(db, job, target)
    # A card to everyone stays for its readers, without who wrote it.
    db.moderated_messages.update_many(
        {
            "audience.type": "all",
            "audience.value": {"$ne": "test"},
            "author_id": {"$in": target.ids},
        },
        {"$unset": {"author_id": "", "author_nickname": ""}},
    )
    sent = db.delegated_messages.find(
        {
            "$or": [
                {"from_user_id": {"$in": target.ids}},
                {"to_user_id": {"$in": target.ids}},
            ],
            "image": {"$exists": True},
        },
        {"_id": 1},
    )
    db.message_images.delete_many({"_id": {"$in": [row["_id"] for row in sent]}})
    # Written by the student, or to them alone.
    forget_messages(
        db,
        {
            "$or": [
                {"author_id": {"$in": target.ids}},
                {"audience.type": "user", "audience.value": target.nickname},
            ]
        },
    )

    # Records that stay lose what identifies the student before their names go.
    mine = {"$in": target.ids}
    # Staff accounts name the administrator who made them.
    db.user.update_many({"created_by": mine}, {"$set": {"created_by": anonymous}})
    db.security_events.update_many(
        {"$or": [{"actor_id": mine}, {"subject_id": mine}]},
        {"$unset": {"ip": "", "user_agent": "", "device_id": "", "request_id": ""}},
    )
    db.admin_audit.update_many(
        {"$or": [{"subject": mine}, {"target": mine}]}, {"$unset": {"reason": ""}}
    )
    db.peer_reports.update_many(
        {"$or": [{"reporter_id": mine}, {"sender_id": mine}]},
        {"$unset": {"reason": ""}},
    )
    db.community_moderation.update_many(
        {"$or": [{"user_id": mine}, {"telegram_id": {"$in": target.telegram}}]},
        {"$unset": {"reason": ""}},
    )
    db.web_card_orders.update_many(
        {"owner": uid},
        {"$unset": {"active_key": "", "owner_series": "", "pending_uid": ""}},
    )
    db.physical_cards.update_many(
        {"subject": uid},
        {"$set": {"status": "revoked", "details": {}}, "$unset": {"open_subject": ""}},
    )

    if not app_mail.erase(db, mail_of(uid)):
        job["mail_pending"] = uid
        db.account_deletions.update_one(
            {"_id": job["_id"]}, {"$set": {"mail_pending": uid}}
        )
    for name, spec in INVENTORY.items():
        if name in ("app_mail_invites", "app_mail_queue"):
            continue
        try:
            if name == "web_roster_imports":
                scrub_roster(db, target)
            if match := [{f: {"$in": v}} for f, v in target.values(spec)]:
                db[name].delete_many({"$or": match})
            if spec["parts"]:
                db[name].delete_many(target.part())
            for field in spec["refs"]:
                values = target.telegram if field == "telegram_id" else target.ids
                if values:
                    db[name].update_many(
                        {field: {"$in": values}},
                        {
                            "$set": {
                                field: None if field == "telegram_id" else anonymous
                            }
                        },
                    )
        except OperationFailure as error:
            # Without the right nothing could have been written there either.
            if name not in ROSTER or error.code != app_mail.UNAUTHORIZED:
                raise
            log.error("No right on %s; nothing of the student was erased there", name)

    staff = ("manager_ids", "telegram_manager_ids", "telegram_restrict_ids")
    for field in staff:
        db.chat.update_many({field: mine}, {"$pull": {field: mine}})
    for invite in db.mass_invite.find(
        {
            "$or": [
                {"nicknames": target.nickname},
                {f"used_by.{target.nickname}": {"$exists": True}},
            ]
        }
    ):
        db.mass_invite.update_one(
            {"_id": invite["_id"]},
            {
                "$pull": {"nicknames": target.nickname},
                "$unset": {f"used_by.{target.nickname}": ""},
            },
        )
    if target.telegram:
        db.mass_invite.update_many(
            {"created_by": {"$in": target.telegram}}, {"$set": {"created_by": 0}}
        )
    member = "members." + str(uid)
    db.web_devices.update_many({member: {"$exists": True}}, {"$unset": {member: ""}})
    db.web_devices.delete_many({"members": {}})
    forget_known(db, uid)
    db.app_visit_students.delete_many(
        {"student": app_visits.pseudonym(state.settings, uid)}
    )
    # Last: it replaces the ids that the queries above search for.
    scrub_names(db, job, target)


def redis_patterns(target):
    """Which keys name this student by account or Telegram id."""
    # Limits counted by nickname stay until they expire, or deleting would reset them.
    keys = [re.escape(str(target.uid))]
    keys += [rf"(^|:){value}(:|$)" for value in target.telegram]
    return re.compile("|".join(keys))


def erase_redis(state, job, target):
    redis = state.redis
    names = redis_patterns(target)
    inside = [str(target.uid).encode()]
    for raw in redis.scan_iter(count=500):
        key = raw.decode(errors="replace") if isinstance(raw, bytes) else raw
        if names.search(key):
            redis.delete(raw)
            continue
        kind = redis.type(raw)
        if kind in (b"string", "string"):
            value = redis.get(raw) or b""
            if isinstance(value, str):
                value = value.encode()
            if any(mark in value for mark in inside):
                redis.delete(raw)
        elif kind in (b"stream", "stream"):
            # Sign-in requests waiting for the bot.
            old = [
                entry_id
                for entry_id, fields in redis.xrange(raw)
                if any(mark in str(fields).encode() for mark in inside)
            ]
            if old:
                redis.xdel(raw, *old)


def refusals(user, profile):
    """What the student switched off, so that a return does not switch it on."""
    record, choices = {}, {}
    if user.get("app_messages", user.get("app_invites_opt_in")) is False:
        record = {"app_messages": False, "app_invites_opt_in": False}
    if profile.get(face.ROOM_CHOICE) == "off":
        choices[face.ROOM_CHOICE] = "off"
    # Telegram is shown to students unless switched off.
    if (profile.get("contact_sharing") or {}).get("telegram") == "nobody":
        choices["contact_sharing"] = {"telegram": "nobody"}
    return record, choices


def replace_record(state, job, target):
    """Swap the account for a plain School 21 record under a new id."""
    db = state.db
    if pause := job.get("pause"):
        db.notification_pauses.update_one(
            {"_id": job["new_id"]},
            {
                "$set": {
                    "sender_id": job["new_id"],
                    "resolved_at": None,
                    "resolved_by": None,
                    **pause,
                }
            },
            upsert=True,
        )
    db.user.delete_one({"_id": target.uid})
    db.user.update_one(
        {"nickname": target.nickname},
        {"$setOnInsert": {"_id": job["new_id"], **job["open"]}},
        upsert=True,
    )
    if job["choices"]:
        db.web_profiles.update_one(
            {"_id": job["new_id"]}, {"$set": job["choices"]}, upsert=True
        )
    # Other students' blocks and School 21 tribe lists follow the student.
    member = {"members": target.uid}
    db.web_tribes.update_many(member, {"$addToSet": {"members": job["new_id"]}})
    db.web_tribes.update_many(member, {"$pull": member})
    db.user_blocks.update_many(
        {"blocked_id": target.uid}, {"$set": {"blocked_id": job["new_id"]}}
    )


def wait_for_bot(state, job, target):
    """The bot removes what it posted in Telegram and sets `bot` to `done`.

    Last, so that a stopped bot delays only Telegram.
    """
    if job.get("bot") == "done" or not (job.get("telegram_id") or job["posts"]):
        return
    state.db.account_deletions.update_one(
        {"_id": job["_id"]}, {"$set": {"bot": "waiting"}}
    )
    raise Waiting


def wait_for_host(state, job, target):
    """Unfinished until the app host has erased the student's hosted apps."""
    left = [
        row
        for row in state.db.retired_apps.find({"_id": {"$in": job["hosted"]}})
        if row.get("manual") or not erase_hosted(state, row)
    ]
    if left:
        # A refused one stays until the operator erases it and removes the row.
        state.db.account_deletions.update_one(
            {"_id": job["_id"]}, {"$set": {"error_code": "host_erasure_pending"}}
        )
        raise Waiting


def carry_quotas(db, job, target):
    old, new = str(target.uid), str(job["new_id"])
    for counters, suffix in (
        (db.delegated_quotas, ":s:"),
        (db.moderated_quotas, ":"),
    ):
        for row in list(counters.find({"_id": {"$regex": f"{suffix}{old}$"}})):
            key = row["_id"].removesuffix(old) + new
            counters.replace_one({"_id": key}, {**row, "_id": key}, upsert=True)


def erase_data(state, job, target):
    carry_quotas(state.db, job, target)
    # `web_profiles` names the files, so it goes only after them.
    erase_files(state, job, target)
    erase_records(state, job, target)


STEPS = (
    ("remember", remember),
    ("access", end_access),
    ("data", erase_data),
    ("redis", erase_redis),
    ("account", replace_record),
    ("host", wait_for_host),
    ("bot", wait_for_bot),
)


def run_job(state, job_id):
    """Run one claimed or due request to the end; safe to repeat and interrupt."""
    jobs = state.db.account_deletions
    stamp = now()
    job = jobs.find_one_and_update(
        {
            "_id": job_id,
            "status": {"$in": ["scheduled", "running"]},
            "scheduled_for": {"$lte": stamp},
            "next_attempt_at": {"$lte": stamp},
        },
        {"$set": {"status": "running", "next_attempt_at": stamp + LEASE}},
        return_document=ReturnDocument.AFTER,
    )
    if not job:
        return
    try:
        user = state.db.user.find_one({"_id": job["subject"]})
        if user and job["source"] == "restore" and "access" not in job["steps"]:
            spare_apps(state.db, job)
            if blockers(state, user):
                log.error("A restore cannot repeat a deletion: see request %s", job_id)
                alert_admins(state, 1)
                jobs.update_one(
                    {"_id": job_id},
                    {
                        "$set": {
                            "error_code": "restore_blocked",
                            "next_attempt_at": stamp + timedelta(days=1),
                        }
                    },
                )
                return
        elif user and "access" not in job["steps"]:
            # Something may have changed during the wait, for example an ownership.
            if blockers(state, user):
                jobs.update_one(
                    {"_id": job_id},
                    {
                        "$set": {
                            "status": "scheduled",
                            "error_code": "deletion_blocked",
                            "next_attempt_at": stamp + timedelta(days=1),
                        }
                    },
                )
                return
        if user and user.get("telegram_id"):
            job["telegram_id"] = user["telegram_id"]
        job.setdefault("tombstone", ObjectId(os.urandom(12)))
        jobs.update_one(
            {"_id": job_id},
            {
                "$set": {
                    "tombstone": job["tombstone"],
                    "telegram_id": job.get("telegram_id"),
                }
            },
        )
        target = Target(job)
        for name, step in STEPS:
            if name not in job["steps"]:
                step(state, job, target)
                jobs.update_one({"_id": job_id}, {"$addToSet": {"steps": name}})
    except Waiting:
        jobs.update_one(
            {"_id": job_id}, {"$set": {"next_attempt_at": now() + BOT_WAIT}}
        )
        return
    except Exception as error:
        log.exception("Account deletion failed")
        delay = min(2 ** min(job["attempts"], 12) * 30, MAX_BACKOFF)
        jobs.update_one(
            {"_id": job_id},
            {
                "$inc": {"attempts": 1},
                "$set": {
                    "error_code": type(error).__name__,
                    "next_attempt_at": now() + timedelta(seconds=delay),
                },
            },
        )
        return
    # One write replaces everything about the person with the proof that it is done.
    jobs.replace_one(
        {"_id": job_id},
        {
            "status": "done",
            "source": job["source"],
            "requested_at": job["requested_at"],
            "completed_at": now(),
            "subject_hash": subject_hash(job["subject"]),
            # Only until the mail is erased too.
            **({"mail_pending": job["mail_pending"]} if "mail_pending" in job else {}),
        },
    )
    if job["source"] != "restore":
        notify(state, job["nickname"], job.get("language"), "done")


def stuck(db):
    """Requests that should have finished more than a day ago."""
    return list(
        db.account_deletions.find(
            {"status": {"$ne": "done"}, "scheduled_for": {"$lt": now() - STUCK}},
            {"status": 1, "steps": 1, "error_code": 1, "bot": 1, "scheduled_for": 1},
        )
    )


def unerased(db):
    """Removed apps the host should have erased by now, or refuses to."""
    return list(
        db.retired_apps.find(
            {"$or": [{"manual": True}, {"retired_at": {"$lt": now() - STUCK}}]}
        )
    )


def expire_refusals(db):
    """Forget what followed a deleted account once its time is over."""
    db.notification_pauses.delete_many({"carried": True, "until": {"$lte": now()}})
    for user in list(
        db.user.find({"refusals_until": {"$lte": now()}}, {"verified_at": 1}).limit(200)
    ):
        fields = {"refusals_until": "", "carried_orders": ""}
        # After a return the choices are the student's own.
        if "verified_at" not in user:
            fields |= {"app_messages": "", "app_invites_opt_in": ""}
            choices = {face.ROOM_CHOICE: "", "contact_sharing": ""}
            db.web_profiles.update_one({"_id": user["_id"]}, {"$unset": choices})
            profile = db.web_profiles.find_one({"_id": user["_id"]})
            if profile and set(profile) == {"_id"}:
                db.web_profiles.delete_one({"_id": user["_id"]})
        db.user.update_one({"_id": user["_id"]}, {"$unset": fields})


def run_due(state):
    stamp = now()
    expire_refusals(state.db)
    erase_late_mail(state.db)
    for job in list(
        state.db.account_deletions.find(
            {
                "status": {"$in": ["scheduled", "running"]},
                "scheduled_for": {"$lte": stamp},
                "next_attempt_at": {"$lte": stamp},
            },
            {"_id": 1},
        ).limit(20)
    ):
        run_job(state, job["_id"])
    for app in list(state.db.web_apps.find({"erase_again": True}).limit(20)):
        try:
            retire_app(state, app)
        except httpx.HTTPError:
            log.warning("A restored app was not erased yet", exc_info=True)
    for row in list(
        state.db.retired_apps.find(
            {"manual": {"$ne": True}, "next_attempt_at": {"$lte": now()}}
        ).limit(20)
    ):
        erase_hosted(state, row)
    refused, late = unerased(state.db), stuck(state.db)
    if refused:
        log.error("%d apps are not erased on the app host", len(refused))
    if late:
        log.error("%d account deletions are stuck: see the operations notes", len(late))
    if refused or late:
        alert_admins(state, len(refused) + len(late))


async def deletion_loop(state, stopped):
    from . import data_export  # it imports this module

    while not stopped.is_set():
        try:
            await asyncio.wait_for(stopped.wait(), timeout=30)
        except TimeoutError:
            try:
                await asyncio.to_thread(run_due, state)
                await asyncio.to_thread(data_export.cleanup, state)
                await asyncio.to_thread(app_files.cleanup, state)
            except Exception:
                log.exception("Account deletion worker failed")


# --- Administrators -----------------------------------------------------------


class Request_(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(min_length=4, max_length=240)


class AdminCreate(Request_):
    # Empty never matches a nickname.
    confirm: str = Field("", max_length=32)


class Job(BaseModel):
    id: str
    nickname: str | None = None
    # Gone once the deletion is done.
    student_id: str | None = None
    state: Literal["scheduled", "running", "done"]
    source: Literal["student", "admin", "restore"]
    requested_at: datetime
    scheduled_for: datetime | None = None
    completed_at: datetime | None = None
    attempts: int = 0
    error_code: str | None = None
    waiting_for_bot: bool = False
    # Unfinished a day after it was due.
    stuck: bool = False


class Jobs(BaseModel):
    items: list[Job]


@router.get("/api/admin/deletions", response_model=Jobs)
def requests(request: Request):
    state, _ = operator(request)
    return Jobs(
        items=[
            Job(
                id=str(row["_id"]),
                state=row["status"],
                student_id=str(row["subject"]) if "subject" in row else None,
                waiting_for_bot=row.get("bot") == "waiting"
                and row["status"] == "running",
                stuck=row["status"] != "done" and row["scheduled_for"] < now() - STUCK,
                **{k: row[k] for k in Job.model_fields if k in row},
            )
            for row in state.db.account_deletions.find()
            .sort("requested_at", -1)
            .limit(200)
        ]
    )


def student_of(db, key):
    user = ObjectId.is_valid(key) and db.user.find_one(
        {"_id": ObjectId(key), "is_verified": True}
    )
    if not user:
        raise HTTPException(404, "Unknown student")
    return user


@router.post(
    "/api/admin/students/{key}/deletion", status_code=201, response_model=Deletion
)
def admin_create(key: str, payload: AdminCreate, request: Request):
    state, actor = operator(request)
    require_recent(request)
    user = student_of(state.db, key)
    confirmed(user, payload.confirm)
    audit(
        state,
        actor,
        "student.deletion.request",
        user["_id"],
        subject=user["_id"],
        reason=payload.reason,
    )
    job = request_deletion(state, user, source="admin", actor=actor)
    return view(state, user, job)


@router.delete("/api/admin/students/{key}/deletion", status_code=204)
def admin_cancel(key: str, payload: Request_, request: Request):
    state, actor = operator(request)
    require_recent(request)
    user = student_of(state.db, key)
    audit(
        state,
        actor,
        "student.deletion.cancel",
        user["_id"],
        subject=user["_id"],
        reason=payload.reason,
    )
    cancel_deletion(state, user["_id"])


@router.post("/api/admin/deletions/{key}/retry", status_code=204)
def retry(key: str, payload: Request_, request: Request, background: BackgroundTasks):
    state, actor = operator(request)
    require_recent(request)
    if not state.db.account_deletions.update_one(
        {"_id": key, "status": {"$ne": "done"}},
        {"$set": {"next_attempt_at": now()}},
    ).matched_count:
        raise problem(404, "deletion_not_found", "This request no longer exists.")
    audit(state, actor, "student.deletion.retry", key, reason=payload.reason)
    background.add_task(run_job, state, key)


# --- Restores -----------------------------------------------------------------


def ledger(db):
    """What is needed to repeat deletions; holds nothing about a person."""
    rows = []
    for row in db.account_deletions.find():
        done = row["status"] == "done"
        rows.append(
            {
                "subject_hash": row["subject_hash"]
                if done
                else subject_hash(row["subject"]),
                "pending": not done,
                "scheduled_for": None if done else row["scheduled_for"].isoformat(),
                "source": row.get("source", "student"),
            }
        )
    return {
        "deletions": rows,
        "erased_apps": sorted(row["_id"] for row in db.erased_apps.find()),
    }


def spare_apps(db, job):
    """An app that was not erased the first time was handed over: never erase it."""
    erased = {row["_id"] for row in db.erased_apps.find()}
    for app in list(db.web_apps.find({"owner": job["subject"]}, {"_id": 1})):
        if app["_id"] not in erased:
            db.web_apps.update_one(
                {"_id": app["_id"]}, {"$set": {"owner": None, "orphaned_at": now()}}
            )
            log.error("App %s has no owner after the restore: assign one", app["_id"])


def replay(db, rows):
    """Queue every restored account that the ledger says was deleted or asked to be."""
    wanted = {row["subject_hash"]: row for row in rows["deletions"]}
    for key in rows["erased_apps"]:
        db.erased_apps.update_one({"_id": key}, {"$set": {"_id": key}}, upsert=True)
        # Withdrawn apps the backup brought back are erased again by the worker.
        db.web_apps.update_one({"_id": key}, {"$set": {"erase_again": True}})
    stamp = now()
    queued = 0
    for user in db.user.find({}, {"nickname": 1, "telegram_id": 1}):
        row = wanted.get(subject_hash(user["_id"]))
        if not row:
            continue
        db.account_deletions.delete_many({"subject": user["_id"]})
        db.user.update_one(
            {"_id": user["_id"]}, {"$set": {"deletion_locked_at": stamp}}
        )
        pending = row["pending"]
        due = datetime.fromisoformat(row["scheduled_for"]) if pending else stamp
        db.account_deletions.insert_one(
            {
                "_id": str(uuid4()),
                "subject": user["_id"],
                "nickname": user["nickname"],
                "telegram_id": user.get("telegram_id"),
                "status": "scheduled" if pending else "running",
                # A finished one left nothing in Telegram the first time.
                **({} if pending else {"bot": "done"}),
                "source": row["source"] if pending else "restore",
                "requested_at": stamp,
                "scheduled_for": due,
                "next_attempt_at": stamp,
                "attempts": 0,
                "steps": [],
            }
        )
        queued += 1
    return queued


def main(argv):
    from .config import Settings

    config = Settings()
    with MongoClient(config.mongo_uri, tz_aware=True) as client:
        db = client[config.mongo_db]
        if argv == ["ledger"]:
            print(json.dumps(ledger(db)))
        elif argv[:1] == ["orphan-photos"] and (
            argv[1:] in ([], ["--apply"])
            or (argv[1:3] == ["--apply", "--confirm"] and argv[3:] != [])
        ):
            state = SimpleNamespace(
                db=db,
                settings=config,
                s3=boto3.client(
                    "s3",
                    endpoint_url=config.s3_endpoint,
                    region_name=config.s3_region,
                ),
            )
            apply = len(argv) > 1
            confirm = int(argv[3]) if len(argv) == 4 else None
            try:
                found, deleted = orphan_photos(state, apply=apply, confirm=confirm)
            except TooMany as many:
                raise SystemExit(
                    f"{many.found} portraits look unused, a large share. Check the "
                    f"list, then pass --apply --confirm {many.found}"
                ) from None
            for key in deleted if apply else found:
                print(key)
            print(
                f"{len(deleted)} deleted"
                if apply
                else f"{len(found)} found; pass --apply to delete"
            )
        elif argv == ["stuck"]:
            late = stuck(db) + unerased(db)
            print(json.dumps(late, default=str))
            raise SystemExit(1 if late else 0)
        elif len(argv) == 2 and argv[0] == "replay":
            with open(argv[1], encoding="utf-8") as file:
                print(replay(db, json.load(file)), "accounts queued for deletion")
        else:
            raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
