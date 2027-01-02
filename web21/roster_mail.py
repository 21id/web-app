"""Invitations to 21ID for people who have not joined yet.

An administrator files a batch; a worker sends it slowly and evenly, because the same mail
account sends the sign-in codes. A person gets one invitation and at most one reminder,
not earlier than three days later: the documents `nickname:1` and `nickname:2`.
"""

import asyncio
import logging
import re
import smtplib
import unicodedata
from datetime import timedelta
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import format_datetime, parseaddr
from html import escape
from types import SimpleNamespace
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import Field
from pymongo import ReturnDocument
from pymongo.errors import BulkWriteError, OperationFailure, PyMongoError

from . import app_mail, mail_budget, roster, roster_join
from .administration import Input, audit, operator, problem
from .onboarding import CODE_SENT_KEY, SCHOOL_DOMAIN, spend_budget, transmit
from .sessions import now, require_recent

router = APIRouter(prefix="/api/admin/invitations")
log = logging.getLogger(__name__)

SLOT_KEY = "mail:invite-slot"
REMINDER_AFTER = timedelta(days=3)
LEASE = timedelta(minutes=5)
GIVE_UP = timedelta(days=3)
# Batches and their invitations are forgotten this long after the last mail.
BATCH_KEEP = timedelta(days=30)
IDLE = 5
TESTS_A_DAY = 20
NOTE = 500
LINK = re.compile(r"://|www\.|@|\b[\w-]+\.(?:[a-z]{2,}|рф|уз)\b", re.IGNORECASE)
PASTED = re.compile(r"[\s,;<>]+")
STATUSES = ("queued", "sending", "sent", "failed", "cancelled", "skipped")
# A refusal of a recipient that speaks about us, not about the address.
ABOUT_US = (b"5.7.", b"limit", b"quota", b"spam")

SUBJECT = "Приглашение в 21ID · 21ID’ga taklif · Invitation to 21ID"
REMINDER = "Напоминание: 21ID · Eslatma: 21ID · Reminder: 21ID"
# (greeting, text, button, stop) of each language, all in one mail.
TEXTS = (
    (
        "ru",
        "Здравствуйте, {nickname}!",
        "Вас приглашают в веб-приложение 21ID — цифровой ID студента School 21. "
        "Откройте личную ссылку и подтвердите школьную почту кодом из письма.",
        "Зарегистрироваться",
        "Не присылать такие письма",
    ),
    (
        "uz",
        "Assalomu alaykum, {nickname}!",
        "Sizni 21ID veb-ilovasiga — School 21 talabasining raqamli ID’siga taklif "
        "qilamiz. Shaxsiy havolani oching va maktab pochtangizni xatdagi kod bilan "
        "tasdiqlang.",
        "Ro‘yxatdan o‘tish",
        "Bunday xatlar yuborilmasin",
    ),
    (
        "en",
        "Hello, {nickname}!",
        "You are invited to the 21ID web app, the digital ID of School 21 students. "
        "Open your personal link and confirm your school email with the code we send.",
        "Register",
        "Stop these mails",
    ),
)


async def indexes(db):
    try:
        db.web_invites.create_index([("status", 1), ("next_attempt_at", 1)])
        db.web_invites.create_index([("batch", 1), ("_id", 1)])
        db.web_invites.create_index("nickname")
        db.web_invite_batches.create_index([("created_at", -1)])
    except PyMongoError:
        log.exception("Indexes of invitations were not created; check the Mongo rights")


def account(settings):
    """The settings with the mail account of invitations, when one is set apart."""
    if not getattr(settings, "invite_smtp_host", ""):
        return settings
    own = ("host", "port", "login", "password", "sender")
    return SimpleNamespace(
        **{f"smtp_{name}": getattr(settings, f"invite_smtp_{name}") for name in own},
        app_mail_key=settings.app_mail_key,
        portal_origin=settings.portal_origin,
    )


def ready(settings):
    """The mail account, and the key of the block list and the stop links."""
    return app_mail.ready(account(settings))


def unavailable():
    return problem(503, "mail_unavailable", "Mail is not set up on this server.")


def check_note(value):
    value = unicodedata.normalize("NFC", value).replace("\r\n", "\n").strip()
    if any(
        unicodedata.category(c) in app_mail.UNPRINTED and c not in "\n\u200d"
        for c in value
    ) or LINK.search(value):
        raise problem(422, "bad_note", "The note is plain text without links.")
    return value


