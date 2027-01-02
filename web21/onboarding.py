"""School email, account creation and one-use handoffs."""

import hashlib
import hmac
import re
import secrets
import smtplib
import ssl
from contextlib import suppress
from datetime import timedelta
from email.message import EmailMessage
from uuid import uuid4

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from redis.exceptions import RedisError

from . import face_engine, geoip, security_events
from .cards import is_staff
from .client_ip import address_scale, client_ip, ip_group
from .mini_state import end_mini
from .sessions import (
    attach,
    current,
    device_label,
    end_trust,
    now,
    require_recent,
    revoke_cli,
    session,
)

router = APIRouter(prefix="/api")
FLOW_COOKIE = "__Host-21flow"
DAY = 86400
# Email codes per day. A stranger can only spend their own address's share of an
# account. Addresses are shared behind campus NAT, so theirs are high.
SENDS_PER_SOURCE = 10
SENDS_PER_NICKNAME = 40
SENDS_PER_IP = 100
FAILURES_PER_SOURCE = 25
# Codes asked through the bot by the Telegram account the student has connected.
SENDS_PER_LINKED_TELEGRAM = 10
# How long "Connect Telegram?" stays open after signing in.
OFFER = timedelta(minutes=5)
SCHOOL_DOMAIN = "student.21-school.ru"
# Set while a sign-in code is on its way; bulk mail waits for its turn meanwhile.
CODE_SENT_KEY = "mail:code-sent"
# Start the expiry together with the counter, so it can never be left without one.
SPEND = (
    "local used = redis.call('INCR', KEYS[1]) "
    "if used == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end "
    "return used"
)


def digest(value: str):
    return hashlib.sha256(value.encode()).hexdigest()


class Nickname(BaseModel):
    nickname: str = Field(pattern=r"^[a-zA-Z]{1,8}$")


class Attempt(BaseModel):
    id: str = Field(pattern=r"^[a-f0-9-]{36}$")


class Code(Attempt):
    code: str = Field(pattern=r"^[0-9]{6}$")


class Challenge(BaseModel):
    challenge: str = Field(min_length=1, max_length=8192)


def busy(seconds):
    """`retry_after` is the longest wait: the whole window."""
    return HTTPException(
        429,
        {
            "code": "rate_limited",
            "message": "Please wait before trying again.",
            "retry_after": seconds,
        },
    )


def limited(state, key, seconds):
    if getattr(state, "synthetic_demo", False):
        return
    try:
        ok = state.redis.set("rl:web:" + key, "1", nx=True, ex=seconds)
    except RedisError:
        raise HTTPException(503, "Sign-in temporarily unavailable") from None
    if not ok:
        raise busy(seconds)


def limited_address(state, name, address, seconds):
    """`limited` per network address; a campus address gets more uses, not none."""
    key = name + ":" + digest(ip_group(address))
    scale = address_scale(state.settings, address)
    if scale == 1:
        limited(state, key, seconds)
    elif spend_budget(state, key, seconds) > scale:
        raise busy(seconds)


def check_budget(state, key, limit):
    """Refuse once `limit` uses of `key` were spent in the current window."""
    if getattr(state, "synthetic_demo", False):
        return
    try:
        used = state.redis.get("budget:web:" + key)
    except RedisError:
        raise HTTPException(503, "Sign-in temporarily unavailable") from None
    if used and int(used) >= limit:
        raise HTTPException(
            429,
            {
                "code": "sign_in_budget_spent",
                "message": "Too many attempts. Use another sign-in method.",
            },
        )


def spend_budget(state, key, window=DAY):
    """Atomically count one use and return the total in the current window."""
    if getattr(state, "synthetic_demo", False):
        return 0
    try:
        return state.redis.eval(SPEND, 1, "budget:web:" + key, window)
    except RedisError:
        raise HTTPException(503, "Sign-in temporarily unavailable") from None


def begin(request, response, nickname, method, **extra):
    binding = secrets.token_urlsafe(32)
    response.set_cookie(
        FLOW_COOKIE, binding, secure=True, httponly=True, samesite="lax", max_age=600
    )
    row = {
        "_id": str(uuid4()),
        "nickname": nickname,
        "binding": digest(binding),
        "method": method,
        "state": "new",
        "expires_at": now() + timedelta(minutes=5),
        **extra,
    }
    request.app.state.db.web_logins.insert_one(row)
    return row


