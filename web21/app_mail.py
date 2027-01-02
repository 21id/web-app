"""E-mail invitations an app asks for and 21ID writes and sends.

The app gives plain values; the words, the sender and the links around them are ours. A
request only files the mail: a worker sends it, so a restart or a mail server that is
away loses nothing. One invitation is one document per app, event and person. It holds
the address of an outside person until 30 days after the event; the queue, the limits,
the block list and the log only know a keyed hash of it.
"""

import asyncio
import base64
import hmac
import json
import logging
import re
import smtplib
import time
import unicodedata
from datetime import UTC, timedelta
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import format_datetime, parseaddr
from html import escape
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Path, Request
from fastapi.responses import HTMLResponse
from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, OperationFailure, PyMongoError

from . import delegated_messages, mail_budget, mini_apps, security_events
from .app_mail_text import LANGUAGES, MAIL, STOP_PAGE, STOP_TEXT
from .app_notifications import accepts_messages
from .campus_time import campus_zone
from .community_page import CSP, language
from .developers import Problem
from .onboarding import DAY, SCHOOL_DOMAIN, spend_budget, transmit
from .sessions import now

router = APIRouter()
log = logging.getLogger(__name__)

STOP_PATH = "/api/mail/stop/"
# The address of an outside person is forgotten this long after the event.
KEEP = timedelta(days=30)
LONGEST_EVENT = timedelta(days=31)
FURTHEST = timedelta(days=400)
# A mail being sent is not taken again before this, unless the process died.
LEASE = timedelta(minutes=5)
# A letter that cannot be written is given up after these tries; one that the mail
# server does not take, after this time.
MAX_ATTEMPTS = 8
GIVE_UP = timedelta(days=3)
LONGEST_WAIT = timedelta(minutes=30)
PAUSE = 5
# Seconds without any try while the server is away. The same account sends the sign-in
# codes: repeated refusals must not lock it.
FIRST_AWAY, LONGEST_AWAY = 300, 3600
CLEANUP_EVERY = 600
UNAUTHORIZED = 13
SUBJECT = 150
# Domains of one Yandex mailbox.
YANDEX = re.compile(
    r"ya\.ru|yandex\.(?:ru|com|by|kz|uz|ua|az|ee|fr|kg|lt|lv|md|pl|tj|tm"
    r"|com\.(?:am|ge|tr)|co\.il)"
)
# Line breaks, controls and direction marks: nothing a title needs.
UNPRINTED = frozenset(("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"))
ADDRESS = re.compile(
    r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
    r"@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}"
)
Status = Literal["sent", "queued", "skipped"]


async def indexes(db):
    """The API starts without these: a missing right only stops the mail."""
    try:
        db.app_mail_invites.create_index("delete_at", expireAfterSeconds=0)
        db.app_mail_invites.create_index([("inviter_id", 1), ("address_key", 1)])
        db.app_mail_invites.create_index("address_key")
        db.app_mail_queue.create_index("delete_at", expireAfterSeconds=0)
        db.app_mail_queue.create_index([("status", 1), ("next_attempt_at", 1)])
    except PyMongoError:
        log.exception("Indexes of app mail were not created; check the Mongo rights")


# What an app may send


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def one_line(value):
    """Words only: no line break, control or direction character."""
    value = unicodedata.normalize("NFC", value).strip()
    # Joined emoji need U+200D.
    if any(unicodedata.category(c) in UNPRINTED and c != "\u200d" for c in value):
        raise ValueError("One line of plain text")
    return value


def check_title(value):
    if not (value := one_line(value)):
        raise ValueError("A title")
    return value


def address(value):
    # "=?" would begin an encoded word, which mail software reads as another address.
    if (
        "=?" in value
        or len(value) > 254
        or not ADDRESS.fullmatch(value)
        or value.index("@") > 64
    ):
        raise ValueError("An e-mail address")
    return value


class Recipient(Strict):
    email: Annotated[str, AfterValidator(address)] | None = None
    user: str | None = Field(None, pattern=r"^[0-9a-f]{24}$")
    nickname: str | None = Field(None, pattern=r"^[A-Za-z]{1,8}$")

    @model_validator(mode="after")
    def one(self):
        if len(self.model_dump(exclude_none=True)) != 1:
            raise ValueError("email, user or nickname")
        return self