class InviteSelection(Input):
    scope: Literal["all", "some", "emails"]
    nicknames: list[str] = Field(default_factory=list, max_length=5000)
    emails: str = Field("", max_length=200_000)


class InviteNote(Input):
    note: str = Field("", max_length=NOTE)


class InviteTest(InviteNote):
    no_code: bool = False


class InvitePreview(InviteNote):
    selection: InviteSelection


class InviteSend(InvitePreview):
    request_id: UUID


def candidates(db, selection: InviteSelection):
    """(nicknames asked for, count of addresses that are no school address)."""
    if selection.scope == "emails":
        found, invalid = {}, 0
        for value in PASTED.split(selection.emails.lower()):
            if not value:
                continue
            local, _, domain = value.partition("@")
            if domain == SCHOOL_DOMAIN and roster.NICKNAME.fullmatch(local):
                found[local] = None
            else:
                invalid += 1
        return list(found), invalid
    query: dict = {"joined_at": None}
    if selection.scope == "some":
        query["_id"] = {"$in": selection.nicknames}
    return db.web_roster.distinct("_id", query), 0


def plan(state, selection: InviteSelection):
    """(new documents, ids to queue again, why others are left out)."""
    db, settings = state.db, state.settings
    nicknames, invalid = candidates(db, selection)
    if len(nicknames) > roster.MAX_ROWS:
        raise problem(422, "too_many_recipients", "At most 5000 people at once.")
    skipped = dict.fromkeys(
        (
            "joined",
            "stopped",
            "not_confirmed",
            "queued",
            "too_soon",
            "reminded",
            "refused",
        ),
        0,
    )
    skipped["invalid"] = invalid
    new: list[tuple[str, int]] = []
    again: list[str] = []
    for chunk in roster.chunks(nicknames):
        joined = joined_of(db, chunk)
        keys = {
            n: app_mail.address_key(settings, f"{n}@{SCHOOL_DOMAIN}") for n in chunk
        }
        blocked = set(
            db.app_mail_blocks.distinct("_id", {"_id": {"$in": list(keys.values())}})
        )
        listed = {r["_id"]: r for r in db.web_roster.find({"_id": {"$in": chunk}})}
        invites = {
            row["_id"]: row for row in db.web_invites.find({"nickname": {"$in": chunk}})
        }
        for nick in chunk:
            entry = listed.get(nick) or {}
            mails = entry.get("mails", 0)
            # The mail that would be next; None after the reminder.
            row = invites.get(f"{nick}:{mails + 1}")
            if nick in joined:
                skipped["joined"] += 1
            elif keys[nick] in blocked:
                skipped["stopped"] += 1
            elif entry.get("check") != "confirmed":
                skipped["not_confirmed"] += 1
            elif entry.get("refused"):
                skipped["refused"] += 1
            elif mails >= 2:
                skipped["reminded"] += 1
            elif row and row["status"] in ("queued", "sending"):
                skipped["queued"] += 1
            elif mails and entry["mailed_at"] > now() - REMINDER_AFTER:
                skipped["too_soon"] += 1
            elif row:
                again.append(row["_id"])
            else:
                new.append((nick, mails + 1))
    return new, again, skipped


def join_link(settings, nickname):
    return f"{settings.portal_origin}/join#nickname={nickname}"