def match(request, key, state="new"):
    return {
        "_id": key,
        "binding": digest(request.cookies.get(FLOW_COOKIE, "")),
        "state": state,
        "expires_at": {"$gt": now()},
    }


# (subject, body) of the sign-in code, worded like the bot's.
CODE_EMAIL = {
    "en": (
        "21ID sign-in code",
        "Your 21ID sign-in code: {code}\n\nIt expires in five minutes. Never share this code. If you didn't try to sign in, ignore this email.",
    ),
    "ru": (
        "Код входа 21ID",
        "Ваш код входа 21ID: {code}\n\nОн действует пять минут. Никому не сообщайте этот код. Если вы не пытались войти, проигнорируйте письмо.",
    ),
    "uz": (
        "21ID kirish kodi",
        "21ID kirish kodingiz: {code}\n\nU besh daqiqa amal qiladi. Bu kodni hech kimga bermang. Agar kirishga urinmagan bo‘lsangiz, xatga e’tibor bermang.",
    ),
    "uz_new": (
        "21ID kiriş kodi",
        "21ID kiriş kodingiz: {code}\n\nU beş daqiqa amal qiladi. Bu kodni heç kimga bermang. Agar kirişga urinmagan bölsangiz, xatga e’tibor bermang.",
    ),
    "tg": (
        "Рамзи воридшавии 21ID",
        "Рамзи воридшавии 21ID-и шумо: {code}\n\nОн панҷ дақиқа амал мекунад. Ин рамзро ба ҳеҷ кас надиҳед. Агар шумо ворид шудан нахостаед, номаро нодида гиред.",
    ),
}


CODE_PLACE = {
    "en": "Approximate place: {place}. A VPN or mobile network can show another city.",
    "ru": "Примерное место: {place}. VPN или мобильная сеть могут показывать другой город.",
    "uz": "Taxminiy joy: {place}. VPN yoki mobil tarmoq boshqa shaharni ko‘rsatishi mumkin.",
    "uz_new": "Taxminiy joy: {place}. VPN yoki mobil tarmoq boşqa şaharni körsatişi mumkin.",
    "tg": "Ҷойи тахминӣ: {place}. VPN ё шабакаи мобилӣ метавонад шаҳри дигарро нишон диҳад.",
}
# Added to codes asked for through the bot: which Telegram account asked.
CODE_LINKS = {
    "en": "The request was confirmed by Telegram {telegram}. If that is not your Telegram, do not enter the code.",
    "ru": "Запрос подтверждён из Telegram {telegram}. Если это не ваш Telegram, не вводите код.",
    "uz": "So‘rov {telegram} Telegram akkauntidan tasdiqlangan. Agar bu sizning Telegramingiz bo‘lmasa, kodni kiritmang.",
    "uz_new": "Sörov {telegram} Telegram akkauntidan tasdiqlangan. Agar bu sizning Telegramingiz bölmasa, kodni kiritmang.",
    "tg": "Дархост аз Telegram {telegram} тасдиқ шудааст. Агар ин Telegram-и шумо набошад, рамзро ворид накунед.",
}


# Added before it: who is signing in.
CODE_BROWSER = {
    "en": "Somebody is signing in on a new browser: {browser}. Never share this code with anyone. If it is not you, do not enter it.",
    "ru": "Кто-то входит в новом браузере: {browser}. Никому не сообщайте этот код. Если это не вы, не вводите его.",
    "uz": "Kimdir yangi brauzerda kirmoqda: {browser}. Bu kodni hech kimga bermang. Agar bu siz bo‘lmasangiz, uni kiritmang.",
    "uz_new": "Kimdir yangi brauzerda kirmoqda: {browser}. Bu kodni heç kimga bermang. Agar bu siz bölmasangiz, uni kiritmang.",
    "tg": "Касе дар браузери нав ворид мешавад: {browser}. Ин рамзро ба ҳеҷ кас надиҳед. Агар ин шумо набошед, онро ворид накунед.",
}


