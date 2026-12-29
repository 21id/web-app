"""School email, account creation and one-use handoffs."""

import hashlib
import hmac
import secrets
import smtplib
import ssl
from datetime import timedelta
from email.message import EmailMessage
from uuid import uuid4

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from redis.exceptions import RedisError

from . import face_engine, security_events
from .client_ip import address_scale, client_ip, ip_group
from .mini_state import end_mini
from .sessions import attach, current, now, require_recent, revoke_cli, session

router = APIRouter(prefix="/api")
FLOW_COOKIE = "__Host-21flow"
DAY = 86400
# Email codes per day. A stranger can only spend their own address's share of an
# account. Addresses are shared behind campus NAT, so theirs are high.
SENDS_PER_SOURCE = 10
SENDS_PER_NICKNAME = 40
SENDS_PER_IP = 100
FAILURES_PER_SOURCE = 25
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


def send_email(settings, nickname, code, language=None):
    subject, body = CODE_EMAIL.get(language or "en", CODE_EMAIL["en"])
    deliver(settings, nickname, subject, body.format(code=code))


def language_of(db, nickname):
    """The language chosen in 21ID; None for a student who has no account yet."""
    user = db.user.find_one({"nickname": nickname}, {"language": 1}) or {}
    return user.get("language")


def deliver(settings, nickname, subject, body):
    message = EmailMessage()
    message["To"] = nickname + "@student.21-school.ru"
    message["From"] = settings.smtp_sender
    message["Subject"] = subject
    message.set_content(body)
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=8) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(settings.smtp_login, settings.smtp_password)
            smtp.send_message(message)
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


def send_code(request, response, nick, method, **extra):
    """Mail a one-use code; `method` ties it to its purpose."""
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
        (f"email-send:{nick}:{source}", SENDS_PER_SOURCE),
        ("email-send:" + nick, SENDS_PER_NICKNAME),
        ("email-send-ip:" + source, SENDS_PER_IP * address_scale(cfg, address)),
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
    try:
        send_email(cfg, nick, code, language_of(state.db, nick))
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
    attach(request, response, user, credential, session(request))
    return {"status": "ready"}


def warn_of_link(state, user):
    """Tell the school address, which a stolen portal session does not control."""
    cfg = state.settings
    if getattr(state, "synthetic_demo", False) or not getattr(cfg, "smtp_host", ""):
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
    proof = device.get("face_reauth") or {}
    if hardware and not browser:
        raise HTTPException(403, "Start sign-in again from your application")
    request.app.state.db.web_handoffs.insert_one(
        {
            "_id": digest(token),
            "subject": user["_id"],
            "challenge": payload.challenge,
            "method": method,
            **(
                {"auth_time": proof["at"]}
                if proof.get("subject") == user["_id"]
                else {}
            ),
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