def compose(settings, invite_id, nickname, note, reminder, stamp, token=None):
    """With `token` the link itself proves the mailbox, and the words say so."""
    email = f"{nickname}@{SCHOOL_DOMAIN}"
    link = (
        f"{settings.portal_origin}/join#k={token}"
        if token
        else join_link(settings, nickname)
    )
    stop = (
        settings.portal_origin
        + app_mail.STOP_PATH
        + app_mail.stop_token(settings, app_mail.address_key(settings, email))
    )
    note = app_mail.harmless(note)
    text, html = [], []
    if note:
        text.append(note)
        html.append(f'<p style="white-space:pre-line">{escape(note)}</p>')
    for language, greeting, body, button, stop_words in TEXTS:
        greeting = greeting.format(nickname=nickname)
        if token:
            body = PERSONAL[language]
        text.append(f"{greeting}\n{body}\n{button}: {link}\n{stop_words}: {stop}")
        html.append(
            f'<div lang="{language}" style="margin:24px 0"><p>{escape(greeting)}</p>'
            f'<p>{escape(body)}</p><p><a href="{escape(link)}" style="background:#0a6fbd;'
            "color:#fff;border-radius:8px;padding:12px 20px;text-decoration:none;"
            f'font-weight:700">{escape(button)}</a></p>'
            f'<p style="font-size:13px;color:#666"><a href="{escape(stop)}">'
            f"{escape(stop_words)}</a></p></div>"
        )
    message = EmailMessage()
    message["To"] = Address(addr_spec=email)
    message["From"] = settings.smtp_sender
    message["Subject"] = REMINDER if reminder else SUBJECT
    message["Date"] = format_datetime(stamp)
    domain = parseaddr(settings.smtp_sender)[1].rpartition("@")[2]
    message["Message-ID"] = f"<invite.{invite_id.replace(':', '.')}@{domain}>"
    message["Auto-Submitted"] = "auto-generated"
    message["List-Unsubscribe"] = f"<{stop}>"
    message["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    message.set_content("\n\n".join(text))
    message.add_alternative(
        '<div style="font:16px/1.5 Manrope,Arial,sans-serif;max-width:520px">'
        + "".join(html)
        + "</div>",
        subtype="html",
    )
    return message


# What the mail says when its link needs no code.
PERSONAL = {
    "ru": "Вас приглашают в веб-приложение 21ID — цифровой ID студента School 21. "
    "Эта ссылка личная: кода из письма не потребуется. Никому её не пересылайте. "
    "Она действует 14 дней и один раз.",
    "uz": "Sizni 21ID veb-ilovasiga — School 21 talabasining raqamli ID’siga taklif "
    "qilamiz. Bu shaxsiy havola: xatdagi kod kerak bo‘lmaydi. Uni hech kimga "
    "yubormang. U 14 kun va bir marta ishlaydi.",
    "en": "You are invited to the 21ID web app, the digital ID of School 21 students. "
    "This link is personal: no emailed code is needed. Do not forward it to anyone. "
    "It works once, for 14 days.",
}


def sender_nickname(db, actor):
    user = db.user.find_one({"_id": actor}, {"nickname": 1, "account_type": 1}) or {}
    if user.get("account_type") or not user.get("nickname"):
        raise problem(409, "no_school_email", "This account has no school email.")
    return user["nickname"]


@router.post("/preview")
def preview(payload: InvitePreview, request: Request):
    state, _ = operator(request)
    if not ready(state.settings):
        raise unavailable()
    note = check_note(payload.note)
    new, again, skipped = plan(state, payload.selection)
    chosen = [n for n, _ in new] + [key.rpartition(":")[0] for key in again]
    without = state.db.web_roster.count_documents(
        {"_id": {"$in": chosen}, "no_code": True}
    )
    # Both wordings when the chosen get both; the link shown opens nothing.
    tokens = (["sample"] if without else []) + (
        [None] if without < len(chosen) or not chosen else []
    )
    messages = [
        compose(
            account(state.settings), "preview", "nickname", note, False, now(), token
        )
        for token in tokens
    ]
    return {
        "recipients": len(new) + len(again),
        "reminders": sum(n == 2 for _, n in new)
        + sum(key.endswith(":2") for key in again),
        "skipped": skipped,
        "subject": messages[0]["Subject"],
        "text": "\n— — —\n\n".join(
            m.get_body(("plain",)).get_content() for m in messages
        ),
        "per_minute": state.settings.invite_mail_per_minute,
        "per_hour": state.settings.invite_mail_per_hour,
        "per_day": state.settings.invite_mail_per_day,
        "minutes": mail_budget.minutes(state.settings, len(new) + len(again)),
    }


@router.post("/test", status_code=204)
def test(payload: InviteTest, request: Request):
    state, actor = operator(request)
    if not ready(state.settings):
        raise unavailable()
    note = check_note(payload.note)
    nickname = sender_nickname(state.db, actor)
    if spend_budget(state, f"invite-test:{actor}") > TESTS_A_DAY:
        raise problem(429, "rate_limited", "Please wait before trying again.")
    settings = account(state.settings)
    message = compose(
        settings,
        f"test.{now().timestamp()}",
        nickname,
        note,
        False,
        now(),
        # A sample that opens nothing.
        "sample" if payload.no_code else None,
    )
    try:
        transmit(settings, message)
    except OSError, smtplib.SMTPException:
        raise problem(
            503, "mail_unavailable", "The mail server did not take the mail."
        ) from None
    audit(state, actor, "invitations.test", "invitations")


@router.post("")
def send(payload: InviteSend, request: Request):
    """File a batch; a critical action. Repeating the request files nothing twice."""
    state, actor = operator(request)
    require_recent(request)
    db, key = state.db, str(payload.request_id)
    if not ready(state.settings):
        raise unavailable()
    note = check_note(payload.note)
    existing = db.web_invite_batches.find_one({"_id": key})
    if existing and (
        existing["created_by"] != actor or existing["state"] == "cancelled"
    ):
        raise problem(409, "batch_changed", "Open the preview again.")
    new, again, _ = plan(state, payload.selection)
    if not new and not again:
        if existing:
            return {"id": key}
        raise problem(422, "nobody_to_invite", "Nobody is left to invite.")
    stamp = now()
    db.web_invite_batches.update_one(
        {"_id": key},
        {
            "$setOnInsert": {
                "created_by": actor,
                "created_at": stamp,
                "note": note,
                "state": "active",
            }
        },
        upsert=True,
    )
    queued = {"batch": key, "status": "queued", "attempts": 0, "queued_at": stamp}
    queued["next_attempt_at"] = stamp
    for chunk in roster.chunks(new):
        try:
            db.web_invites.insert_many(
                [{"_id": f"{n}:{i}", "nickname": n, **queued} for n, i in chunk],
                ordered=False,
            )
        except BulkWriteError as error:
            # Filed by another administrator at the same moment.
            if any(f["code"] != 11000 for f in error.details["writeErrors"]):
                raise
    for chunk in roster.chunks(again):
        db.web_invites.update_many(
            {
                "_id": {"$in": chunk},
                "status": {"$in": ["cancelled", "failed", "skipped"]},
                "refused": {"$ne": True},
            },
            {"$set": queued},
        )
    # Cancelled while it was being filed.
    if db.web_invite_batches.find_one({"_id": key, "state": "cancelled"}):
        cancel_queued(db, key)
    audit(
        state,
        actor,
        "invitations.send",
        key,
        recipients=db.web_invites.count_documents({"batch": key}),
    )
    return {"id": key}


def cancel_queued(db, key):
    db.web_invites.update_many(
        {"batch": key, "status": "queued"}, {"$set": {"status": "cancelled"}}
    )
    # Links already mailed by this batch die with it.
    db.web_roster.update_many({"link.batch": key}, {"$unset": {"link": ""}})


def joined_of(db, nicknames):
    found: set[str] = set()
    for chunk in roster.chunks(nicknames):
        found.update(
            db.user.distinct(
                "nickname", {"nickname": {"$in": chunk}, "is_verified": True}
            )
        )
    return found


def batch_view(db, batch):
    totals = dict.fromkeys(STATUSES, 0)
    nicknames = []
    for row in db.web_invites.find(
        {"batch": batch["_id"]}, {"status": 1, "nickname": 1}
    ):
        totals["queued" if row["status"] == "sending" else row["status"]] += 1
        nicknames.append(row["nickname"])
    del totals["sending"]
    return {
        "id": batch["_id"],
        "created_at": batch["created_at"],
        "state": "done"
        if batch["state"] == "active" and not totals["queued"]
        else batch["state"],
        "total": len(nicknames),
        "joined": len(joined_of(db, nicknames)),
        **totals,
    }


@router.get("")
def batches(request: Request):
    state, _ = operator(request)
    db = state.db
    invited = db.web_invites.distinct("nickname", {"status": "sent"})
    return {
        "ready": ready(state.settings),
        "held": mail_budget.held(state),
        "per_hour": state.settings.invite_mail_per_hour,
        "per_day": state.settings.invite_mail_per_day,
        "per_minute": state.settings.invite_mail_per_minute,
        "invited": len(invited),
        "joined": len(joined_of(db, invited)),
        "items": [
            batch_view(db, batch)
            for batch in db.web_invite_batches.find().sort("created_at", -1).limit(20)
        ],
    }


@router.get("/{key}")
def people(key: UUID, request: Request, after: str = Query("", max_length=12)):
    state, actor = operator(request)
    db = state.db
    query: dict = {"batch": str(key)}
    if after:
        query["_id"] = {"$gt": after}
    rows = list(db.web_invites.find(query).sort("_id", 1).limit(101))
    more = len(rows) > 100
    rows = rows[:100]
    joined = joined_of(db, [r["nickname"] for r in rows])
    audit(state, actor, "invitations.view", str(key))
    return {
        "items": [
            {
                "nickname": r["nickname"],
                "reminder": r["_id"].endswith(":2"),
                "status": "joined"
                if r["nickname"] in joined
                else "probably_sent"
                if r.get("unsure")
                else "queued"
                if r["status"] == "sending"
                else r["status"],
                "sent_at": r.get("sent_at"),
            }
            for r in rows
        ],
        "next": rows[-1]["_id"] if more else None,
    }


Change = Literal["pause", "resume", "cancel"]


@router.post("/{key}/{change}")
def control(key: UUID, change: Change, request: Request):
    state, actor = operator(request)
    db = state.db
    before = {"pause": ["active"], "resume": ["paused"]}.get(
        change, ["active", "paused"]
    )
    after = {"pause": "paused", "resume": "active", "cancel": "cancelled"}[change]
    batch = db.web_invite_batches.find_one_and_update(
        {"_id": str(key), "state": {"$in": before}},
        {"$set": {"state": after}},
        return_document=ReturnDocument.AFTER,
    )
    if not batch:
        batch = db.web_invite_batches.find_one({"_id": str(key)})
        if not batch or batch["state"] != after:
            raise problem(409, "action_unavailable", "This batch has changed. Reload.")
    if change == "cancel":
        cancel_queued(db, str(key))
    audit(state, actor, "invitations." + change, str(key))
    return batch_view(db, batch)


# The worker


def due(db):
    """The query of the invitations whose turn it is; None while no batch is sending."""
    active = db.web_invite_batches.distinct("_id", {"state": "active"})
    if not active:
        return None
    return {
        "status": "queued",
        "batch": {"$in": active},
        "next_attempt_at": {"$lte": now()},
    }


def claim(db, query):
    return db.web_invites.find_one_and_update(
        query,
        {"$set": {"status": "sending", "claimed_at": now()}, "$inc": {"attempts": 1}},
        sort=[("next_attempt_at", 1), ("_id", 1)],
        return_document=ReturnDocument.AFTER,
    )


def finish(db, row, status, **values):
    db.web_invites.update_one(
        {"_id": row["_id"], "status": "sending"},
        {"$set": {"status": status, **values}},
    )


def about_us(error):
    """Whether a refusal is about our account or server, so nothing else should go."""
    if not isinstance(error, smtplib.SMTPRecipientsRefused):
        return True
    return any(
        code in (421, 451) or code >= 500 and any(w in text.lower() for w in ABOUT_US)
        for code, text in error.recipients.values()
    )


def run_one(state):
    """Send at most one invitation, if its turn has come. True when one was handled."""
    db, settings = state.db, state.settings
    if not ready(settings) or not (query := due(db)):
        return False
    if not db.web_invites.find_one(query, {"_id": 1}) or not mail_budget.room(state):
        return False
    # Sign-in codes go first; one invitation per interval over all replicas.
    interval = int(60_000 / settings.invite_mail_per_minute)
    if state.redis.get(CODE_SENT_KEY) or not state.redis.set(
        SLOT_KEY, "1", nx=True, px=interval
    ):
        return False
    if not (row := claim(db, query)):
        return False
    nickname = row["nickname"]
    email = f"{nickname}@{SCHOOL_DOMAIN}"
    entry = db.web_roster.find_one(
        {"_id": nickname, "joined_at": None, "check": "confirmed"}
    )
    if (
        not entry
        or db.user.find_one({"nickname": nickname, "is_verified": True}, {"_id": 1})
        or db.app_mail_blocks.find_one(
            {"_id": app_mail.address_key(settings, email)}, {"_id": 1}
        )
    ):
        finish(db, row, "skipped")
        return True
    batch = db.web_invite_batches.find_one({"_id": row["batch"]}) or {}
    sender = account(settings)
    previous = entry.get("link")
    # Cancelled since it was taken: no link is made and nothing leaves.
    if db.web_invite_batches.find_one({"_id": row["batch"], "state": "cancelled"}):
        finish(db, row, "cancelled")
        return True
    # Hashed and stored before the mail leaves.
    token = (
        roster_join.new_link(db, nickname, row["batch"])
        if entry.get("no_code")
        else None
    )
    message = compose(
        sender,
        row["_id"],
        nickname,
        batch.get("note", ""),
        row["_id"].endswith(":2"),
        now(),
        token,
    )
    mail_budget.spend(state)
    started: list[bool] = []
    try:
        transmit(sender, message, on_data=lambda: started.append(True))
    except (OSError, smtplib.SMTPException) as error:
        # Never the error's own text: a mail server repeats the address in it.
        log.warning("An invitation failed: %s", type(error).__name__)
        if started and not isinstance(error, smtplib.SMTPResponseException):
            # It may have arrived: never twice.
            sent(db, row, unsure=True)
            mail_budget.hold(state, type(error).__name__)
            return True
        # It did not go: the link of the mail before it keeps working.
        if token:
            roster_join.restore_link(db, nickname, token, previous)
        codes = app_mail.answers(error)
        if not about_us(error) and min(codes) >= 500:
            finish(db, row, "failed", refused=True)
            db.web_roster.update_one({"_id": nickname}, {"$set": {"refused": True}})
            return True
        stop = about_us(error)
        if now() - row["queued_at"] > GIVE_UP:
            finish(db, row, "failed")
        else:
            wait = (
                timedelta()
                if stop
                else timedelta(minutes=2 ** min(row["attempts"], 10))
            )
            finish(db, row, "queued", next_attempt_at=now() + wait)
        # Cancelled while it was being sent.
        if db.web_invite_batches.find_one({"_id": row["batch"], "state": "cancelled"}):
            cancel_queued(db, row["batch"])
        if stop:
            mail_budget.hold(state, type(error).__name__)
            return False
        return True
    mail_budget.taken(state)
    sent(db, row)
    return True


def sent(db, row, **values):
    stamp = now()
    finish(db, row, "sent", sent_at=stamp, **values)
    db.web_roster.update_one(
        {"_id": row["nickname"]},
        {
            "$max": {"mails": int(row["_id"].rpartition(":")[2])},
            "$set": {"mailed_at": stamp},
        },
    )


def cleanup(db):
    """A send the process died in may have arrived: it counts as probably sent. Also
    what is kept only so long."""
    stale = {"status": "sending", "claimed_at": {"$lte": now() - LEASE}}
    for row in db.web_invites.find(stale):
        sent(db, row, unsure=True)
    db.web_roster_imports.delete_many({"delete_at": {"$lte": now()}})
    roster.expire(db)
    for batch in db.web_invite_batches.find({}, {"ended_at": 1}):
        key = batch["_id"]
        if db.web_invites.find_one(
            {"batch": key, "status": {"$in": ["queued", "sending"]}}, {"_id": 1}
        ):
            continue
        if not batch.get("ended_at"):
            db.web_invite_batches.update_one(
                {"_id": key}, {"$set": {"ended_at": now()}}
            )
        elif batch["ended_at"] <= now() - BATCH_KEEP:
            db.web_invites.delete_many({"batch": key})
            db.web_invite_batches.delete_one({"_id": key})


async def loop(state, stopped):
    ticks, denied = 0.0, False
    while not stopped.is_set():
        interval = 60 / state.settings.invite_mail_per_minute
        pause = interval
        try:
            if ticks <= 0:
                ticks = app_mail.CLEANUP_EVERY
                await asyncio.to_thread(cleanup, state.db)
            if not await asyncio.to_thread(run_one, state):
                pause = max(min(interval, IDLE), 1)
        except OperationFailure as error:
            if error.code != app_mail.UNAUTHORIZED:
                log.exception("The invitation worker failed")
            elif not denied:
                denied = True
                log.error("No rights on the invitation collections; mail is closed")
            pause = app_mail.LONGEST_AWAY
        except Exception:
            log.exception("The invitation worker failed")
            pause = IDLE
        ticks -= pause
        try:
            await asyncio.wait_for(stopped.wait(), timeout=pause)
        except TimeoutError:
            pass