class Invite(Strict):
    to: Recipient
    event: str = Field(pattern=r"^[A-Za-z0-9._:-]{1,100}$")
    kind: Literal["invited", "changed", "cancelled", "reminder"]
    title: Annotated[str, AfterValidator(check_title)] = Field(max_length=120)
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    place: Annotated[str, AfterValidator(one_line)] = Field("", max_length=120)
    url: str = Field("", max_length=1000)
    language: Literal["en", "ru", "uz", "uz_new", "tg"] | None = None


def invalid(what):
    return Problem(422, "invalid_params", f"Check {what}")


def check_times(payload: Invite):
    """Start and end in UTC, in whole seconds."""
    try:
        start, end = (
            value.astimezone(UTC).replace(microsecond=0)
            for value in (payload.starts_at, payload.ends_at)
        )
    except OverflowError:
        raise invalid("starts_at") from None
    if not timedelta() < end - start <= LONGEST_EVENT:
        raise invalid("ends_at")
    if start > now() + FURTHEST:
        raise invalid("starts_at")
    # A cancellation may come after the end; anything else would be of no use.
    if end <= now() - (KEEP if payload.kind == "cancelled" else timedelta()):
        raise invalid("ends_at")
    return start, end


def own_hosts(state, app):
    settings, slug = state.settings, app["mini"]["slug"]
    hosts = {f"{slug}.{settings.mini_hosting_domain}"}
    if slug == getattr(settings, "directory_slug", ""):
        hosts.add(settings.mini_hosting_domain)
    for row in state.db.mini_domains.find(
        {"app_id": app["_id"], "status": {"$in": ["verified", "failing"]}}
    ):
        hosts.add(row["domain"])
    return hosts


def check_url(state, app, url):
    """Only a plain HTTPS address of this app, so that our mail leads nowhere else."""
    if not url:
        return
    try:
        parts = urlsplit(url)
    except ValueError:
        raise invalid("url") from None
    if (
        not re.fullmatch(r"[!-~]+", url)
        or re.search(r"[\\<>\"]", url)
        or parts.scheme != "https"
        or parts.netloc.lower() not in own_hosts(state, app)
    ):
        raise invalid("url")


# Names without the address


def ready(settings):
    """The mail server, and the key of the hashes, which must never change."""
    return (
        all(
            getattr(settings, name, "")
            for name in ("smtp_host", "smtp_sender", "smtp_login", "smtp_password")
        )
        and len(getattr(settings, "app_mail_key", "")) >= 32
    )


def keyed(settings, *parts):
    return hmac.digest(
        settings.app_mail_key.encode(), json.dumps(parts).encode(), "sha256"
    )


def address_key(settings, email):
    """One mailbox is one key, whatever its spelling."""
    local, _, domain = email.lower().rpartition("@")
    local = local.partition("+")[0] or local
    if domain in ("gmail.com", "googlemail.com"):
        local, domain = local.replace(".", ""), "gmail.com"
    elif YANDEX.fullmatch(domain):
        local, domain = local.replace("-", "."), "yandex.ru"
    return keyed(settings, "address", f"{local}@{domain}")[:16].hex()


def stop_token(settings, key):
    mac = keyed(settings, "stop", key)[:12]
    return base64.urlsafe_b64encode(bytes.fromhex(key) + mac).decode().rstrip("=")


def stop_key(settings, token):
    """The address key a stop link was made for, or None."""
    if len(getattr(settings, "app_mail_key", "")) < 32:
        return None
    raw = base64.urlsafe_b64decode(token + "==")
    key = raw[:16].hex()
    return (
        key
        if hmac.compare_digest(raw[16:], keyed(settings, "stop", key)[:12])
        else None
    )


# Filing a mail


def student(db, query):
    return db.user.find_one({**query, "is_verified": True, "deletion_locked_at": None})