def send_email(
    settings, nickname, code, language=None, telegram="", browser="", place=""
):
    language = language if language in CODE_EMAIL else "en"
    subject, body = CODE_EMAIL[language]
    body = body.format(code=code)
    if browser:
        body += "\n\n" + CODE_BROWSER[language].format(browser=browser)
    if place:
        body += "\n" + CODE_PLACE[language].format(place=place)
    if telegram:
        body += "\n\n" + CODE_LINKS[language].format(telegram=telegram)
    deliver(settings, nickname, subject, body)


def language_of(db, nickname):
    """The language chosen in 21ID; None for a student who has no account yet."""
    user = db.user.find_one({"nickname": nickname}, {"language": 1}) or {}
    return user.get("language")


def require_school_email(nickname):
    """A staff handle has no school address. The shape decides, so existence stays private."""
    if re.match(r"(?:adm|sup)_", nickname, re.IGNORECASE):
        raise HTTPException(
            409,
            {
                "code": "no_school_email",
                "message": "This account has no school email. Use Telegram or a passkey.",
            },
        )


def transmit(settings, message, on_data=None):
    """Hand one message to the mail server; raises OSError or SMTPException.

    `on_data` is called when the message itself starts to leave."""
    accepted = False
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=8) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(settings.smtp_login, settings.smtp_password)
            if on_data:
                data = smtp.data
                smtp.data = lambda msg: (on_data(), data(msg))[1]
            smtp.send_message(message)
            accepted = True
    except OSError, smtplib.SMTPException:
        # The server has taken the mail: a botched goodbye must not send it again.
        if not accepted:
            raise


def deliver(settings, nickname, subject, body):
    """The way out for 21ID's own email to a school address."""
    require_school_email(nickname)
    message = EmailMessage()
    message["To"] = f"{nickname}@{SCHOOL_DOMAIN}"
    message["From"] = settings.smtp_sender
    message["Subject"] = subject
    message.set_content(body)
    try:
        transmit(settings, message)
    except OSError, smtplib.SMTPException:
        raise HTTPException(503, "Email delivery is unavailable") from None


LINK_NOTICE = """A link to connect Telegram to your 21ID account was just created.
Если это были не вы, откройте 21ID, завершите все сеансы и напишите в поддержку.

EN: If this was not you, open 21ID, end all sessions and contact support.
UZ: Agar bu siz bo‘lmasangiz, 21ID’ni oching, barcha seanslarni yakunlang va yordamga yozing.
УЗ: Агар бу сиз бўлмасангиз, 21ID’ни очинг, барча сеансларни якунланг ва ёрдамга ёзинг.
TG: Агар ин шумо набудед, 21ID-ро кушоед, ҳамаи сеансҳоро ба анҷом расонед ва ба дастгирӣ нависед.
"""


def mac(state, key, code):
    return hmac.digest(state.otp_secret, (key + ":" + code).encode(), "sha256").hex()


def record_event(db, nick, event, outcome):
    user = db.user.find_one({"nickname": nick}, {"_id": 1})
    if user:
        db.student_events.insert_one(
            dict(subject=user["_id"], event=event, at=now(), outcome=outcome)
        )


@router.post("/email/start")
def start(payload: Nickname, request: Request, response: Response):
    return send_code(request, response, payload.nickname.lower(), "email")


def send_code(
    request,
    response,
    nick,
    method,
    *,
    own_telegram=False,
    browser="",
    place="",
    **extra,
):
    """Mail a one-use code; `method` ties it to its purpose.

    `own_telegram` spends the small budget of the student's connected Telegram instead
    of the one anybody who knows the nickname can use up.
    """
    require_school_email(nick)
    state = request.app.state
    cfg = state.settings
    demo = getattr(state, "synthetic_demo", False)
    if not demo and not (
        cfg.smtp_host
        and cfg.smtp_sender
        and cfg.smtp_login
        and cfg.smtp_password
        and len(cfg.otp_key) >= 32
    ):
        raise HTTPException(503, "School email sign-in is not configured")
    address = client_ip(request)
    source = digest(ip_group(address))
    check_budget(state, f"email-fail:{nick}:{source}", FAILURES_PER_SOURCE)
    sends = (
        (("email-send-telegram:" + nick, SENDS_PER_LINKED_TELEGRAM),)
        if own_telegram
        else (
            (f"email-send:{nick}:{source}", SENDS_PER_SOURCE),
            ("email-send:" + nick, SENDS_PER_NICKNAME),
            ("email-send-ip:" + source, SENDS_PER_IP * address_scale(cfg, address)),
        )
    )
    for key, limit in sends:
        check_budget(state, key, limit)
    # The address first: its refusal must not use up the nickname's turn.
    limited_address(state, "email-ip", address, 3)
    limited(state, f"email:{nick}:{source}", 60)
    for key, _ in sends:
        spend_budget(state, key)
    row = begin(request, response, nick, method, tries=5, **extra)
    code = f"{secrets.randbelow(1000000):06d}"
    state.db.web_logins.update_one(
        {"_id": row["_id"]}, {"$set": {"mac": mac(state, row["_id"], code)}}
    )
    if demo:
        return {"id": row["_id"], "demo_code": code}
    with suppress(RedisError):
        state.redis.set(CODE_SENT_KEY, "1", ex=5)
    try:
        send_email(
            cfg,
            nick,
            code,
            language_of(state.db, nick),
            extra.get("telegram_label", ""),
            browser,
            place,
        )
    except HTTPException:
        record_event(state.db, nick, "email.delivery", "failed")
        raise
    record_event(state.db, nick, "email.delivery", "sent")
    return {"id": row["_id"]}


def complete(request, response, row):
    db = request.app.state.db
    user = db.user.find_one({"nickname": row["nickname"], "is_verified": True})
    if not user:
        if getattr(request.app.state, "synthetic_demo", False):
            db.user.update_one(
                {"nickname": row["nickname"]},
                {
                    "$setOnInsert": {
                        "is_verified": True,
                        "campus": {"short_name": "Tashkent"},
                        "wave_name": "24_03_TAS",
                    }
                },
                upsert=True,
            )
        else:
            db.web_onboarding.insert_one(
                {
                    "_id": row["_id"],
                    "nickname": row["nickname"],
                    "status": "pending",
                    "created_at": now(),
                    "expires_at": now() + timedelta(minutes=5),
                }
            )
    db.web_logins.update_one(
        {"_id": row["_id"]},
        {
            "$set": {"state": "waiting", "expires_at": now() + timedelta(minutes=5)},
            "$unset": {"mac": ""},
        },
    )
    return status(Attempt(id=row["_id"]), request, response)


@router.post("/email/verify")
def verify(payload: Code, request: Request, response: Response):
    row = check_code(request, payload, "email")
    if not request.app.state.db.web_logins.update_one(
        match(request, payload.id), {"$set": {"state": "verified"}}
    ).modified_count:
        raise HTTPException(410, "Code already used")
    return complete(request, response, row)


def check_code(request, payload, method):
    """The matching challenge, or a refusal that says how many tries are left."""
    state = request.app.state
    query = {**match(request, payload.id), "method": method, "tries": {"$gt": 0}}
    address = client_ip(request)
    # A valid challenge is bounded by its own `tries`, so a correct code is never
    # refused for failures elsewhere; the nickname+IP budget stops new challenges.
    row = state.db.web_logins.find_one_and_update(query, {"$inc": {"tries": -1}})
    if not row or not hmac.compare_digest(
        row["mac"], mac(state, payload.id, payload.code)
    ):
        if not row:
            # An unknown id guesses nothing: throttle it, never charge the shared address.
            limited_address(state, "email-unknown", address, 1)
            own = {k: v for k, v in query.items() if k not in ("expires_at", "tries")}
            if state.db.web_logins.find_one(own, {"_id": 1}):
                raise HTTPException(
                    410,
                    {
                        "code": "email_code_expired",
                        "message": "This code no longer works. Request a new one.",
                    },
                )
        else:
            source = digest(ip_group(address))
            spend_budget(state, f"email-fail:{row['nickname']}:{source}")
            record_event(state.db, row["nickname"], "email.verify", "failed")
            user = state.db.user.find_one({"nickname": row["nickname"]}, {"_id": 1})
            security_events.write(
                state.db,
                action="auth.signin",
                outcome="failed",
                subject_id=user["_id"] if user else None,
                request=request,
                method="email",
            )
        raise HTTPException(
            400,
            {
                "code": "email_code_invalid",
                "message": "Invalid or expired code",
                "attempts_left": row["tries"] - 1 if row else 0,
            },
        )
    return row