def find_recipient(db, to: Recipient):
    """(address, student or None); (None, None) for nobody we know."""
    if to.user:
        user = student(db, {"_id": ObjectId(to.user)})
    elif to.nickname:
        user = student(db, {"nickname": to.nickname.lower()})
    else:
        assert to.email is not None
        local, _, domain = to.email.rpartition("@")
        user = (
            student(db, {"nickname": local.lower()})
            if domain.lower() == SCHOOL_DOMAIN
            else None
        )
        if not user:
            return to.email, None
    # Staff accounts have no school address.
    if not user or user.get("account_type"):
        return None, None
    return f"{user['nickname']}@{SCHOOL_DOMAIN}", user


def unwanted(db, app_id, sender, key, user):
    """The person stopped these mails, or as a student refuses this app or sender."""
    return bool(
        db.app_mail_blocks.find_one({"_id": key}, {"_id": 1})
        or user
        and (
            not accepts_messages(user)
            or delegated_messages.blocked(db, user["_id"], sender, app_id, None)
        )
    )


def spend_all(state, uses):
    """Count one use of each (name, key, limit, words), or none of them."""
    done = []
    for name, key, limit, words in uses:
        key = f"app-mail:{name}:{key}"
        used = spend_budget(state, key)
        done.append(key)
        if used > limit:
            for spent in done:
                state.redis.incrby("budget:web:" + spent, -1)
            raise Problem(
                429,
                "rate_limited",
                f"At most {limit} {words} a day",
                headers={"Retry-After": str(DAY)},
                retry_after=DAY,
                limit=name,
            )


def invite(ctx, payload: Invite):
    """File one mail. Repeating the last call for a person sends nothing."""
    state, app = ctx.state, ctx.app
    settings = state.settings
    if not app.get("mail_allowed") or not mini_apps.listed(app):
        raise Problem(403, "mail_not_allowed", "This app may not send mail")
    if not ready(settings):
        raise Problem(503, "mail_unavailable", "Mail is not available")
    if payload.kind == "invited":
        if not ctx.user:
            raise Problem(401, "unauthenticated", "The student has not signed in")
        if ctx.shared:
            raise Problem(
                403, "insufficient_scope", "Invitations are not sent from a screen"
            )
    times = check_times(payload)
    check_url(state, app, payload.url)
    try:
        return {"status": file_mail(state, app, ctx.user, payload, *times)}
    except PyMongoError:
        log.exception("An app mail was not filed")
        raise Problem(503, "mail_unavailable", "Mail is not available") from None


def file_mail(state, app, user, payload: Invite, start, end) -> Status:
    db, settings, app_id = state.db, state.settings, app["_id"]
    # A cancellation goes out also in a pause, without the student's words: `letter`.
    speaks = payload.kind != "cancelled"
    paused = Problem(403, "sender_paused", "Your messages are paused for review")
    if speaks and user and delegated_messages.paused(db, user["_id"]):
        raise paused
    email, person = find_recipient(db, payload.to)
    if not email:
        return "skipped"
    key = address_key(settings, email)
    invite_id = keyed(settings, "invite", app_id, payload.event, key)[:16].hex()
    row: Any = db.app_mail_invites.find_one({"_id": invite_id})
    if payload.kind != "invited" and not row:
        return "skipped"
    # A schedule speaks for the student who invited.
    if speaks and row and delegated_messages.paused(db, row["inviter_id"]):
        raise paused
    state_hash = keyed(
        settings,
        *(payload.kind == "cancelled", start.isoformat(), end.isoformat()),
        *(payload.title, payload.place, payload.url),
    ).hex()
    offset = payload.starts_at.utcoffset()
    mail = {
        "app_id": app_id,
        "invite": invite_id,
        "address_key": key,
        "recipient_id": person["_id"] if person else None,
        "kind": payload.kind,
        "title": payload.title,
        "place": payload.place,
        "url": payload.url,
        "language": payload.language or (person or {}).get("language") or "en",
        "offset_s": int(offset.total_seconds()) if offset else 0,
        "starts_at": start,
        "ends_at": end,
        "delete_at": end + KEEP,
    }
    if payload.kind == "reminder":
        if row["cancelled"] or row["starts_at"] != start:
            return "skipped"
        mail |= {
            "_id": f"{invite_id}:r{int(start.timestamp())}",
            "sequence": row["sequence"],
            "inviter_id": row["inviter_id"],
        }
        if known := filed(db, mail):
            return known
    elif row and row["state"] == state_hash:
        # A repeated call. If the first one broke off half-way, this files the mail.
        mail |= {
            "_id": f"{invite_id}:{row['sequence']}",
            "sequence": row["sequence"],
            "inviter_id": row["inviter_id"],
        }
        return filed(db, mail) or enqueue(db, mail)
    sender = user["_id"] if payload.kind == "invited" else row["inviter_id"]
    own = person is not None and person["_id"] == sender
    if (
        payload.kind == "invited"
        and not own
        and not db.app_mail_invites.find_one(
            {"inviter_id": sender, "address_key": key}, {"_id": 1}
        )
    ):
        # Before the next answer, so that nobody can ask about many addresses.
        limit = settings.app_mail_student_daily
        spend_all(state, [("student", sender, limit, "new addresses of one student")])
    if unwanted(db, app_id, sender, key, person):
        return "skipped"
    spend_all(
        state,
        [
            ("address", key, settings.app_mail_address_daily, "mails to one address"),
            ("app", app_id, settings.app_mail_app_daily, "mails of one app"),
        ],
    )
    if payload.kind == "reminder":
        return enqueue(db, mail)
    change = {
        "$set": {
            "inviter_id": sender,
            "state": state_hash,
            "cancelled": payload.kind == "cancelled",
            "starts_at": start,
            "ends_at": end,
            "delete_at": end + KEEP,
        },
        "$inc": {"sequence": 1},
    }
    if payload.kind == "invited":
        change["$setOnInsert"] = {
            "app_id": app_id,
            "event": payload.event,
            "recipient_id": person["_id"] if person else None,
            # A student's address follows from the account.
            "email": None if person else email,
            "address_key": key,
            "created_at": now(),
        }
    try:
        row = db.app_mail_invites.find_one_and_update(
            {"_id": invite_id, "state": {"$ne": state_hash}},
            change,
            upsert=payload.kind == "invited",
            return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError:
        row = None
    if not row:
        # The same call ran beside this one, and it files the mail.
        return "queued"
    return enqueue(
        db,
        mail
        | {
            "_id": f"{invite_id}:{row['sequence']}",
            "sequence": row["sequence"],
            "inviter_id": sender,
        },
    )


def filed(db, mail) -> Status | None:
    row = db.app_mail_queue.find_one({"_id": mail["_id"]}, {"status": 1})
    if not row:
        return None
    return row["status"] if row["status"] in ("sent", "queued") else "skipped"


def enqueue(db, mail) -> Status:
    stamp = now()
    try:
        db.app_mail_queue.insert_one(
            {
                **mail,
                "status": "queued",
                "attempts": 0,
                "created_at": stamp,
                "next_attempt_at": stamp,
            }
        )
    except DuplicateKeyError:
        pass
    return "queued"


# The letter


def harmless(value):
    """The same words, which mail software does not turn into a link or decode."""
    return re.sub(r"(?<=[.:/@])(?=\S)|(?<==)(?=\?)", "\u200b", value)


def local_times(start, end, offset_s, campus):
    """As the app gave them; times in UTC become those of the inviter's campus."""
    shift = timedelta(seconds=offset_s)
    if not offset_s and (zone := campus_zone(campus)):
        shift = start.astimezone(zone).utcoffset()
    minutes = int(shift.total_seconds() // 60)
    hours, rest = divmod(abs(minutes), 60)
    zone_name = "UTC" + ("−" if minutes < 0 else "+") + str(hours)
    zone_name += f":{rest:02}" if rest else ""
    first, last = start + shift, end + shift
    until = f"{last:%H:%M}" if first.date() == last.date() else f"{last:%d.%m.%Y %H:%M}"
    return f"{first:%d.%m.%Y %H:%M}–{until} ({zone_name})"


def ics_text(value):
    return re.sub(r"([\\;,])", r"\\\1", value)


def fold(line):
    """RFC 5545: at most 75 octets a line, never inside a character."""
    lines, current = [], b""
    for char in line:
        raw = char.encode()
        if len(current) + len(raw) > 75:
            lines.append(current)
            current = b" "
        current += raw
    return b"\r\n".join([*lines, current])


def calendar(settings, row, mail, email, summary, place, description):
    cancelled = mail["kind"] == "cancelled"
    stamp = "%Y%m%dT%H%M%SZ"
    sender = parseaddr(settings.smtp_sender)[1]
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//21ID//Invitations//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:" + ("CANCEL" if cancelled else "REQUEST"),
        "BEGIN:VEVENT",
        f"UID:{row['_id']}@21id.uz",
        f"SEQUENCE:{mail['sequence'] - 1}",
        f"DTSTAMP:{mail['created_at']:{stamp}}",
        f"DTSTART:{mail['starts_at']:{stamp}}",
        f"DTEND:{mail['ends_at']:{stamp}}",
        "SUMMARY:" + ics_text(summary),
        "DESCRIPTION:" + ics_text(description),
        *(["LOCATION:" + ics_text(place)] if place else []),
        *(["URL:" + mail["url"]] if mail["url"] and not cancelled else []),
        f"ORGANIZER;CN=21ID:mailto:{sender}",
        f"ATTENDEE;ROLE=REQ-PARTICIPANT;RSVP=FALSE:mailto:{email}",
        "STATUS:" + ("CANCELLED" if cancelled else "CONFIRMED"),
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return b"\r\n".join(fold(line) for line in lines) + b"\r\n"


def compose(settings, row, mail, email, app, inviter):
    words: dict[str, Any] = MAIL[mail["language"] if mail["language"] in MAIL else "en"]
    if mail["recipient_id"] == mail["inviter_id"]:
        # The student's own booking.
        own = words["own"]
        words = {**words, **own, "subject": {**words["subject"], **own["subject"]}}
    app_name = " ".join(app["name"].split())[:60]
    title, place = harmless(mail["title"]), harmless(mail["place"])
    names = {"who": inviter["nickname"], "app": harmless(app_name)}
    subject = words["subject"][mail["kind"]].format(**names, title=title)
    intro = words["intro"][mail["kind"]].format(
        who=inviter["nickname"], app=harmless(app_name)
    )
    when = local_times(
        mail["starts_at"],
        mail["ends_at"],
        mail["offset_s"],
        (inviter.get("campus") or {}).get("short_name"),
    )
    facts = [(words["when"], when)]
    if place:
        facts.append((words["where"], place))
    url = "" if mail["kind"] == "cancelled" else mail["url"]
    stop = (
        settings.portal_origin + STOP_PATH + stop_token(settings, mail["address_key"])
    )
    text = [intro, title, "\n".join(f"{name}: {value}" for name, value in facts)]
    if url:
        text += [f"{words['open']}:\n{url}", words["personal"]]
    why = words["why"].format(app=harmless(app_name))
    text.append(f"{why}\n{words['stop']}: {stop}")

    message = EmailMessage()
    message["To"] = Address(addr_spec=email)
    message["From"] = settings.smtp_sender
    message["Subject"] = subject if len(subject) <= SUBJECT else subject[:SUBJECT] + "…"
    message["Date"] = format_datetime(mail["created_at"])
    # The same one when a broken connection makes us send again.
    domain = parseaddr(settings.smtp_sender)[1].rpartition("@")[2]
    message["Message-ID"] = f"<{mail['_id'].replace(':', '.')}@{domain}>"
    message["Auto-Submitted"] = "auto-generated"
    message["List-Unsubscribe"] = f"<{stop}>"
    message["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    message.set_content("\n\n".join(text))
    message.add_alternative(
        page(words, intro, title, facts, url, why, stop), subtype="html"
    )
    message.add_attachment(
        calendar(settings, row, mail, email, title, place, f"{intro} {url}".strip()),
        maintype="text",
        subtype="calendar",
        filename="invite.ics",
        params={
            "method": "CANCEL" if mail["kind"] == "cancelled" else "REQUEST",
            "charset": "utf-8",
        },
    )
    return message


def page(words, intro, title, facts, url, why, stop):
    rows = "".join(
        f'<p style="margin:4px 0"><b>{escape(name)}:</b> {escape(value)}</p>'
        for name, value in facts
    )
    button = (
        f'<p style="margin:24px 0"><a href="{escape(url)}" style="background:#0a6fbd;'
        "color:#fff;border-radius:8px;padding:12px 20px;text-decoration:none;"
        f'font-weight:700">{escape(words["open"])}</a></p>'
        f"<p>{escape(words['personal'])}</p>"
        if url
        else ""
    )
    return (
        '<div style="font:16px/1.5 Manrope,Arial,sans-serif;max-width:520px">'
        f'<p>{escape(intro)}</p><h1 style="font-size:22px">{escape(title)}</h1>'
        f'{rows}{button}<p style="font-size:13px;color:#666">{escape(why)} '
        f'<a href="{escape(stop)}">{escape(words["stop"])}</a></p></div>'
    )


# The worker


def claim(db):
    stamp = now()
    return db.app_mail_queue.find_one_and_update(
        {"status": "queued", "next_attempt_at": {"$lte": stamp}},
        {"$set": {"next_attempt_at": stamp + LEASE}, "$inc": {"attempts": 1}},
        sort=[("next_attempt_at", 1)],
        return_document=ReturnDocument.AFTER,
    )


def finish(db, mail, status):
    """What is left of a finished mail says nothing about anybody."""
    db.app_mail_queue.update_one(
        {"_id": mail["_id"]},
        {
            "$set": {"status": status, "finished_at": now()},
            "$unset": {"title": "", "place": "", "url": ""},
        },
    )


def letter(state, mail):
    """The message, or None when it must not go any more."""
    db = state.db
    row = db.app_mail_invites.find_one({"_id": mail["invite"]})
    app = mini_apps.mini_app(db, mail["app_id"])
    inviter = student(db, {"_id": mail["inviter_id"]})
    if not row or not inviter or not app:
        return None
    if not app.get("mail_allowed") or not mini_apps.listed(app):
        return None
    # A newer state is on its way; an older one must not arrive after it.
    if mail["kind"] == "reminder":
        if row["cancelled"] or row["starts_at"] != mail["starts_at"]:
            return None
    elif row["sequence"] != mail["sequence"]:
        return None
    if mail["kind"] != "cancelled" and mail["ends_at"] <= now():
        return None
    person = None
    if row["recipient_id"]:
        person = student(db, {"_id": row["recipient_id"]})
        if not person:
            return None
    if unwanted(db, app["_id"], inviter["_id"], row["address_key"], person):
        return None
    if delegated_messages.paused(db, inviter["_id"]):
        if mail["kind"] != "cancelled":
            return None
        mail = {**mail, "title": " ".join(app["name"].split())[:60], "place": ""}
    email = f"{person['nickname']}@{SCHOOL_DOMAIN}" if person else row["email"]
    return compose(state.settings, row, mail, email, app, inviter)


class ServerAway(Exception):
    """No mail can go now; the message is the name of the error."""


def answers(error):
    """The codes the server gave for this mail; none when the server is the problem."""
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        codes = [code for code, _ in error.recipients.values()]
    elif isinstance(error, (smtplib.SMTPDataError, smtplib.SMTPSenderRefused)):
        codes = [error.smtp_code]
    else:
        return []
    # 421: the server is closing, whatever the mail.
    return [] if 421 in codes else codes


def run_one(state):
    """Handle the next mail that is due: "sent", "done" without a mail server's yes, or
    None when there is none. Raises `ServerAway` when trying others is no use."""
    db = state.db
    if (
        not ready(state.settings)
        or not mail_budget.room(state)
        or not (mail := claim(db))
    ):
        return None
    try:
        message = letter(state, mail)
        if message is None:
            finish(db, mail, "skipped")
            return "done"
        mail_budget.spend(state)
        transmit(state.settings, message)
    except PyMongoError:
        raise
    except (OSError, smtplib.SMTPException) as error:
        over = now() - mail["created_at"] > GIVE_UP
        if codes := answers(error):
            try_again(db, mail, error, over or min(codes) >= 500)
            return "done"
        if over:
            finish(db, mail, "failed")
        else:
            # Behind the others, and not counted: this was no try of the mail.
            db.app_mail_queue.update_one(
                {"_id": mail["_id"]},
                {"$set": {"next_attempt_at": now()}, "$inc": {"attempts": -1}},
            )
        raise ServerAway(type(error).__name__) from None
    except Exception as error:
        # One letter that cannot be written must not hold up the others.
        try_again(db, mail, error, mail["attempts"] >= MAX_ATTEMPTS)
        return "done"
    finish(db, mail, "sent")
    return "sent"


def try_again(db, mail, error, over):
    # Never the error's own text: a mail server repeats the address in it.
    log.warning("An app mail failed: %s", type(error).__name__)
    if over:
        finish(db, mail, "failed")
        return
    wait = min(timedelta(minutes=2 ** min(mail["attempts"] - 1, 10)), LONGEST_WAIT)
    db.app_mail_queue.update_one(
        {"_id": mail["_id"]}, {"$set": {"next_attempt_at": now() + wait}}
    )


def erase(db, query):
    """Delete invitations with their queue; False while the role may not."""
    try:
        db.app_mail_invites.delete_many(query)
        db.app_mail_queue.delete_many(query)
    except OperationFailure as error:
        if error.code != UNAUTHORIZED:
            raise
        log.error("App mail was not erased, no right on its collections; kept to retry")
        return False
    return True


def cleanup(db):
    """What the expiry indexes do, for when they could not be created."""
    db.app_mail_invites.delete_many({"delete_at": {"$lte": now()}})
    db.app_mail_queue.delete_many({"delete_at": {"$lte": now()}})


async def loop(state, stopped):
    cleaned, away = float("-inf"), 0
    while not stopped.is_set():
        pause = PAUSE
        try:
            if time.monotonic() - cleaned > CLEANUP_EVERY:
                cleaned = time.monotonic()
                await asyncio.to_thread(cleanup, state.db)
            while not stopped.is_set() and (
                result := await asyncio.to_thread(run_one, state)
            ):
                if result == "sent":
                    away = 0
        except ServerAway as error:
            pause = min(FIRST_AWAY * 2**away, LONGEST_AWAY)
            away += 1
            log.warning("No mail server (%s); next try in %d min", error, pause // 60)
        except Exception:
            log.exception("The mail worker failed")
        try:
            await asyncio.wait_for(stopped.wait(), timeout=pause)
        except TimeoutError:
            pass


# "Do not send me these"


def stop_page(request, done):
    locale = language(request.headers.get("accept-language", ""))
    words = STOP_TEXT[locale]
    title, text = (words["done"], words["done_text"]) if done else words["ask"]
    form = (
        ""
        if done
        else f'<form method="post"><button>{escape(words["button"])}</button></form>'
    )
    return HTMLResponse(
        STOP_PAGE.format(
            lang=LANGUAGES[locale], title=escape(title), text=escape(text), form=form
        ),
        headers={
            "Content-Security-Policy": CSP.replace(
                "form-action 'none'", "form-action 'self'"
            ),
            "Referrer-Policy": "no-referrer",
            "X-Robots-Tag": "noindex",
        },
    )


Token = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{38}$")]


def signed_key(request, token):
    key = stop_key(request.app.state.settings, token)
    if not key:
        raise HTTPException(404, "Not found")
    return key


@router.get(STOP_PATH + "{token}", include_in_schema=False)
def ask_stop(token: Token, request: Request):
    """Opening the link changes nothing: mail scanners open every link."""
    signed_key(request, token)
    return stop_page(request, False)


@router.post(STOP_PATH + "{token}", include_in_schema=False)
def stop(token: Token, request: Request):
    """The button of the page, and the one of mail programs (RFC 8058)."""
    key = signed_key(request, token)
    db = request.app.state.db
    added = db.app_mail_blocks.update_one(
        {"_id": key}, {"$setOnInsert": {"at": now()}}, upsert=True
    )
    db.app_mail_queue.delete_many({"address_key": key})
    db.app_mail_invites.delete_many({"address_key": key})
    if added.upserted_id:
        security_events.write(db, action="app.mail.stop", request=None)
    return stop_page(request, True)