@router.post("/email/status")
def status(payload: Attempt, request: Request, response: Response):
    db = request.app.state.db
    query = match(request, payload.id, "waiting")
    row = db.web_logins.find_one(query)
    if not row:
        raise HTTPException(410, "Sign-in expired")
    job = db.web_onboarding.find_one({"_id": payload.id})
    if job and job["status"] == "failed":
        raise HTTPException(403, "School 21 could not verify this student")
    if job and job["status"] != "ready":
        return {"status": "pending"}
    user = db.user.find_one({"nickname": row["nickname"], "is_verified": True})
    if not user or (job and user["_id"] != job["subject"]):
        raise HTTPException(403, "Account unavailable")
    if not db.web_logins.find_one_and_delete(query):
        raise HTTPException(410, "Sign-in already completed")
    if row["method"] == "face":
        if not db.web_profiles.find_one(
            {
                "_id": user["_id"],
                "face_generation": row["generation"],
                "face_reference": {"$exists": True},
            }
        ):
            raise HTTPException(410, "Face ID enrollment changed")
    record_event(db, user["nickname"], row["method"] + ".verify", "verified")
    credential = (
        f"face:{row['generation']}" if row["method"] == "face" else row["method"]
    )
    # A face never confirms anything and gives no trust.
    attach(
        request,
        response,
        user,
        credential,
        session(request),
        proof="trust" if row["method"] == "email" else None,
    )
    answer = {"status": "ready"}
    if request.state.new_device and row["method"] == "email":
        notify_sign_in(request, user)
    if key := row.get("telegram_request"):
        answer.update(offer_telegram(request, user, key))
    return answer


def notify_sign_in(request, user):
    """Tell the student in Telegram about a browser that is new to the account."""
    address = client_ip(request)
    city, country = geoip.locate(request.app.state.settings, address)
    request.app.state.db.web_delivery_outbox.insert_one(
        {
            "_id": str(uuid4()),
            "kind": "signin_notice",
            "subject": user["_id"],
            "app_name": "21ID Web",
            "device": device_label(request.headers.get("user-agent", "")),
            "city": city,
            "country": country,
            "ip": address,
            "status": "pending",
            "created_at": now(),
        }
    )


def offer_telegram(request, user, key):
    """Note which session the request opened and whether Telegram can be offered to it."""
    db = request.app.state.db
    session_id = request.state.device_id
    row = db.web_telegram_signins.find_one_and_update(
        {"_id": key},
        {
            "$set": {
                "session": session_id,
                "subject": user["_id"],
                # What "This was not me" compares with.
                "signed_at": now(),
                "had_telegram": user.get("telegram_id"),
                "purge_at": now() + timedelta(hours=1),
            }
        },
    )
    if row:
        # Decided now, never later: may this Telegram account undo everything, or only
        # this session? It must be the connected one, or one the bot itself verified
        # for this nickname.
        full = user.get("telegram_id") == row.get("telegram_id") is not None or bool(
            row.get("registered") and row["nickname"] == user["nickname"]
        )
        db.web_telegram_signins.update_one({"_id": key}, {"$set": {"full": full}})
    if row and row["state"] == "denied":
        # "This was not me" was pressed while the code was being checked.
        member = "members." + str(user["_id"])
        db.web_devices.update_one({"_id": session_id}, {"$unset": {member: ""}})
        db.web_devices.delete_one({"_id": session_id, "members": {}})
        raise HTTPException(
            410,
            {
                "code": "telegram_signin_expired",
                "message": "This request has expired.",
            },
        )
    answer = _offer(db, row, user)
    offered = answer["telegram"] == "offer"
    # The request is used up, unless "Connect Telegram?" is still to be answered.
    db.web_telegram_signins.update_one(
        {"_id": key, "state": {"$ne": "denied"}},
        {
            "$set": {"state": "offered", "offer_until": now() + OFFER}
            if offered
            else {"state": "done"}
        },
    )
    return answer


def _offer(db, row, user):
    telegram = row and row.get("telegram_id")
    if telegram and user.get("telegram_id"):
        return {
            "telegram": "linked" if user["telegram_id"] == telegram else "other_linked"
        }
    if (
        not row
        or row["state"] != "confirmed"
        or row["nickname"] != user["nickname"]
        or db.user.find_one({"telegram_id": telegram}, {"_id": 1})
    ):
        return {"telegram": "not_linked"}
    return {"telegram": "offer", "telegram_username": row["telegram_username"]}


def warn_of_link(state, user):
    """Tell the school address, which a stolen portal session does not control."""
    cfg = state.settings
    if (
        is_staff(user)
        or getattr(state, "synthetic_demo", False)
        or not getattr(cfg, "smtp_host", "")
    ):
        return
    try:
        deliver(cfg, user["nickname"], "21ID: Telegram is being linked", LINK_NOTICE)
    except HTTPException:
        record_event(state.db, user["nickname"], "telegram.link_notice", "failed")


@router.post("/telegram-link")
def link(request: Request):
    user = require_recent(request)
    if user.get("telegram_id"):
        raise HTTPException(409, "Telegram is already linked")
    state = request.app.state
    limited(state, "link:" + str(user["_id"]), 10)
    token = secrets.token_urlsafe(32)
    expires = now() + timedelta(minutes=3)
    try:
        revoke_cli(state, user["_id"])
    except httpx.HTTPError:
        raise HTTPException(502, "Cannot end CLI access. Try again.") from None
    end_mini(state.db, user_id=user["_id"])
    # A new factor: other browsers must prove themselves again.
    end_trust(state.db, user["_id"], keep=request.state.device_id)
    state.db.web_links.delete_many({"subject": user["_id"]})
    state.db.web_links.insert_one(
        {"_id": digest(token), "subject": user["_id"], "expires_at": expires}
    )
    warn_of_link(state, user)
    security_events.write(
        state.db,
        action="auth.recovery.telegram_link",
        actor_id=user["_id"],
        subject_id=user["_id"],
        request=request,
    )
    url = f"https://t.me/{state.settings.bot_username}?start=link_{token}"
    return {"url": url, "expires_at": expires}


@router.get("/login-info")
def login_info(challenge: str, request: Request):
    try:
        result = (
            request.app.state.hydra.get(
                "/admin/oauth2/auth/requests/login",
                params={"login_challenge": challenge},
            )
            .raise_for_status()
            .json()
        )
        client = result["client"]
        return {
            "name": client["client_name"],
            # The portal's own sign-in: no handoff, the session is all it needs.
            "first_party": client.get("client_id")
            == request.app.state.settings.portal_client_id,
        }
    except httpx.HTTPError, KeyError, ValueError:
        raise HTTPException(410, "Login request expired") from None


@router.post("/handoff")
def handoff(payload: Challenge, request: Request):
    device, _, user = current(request)
    member = device["members"][str(user["_id"])]
    method, _, credential_id = (
        member.partition(":") if isinstance(member, str) else ("telegram", "", "")
    )
    if method == "face" and not face_engine.available(request.app.state.settings):
        raise HTTPException(
            503, "Face ID is unavailable. Use school email or Telegram."
        )
    login_info(payload.challenge, request)
    token = secrets.token_urlsafe(32)
    browser = request.cookies.get("__Host-21id_portal") or request.cookies.get(
        "21id_portal"
    )
    hardware = method in {"passkey", "id_card"}
    # When the student really signed in; omitted if this device cannot tell.
    signed = (device.get("signed_at") or {}).get(str(user["_id"]))
    old = device.get("face_reauth") or {}
    # Older sessions kept one time for every method; a face one proves nothing.
    if not signed and method != "face" and old.get("subject") == user["_id"]:
        signed = old["at"]
    if hardware and not browser:
        raise HTTPException(403, "Start sign-in again from your application")
    request.app.state.db.web_handoffs.insert_one(
        {
            "_id": digest(token),
            "subject": user["_id"],
            "challenge": payload.challenge,
            "method": method,
            **({"auth_time": signed} if signed else {}),
            **(
                {"credential_id": credential_id} if hardware or method == "face" else {}
            ),
            **(
                {"browser": digest((browser or "") + payload.challenge)}
                if hardware
                else {}
            ),
            "expires_at": now() + timedelta(seconds=45),
        }
    )
    security_events.write(
        request.app.state.db,
        action="auth.handoff",
        actor_id=user["_id"],
        subject_id=user["_id"],
        request=request,
        method=method,
    )
    return {"token": token}
