"""21ID Screen: terminals, their pairing and tokens, and what runs on them.

A terminal asks 21ID for one view at a time (`POST /api/terminal/view`); 21ID writes its
own screens (home, sign-in, consent, profile) and asks the apps for theirs. Sign-in at a
terminal is a short session of its own: never a portal session, never recent or trusted.
"""

import asyncio
import base64
import binascii
import hashlib
import hmac
import io
import logging
import re
import secrets
import time
from datetime import timedelta
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

import cv2
import numpy as np
from bson import ObjectId
from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field
from pymongo import ReturnDocument
from redis.exceptions import RedisError

from . import (
    campuses_public,
    device_apps,
    device_views,
    face,
    mini_apps,
    mini_runtime,
    security_events,
)
from .administration import global_role, operator
from .client_ip import client_ip
from .developers import Problem
from .device_text import LANGS, text
from .onboarding import digest, limited, limited_address, spend_budget
from .sessions import (
    current,
    end_terminal_session,
    now,
    require_recent,
    start_terminal_session,
    terminal_session,
)

router = APIRouter()
api = APIRouter(prefix="/api/terminal")
phone = APIRouter(prefix="/api/terminal-login")
admin = APIRouter(prefix="/api/admin/terminals")
log = logging.getLogger(__name__)

HEARTBEAT_S = 30
ONLINE = timedelta(seconds=90)
PAIRING_TTL = timedelta(minutes=10)
IDLE_S = 60
WARN_S = 15
SIGNIN_TTL = timedelta(minutes=5)
REGISTER_TTL = timedelta(minutes=20)
FRAMES_TTL = 120
MAX_FRAME = 96 * 1024
MAX_FRAMES = 24
IMAGE_TTL = timedelta(minutes=10)
MAX_IMAGE = 2 * 1024 * 1024
MAX_IMAGES = 8
MAX_PIXELS = 4096 * 4096
BACKGROUNDS = {"dark": (22, 22, 22), "light": (245, 246, 245)}
CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
# What an app may learn about somebody signed in at a shared screen: reading, no more.
SHARED_SCOPES = frozenset({"openid", "profile", "s21:campus"})

# Zones of the campuses by slug; a campus of Russia not listed here is on Moscow time.
ZONES = {
    "tashkent": "Asia/Tashkent",
    "samarkand": "Asia/Samarkand",
    "anadyr": "Asia/Anadyr",
    "chelyabinsk": "Asia/Yekaterinburg",
    "izhevsk": "Europe/Samara",
    "kemerovo": "Asia/Novokuznetsk",
    "khabarovsk": "Asia/Vladivostok",
    "magadan": "Asia/Magadan",
    "novosibirsk": "Asia/Novosibirsk",
    "novy-urengoy": "Asia/Yekaterinburg",
    "omsk": "Asia/Omsk",
    "perm": "Asia/Yekaterinburg",
    "petropavlovsk-kamchatsky": "Asia/Kamchatka",
    "saratov": "Europe/Saratov",
    "surgut": "Asia/Yekaterinburg",
    "ufa": "Asia/Yekaterinburg",
    "ulan-ude": "Asia/Irkutsk",
    "vladivostok": "Asia/Vladivostok",
    "yakutsk": "Asia/Yakutsk",
    "yekaterinburg-urfu": "Asia/Yekaterinburg",
    "yuzhno-sakhalinsk": "Asia/Sakhalin",
    "minsk": "Europe/Minsk",
    "bishkek": "Asia/Bishkek",
    "dushanbe": "Asia/Dushanbe",
    "beijing-tsinghua": "Asia/Shanghai",
}


def campus_offset(campus):
    """Seconds from UTC at the campus now; None for a campus we do not know."""
    wanted = (campus or "").strip().casefold()
    for row in campuses_public.STATIC:
        names = (row["slug"], row["code"], row["school21_name"], row["city"]["en"])
        if wanted and any(name and name.casefold() == wanted for name in names):
            zone = ZONES.get(row["slug"])
            if not zone and row["country"] in ("Russia", None):
                zone = "Europe/Moscow"
            if not zone:
                return None
            return int(now().astimezone(ZoneInfo(zone)).utcoffset().total_seconds())
    return None


async def indexes(db):
    db.terminals.create_index("token_hash")
    db.terminals.create_index("cameras.token_hash")
    db.terminal_pairings.create_index("expires_at", expireAfterSeconds=0)
    db.terminal_logins.create_index("expires_at", expireAfterSeconds=0)
    db.terminal_images.create_index("expires_at", expireAfterSeconds=0)
    db.terminal_pairings.create_index("code")
    db.terminal_logins.create_index("terminal")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def bearer(request):
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    return value if scheme.lower() == "bearer" and len(value) <= 128 else ""


def problem(status, code, message):
    return Problem(status, code, message)


def terminal_of(request, *, beat=True):
    """The paired terminal that sends this request."""
    token = bearer(request)
    row = (
        request.app.state.db.terminals.find_one({"token_hash": digest(token)})
        if token
        else None
    )
    if not row or row["status"] not in ("active", "cloned"):
        raise problem(401, "terminal_revoked", "Pair this terminal again")
    if row["status"] == "cloned":
        raise problem(401, "terminal_cloned", "This terminal is blocked")
    if beat:
        given = request.headers.get("x-terminal-beat", "")
        known = (row.get("beat"), row.get("beat_previous"))
        if not given or not any(
            value and hmac.compare_digest(digest(given), value) for value in known
        ):
            raise problem(409, "stale_beat", "Send a heartbeat first")
    return row


def end_session(db, terminal, token=None):
    """Nobody is signed in at the terminal: the app sessions end with it."""
    if token:
        end_terminal_session(db, token)
    else:
        db.terminal_sessions.delete_many({"terminal": terminal["_id"]})
    db.mini_sessions.delete_many({"terminal": terminal["_id"]})


def block(db, terminal, status):
    db.terminals.update_one(
        {"_id": terminal["_id"]},
        {"$set": {"status": status}, "$unset": {"screen": "", "beat": ""}},
    )
    db.terminal_logins.delete_many({"terminal": terminal["_id"]})
    end_session(db, terminal)


# Pairing and heartbeat


class Pair(Strict):
    kind: Literal["panel-480", "browser"]
    firmware: str = Field(pattern=r"^[\w.+-]{1,32}$")


@api.post("/pair")
def pair(payload: Pair, request: Request):
    state = request.app.state
    limited_address(state, "terminal-pair", client_ip(request), 3)
    secret = secrets.token_urlsafe(32)
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    state.db.terminal_pairings.insert_one(
        {
            "_id": digest(secret),
            "code": code,
            **payload.model_dump(),
            "expires_at": now() + PAIRING_TTL,
        }
    )
    return {
        "code": f"{code[:4]}-{code[4:]}",
        "pairing": secret,
        "expires_in": int(PAIRING_TTL.total_seconds()),
        "interval_s": 3,
    }


class Poll(Strict):
    pairing: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


@api.post("/pair/poll")
def pair_poll(payload: Poll, request: Request):
    db = request.app.state.db
    query = {"_id": digest(payload.pairing), "expires_at": {"$gt": now()}}
    row = db.terminal_pairings.find_one(query)
    if not row:
        raise problem(410, "pairing_expired", "Start pairing again")
    if not row.get("terminal"):
        return {"status": "pending"}
    # The token is minted once, for the holder of the pairing secret.
    if not db.terminal_pairings.find_one_and_delete(query):
        raise problem(410, "pairing_expired", "Start pairing again")
    token = "21term_" + secrets.token_urlsafe(32)
    terminal = db.terminals.find_one_and_update(
        {"_id": row["terminal"]},
        {
            "$set": {
                "status": "active",
                "token_hash": digest(token),
                "firmware": row["firmware"],
            },
            "$unset": {"beat": "", "beat_previous": "", "screen": ""},
        },
        return_document=ReturnDocument.AFTER,
    )
    end_session(db, terminal)
    keys = ("name", "campus", "location")
    return {
        "status": "paired",
        "token": token,
        "terminal": {"id": terminal["_id"], **{k: terminal.get(k) for k in keys}},
    }


class Beat(Strict):
    beat: str = Field("", max_length=64)
    firmware: str = Field("", max_length=32)


@api.post("/heartbeat")
def heartbeat(
    payload: Beat,
    request: Request,
    x_terminal_session: str = Header("", max_length=128),
):
    """Each beat answers the next one. Two holders of a token cannot both keep up."""
    db = request.app.state.db
    terminal = terminal_of(request, beat=False)
    fresh = secrets.token_urlsafe(16)
    values = {"beat": digest(fresh), "last_seen": now()}
    if payload.firmware:
        values["firmware"] = payload.firmware
    current_, previous = terminal.get("beat"), terminal.get("beat_previous")
    given = digest(payload.beat) if payload.beat else None
    if given is None:
        values["beat_previous"] = None
    elif given == current_:
        values["beat_previous"] = current_
    elif given != previous:
        block(db, terminal, "cloned")
        security_events.write(
            db,
            action="terminal.cloned",
            outcome="denied",
            request=request,
            meta={"terminal": terminal["_id"]},
        )
        raise problem(401, "terminal_cloned", "This terminal is blocked")
    db.terminals.update_one({"_id": terminal["_id"]}, {"$set": values})
    expires_in = None
    if x_terminal_session:
        expires_in = remaining(db, x_terminal_session, terminal["_id"])
    return {
        "beat": fresh,
        "interval_s": HEARTBEAT_S,
        "server_time": int(time.time()),
        "offset_s": campus_offset(terminal.get("campus")),
        "expires_in": expires_in,
    }


# Sessions


def session_row(db, token, terminal_id):
    """The live session record, without touching it."""
    if not token or not terminal_session(db, token, terminal_id, touch=False):
        return None
    return db.terminal_sessions.find_one(
        {"_id": hashlib.sha256(token.encode()).hexdigest()}
    )


def remaining(db, token, terminal_id):
    row = session_row(db, token, terminal_id)
    if not row:
        return None
    left = min(row["last_seen"] + timedelta(seconds=IDLE_S), row["expires"]) - now()
    return max(0, round(left.total_seconds()))


@api.post("/session/touch")
def touch(request: Request, x_terminal_session: str = Header("", max_length=128)):
    db = request.app.state.db
    terminal = terminal_of(request)
    if not x_terminal_session or not terminal_session(
        db, x_terminal_session, terminal["_id"]
    ):
        raise problem(401, "session_ended", "Nobody is signed in")
    return {"expires_in": remaining(db, x_terminal_session, terminal["_id"])}


@api.delete("/session", status_code=204)
def sign_out(request: Request, x_terminal_session: str = Header("", max_length=128)):
    db = request.app.state.db
    terminal = terminal_of(request)
    if session_row(db, x_terminal_session, terminal["_id"]):
        end_session(db, terminal, x_terminal_session)
    db.terminals.update_one({"_id": terminal["_id"]}, {"$unset": {"screen": ""}})


# Images


def store_image(db, key, image, mode, terminal=None):
    image = image.convert("RGBA")
    image.thumbnail((480, 960))
    flat = Image.new("RGB", image.size, BACKGROUNDS[mode])
    flat.paste(image, mask=image.getchannel("A"))
    buffer = io.BytesIO()
    flat.save(buffer, "PNG")
    db.terminal_images.replace_one(
        {"_id": key},
        {
            "data": buffer.getvalue(),
            "terminal": terminal,
            "expires_at": now() + IMAGE_TTL,
        },
        upsert=True,
    )
    return f"/api/terminal/images/{key}"


def qr_image(db, terminal, value):
    matrix = cv2.QRCodeEncoder.create().encode(value)
    # A quiet zone of four modules, whatever the panel draws around it.
    matrix = np.pad(matrix, 4, constant_values=255)
    scale = max(1, 320 // matrix.shape[0])
    pixels = np.repeat(np.repeat(matrix, scale, 0), scale, 1)
    key = digest(terminal["_id"] + value)[:32]
    return store_image(db, key, Image.fromarray(pixels), "light", terminal["_id"])


def load_app_image(state, app_id, url):
    if url.startswith("data:"):
        try:
            raw = base64.b64decode(url.partition(",")[2], validate=True)
        except binascii.Error:
            return None
    else:
        raw = device_apps.host_request(state, app_id, url, limit=MAX_IMAGE)
    image = Image.open(io.BytesIO(raw), formats=("PNG", "JPEG"))
    if image.width * image.height > MAX_PIXELS:
        return None
    return image


def convert_images(state, app_id, view):
    """Every picture of an app's view becomes one that 21ID has checked and resized."""
    mode = view.get("21id", {}).get("mode", "dark")
    seen = 0
    for node, _ in device_views.walk(view):
        if node["type"] != "Image":
            continue
        seen += 1
        url = node["url"]
        key = digest(f"{app_id}|{mode}|{url}")[:32]
        address = f"/api/terminal/images/{key}"
        if not state.db.terminal_images.find_one(
            {"_id": key, "expires_at": {"$gt": now()}}, {"_id": 1}
        ):
            address = None
            if seen <= MAX_IMAGES:
                try:
                    image = load_app_image(state, app_id, url)
                    if image:
                        address = store_image(state.db, key, image, mode)
                except device_apps.AppError, OSError, ValueError, SyntaxError:
                    pass
        if address:
            node["url"] = address
        else:
            # A missing picture is words, not a broken screen.
            alt = node.get("altText") or "·"
            node.clear()
            node.update(type="TextBlock", text=alt, isSubtle=True)


@api.get("/images/{key}")
def image(
    key: str,
    request: Request,
    w: int = Query(480, ge=16, le=480),
    format: Literal["png", "rgb565"] = "png",
):
    terminal = terminal_of(request)
    row = request.app.state.db.terminal_images.find_one(
        {"_id": key, "expires_at": {"$gt": now()}}
    )
    if not row or row["terminal"] not in (None, terminal["_id"]):
        raise problem(404, "not_found", "No such picture")
    picture = Image.open(io.BytesIO(row["data"]))
    if w < picture.width:
        size = (w, max(1, picture.height * w // picture.width))
        # QR codes stay sharp.
        picture = picture.resize(
            size,
            Image.Resampling.NEAREST if row["terminal"] else Image.Resampling.LANCZOS,
        )
    if format == "rgb565":
        a = np.asarray(picture.convert("RGB"), dtype=np.uint16)
        packed = (a[..., 0] >> 3) << 11 | (a[..., 1] >> 2) << 5 | a[..., 2] >> 3
        return Response(
            packed.astype("<u2").tobytes(),
            media_type="application/octet-stream",
            headers={
                "X-Width": str(picture.width),
                "X-Height": str(picture.height),
            },
        )
    buffer = io.BytesIO()
    picture.save(buffer, "PNG")
    return Response(buffer.getvalue(), media_type="image/png")


# 21ID's own screens


def words(value, **more):
    return {"type": "TextBlock", "text": value, "wrap": True, **more}


def button(title, verb, style="default", **data):
    action = {"type": "Action.Execute", "title": title, "verb": verb, "style": style}
    return action | ({"data": data} if data else {})


def card(body, actions=(), *, centre=False):
    view = {"type": "AdaptiveCard", "version": "1.5", "body": body}
    if actions:
        view["actions"] = list(actions)
    if centre:
        view["verticalContentAlignment"] = "center"
    return view


def title_(value):
    return words(value, size="large", weight="bolder")


def centred(value, **more):
    return words(value, horizontalAlignment="center", **more)


def face_possible(state, terminal):
    return bool(state.settings.face_enabled) and (
        terminal["kind"] == "browser" or bool(terminal.get("camera_ids"))
    )


def sign_in_buttons(state, terminal, lang):
    yield button(text(lang, "sign_qr"), "21id.signin.qr", "positive")
    if face_possible(state, terminal):
        yield button(text(lang, "sign_face"), "21id.signin.face")


def home_view(state, terminal, user, lang):
    tiles = [
        {
            "type": "Column",
            "width": "stretch",
            "style": "emphasis",
            "verticalContentAlignment": "center",
            "selectAction": {
                "type": "Action.Execute",
                "verb": "21id.open",
                "data": {"app": row["_id"]},
            },
            "items": [
                centred(row["name"][:60], size="medium", weight="bolder", maxLines=2)
            ],
        }
        for row, _, _ in device_apps.apps_of(state.db, terminal)[:16]
    ]
    body = [
        title_(
            text(lang, "hello", name=user["nickname"]) if user else text(lang, "choose")
        )
    ]
    for start in range(0, len(tiles), 2):
        body.append({"type": "ColumnSet", "columns": tiles[start : start + 2]})
    if not tiles:
        body.append(words(text(lang, "no_apps"), isSubtle=True))
    if user:
        actions = [
            button(text(lang, "profile"), "21id.profile"),
            button(text(lang, "signout"), "21id.signout"),
        ]
    else:
        actions = [
            *sign_in_buttons(state, terminal, lang),
            button(text(lang, "register"), "21id.register"),
        ]
    return card(body, actions)


def back_button(lang):
    return button(text(lang, "back"), "21id.home")


def choice_view(state, terminal, lang):
    return card(
        [centred(text(lang, "signin_title"), size="large", weight="bolder")],
        [*sign_in_buttons(state, terminal, lang), back_button(lang)],
        centre=True,
    )


def qr_view(db, terminal, screen, lang):
    record = db.terminal_logins.find_one(
        {"_id": screen.get("login"), "expires_at": {"$gt": now()}}
    )
    if not record:
        return card(
            [centred(text(lang, "code_expired"))], [back_button(lang)], centre=True
        )
    register = record["intent"] == "register"
    if record.get("claimed_by"):
        return card(
            [centred(text(lang, "claimed"), size="large")],
            [back_button(lang)],
            centre=True,
        )
    return card(
        [
            centred(text(lang, "scan_title"), size="medium", weight="bolder"),
            {
                "type": "Image",
                "url": screen["qr"],
                "size": "large",
                "horizontalAlignment": "center",
                "altText": "QR",
            },
            centred(
                text(lang, "register_text" if register else "scan_text"),
                size="small",
                isSubtle=True,
            ),
        ],
        [back_button(lang)],
    )


def face_view(db, screen, lang):
    record = db.terminal_logins.find_one({"_id": screen.get("login")})
    if record and record.get("approval"):
        # Recognised: the screen waits for the tap in Telegram.
        return card(
            [
                centred(text(lang, "face_approve"), size="medium"),
                centred(str(record["number"]), size="extraLarge", weight="bolder"),
            ],
            [back_button(lang)],
            centre=True,
        ), None
    prompt = record and record.get("prompt")
    if not prompt:
        failed = "face_no_telegram" if record and record.get("no_telegram") else None
        return card(
            [centred(text(lang, failed or "face_failed"), size="medium")],
            [
                button(text(lang, "sign_qr"), "21id.signin.qr", "positive"),
                back_button(lang),
            ],
            centre=True,
        ), None
    return card(
        [
            centred(text(lang, "face_title"), isSubtle=True),
            centred(text(lang, prompt), size="large", weight="bolder"),
        ],
        [button(text(lang, "sign_qr"), "21id.signin.qr"), back_button(lang)],
        centre=True,
    ), {"prompt": prompt}


def profile_view(state, terminal, user, lang):
    facts = [
        {"title": text(lang, "nickname"), "value": user["nickname"]},
        {
            "title": text(lang, "campus"),
            "value": (user.get("campus") or {}).get("short_name") or "—",
        },
        {"title": text(lang, "wave"), "value": user.get("wave_name") or "—"},
    ]
    body = [title_(text(lang, "profile")), {"type": "FactSet", "facts": facts}]
    if state.db.web_cards.find_one({"_id": user["_id"]}, {"_id": 1}):
        # The same one-use card check code the portal shows.
        token = secrets.token_urlsafe(32)
        state.db.web_verifications.replace_one(
            {"_id": user["_id"]},
            {"hash": digest(token), "expires_at": now() + timedelta(seconds=60)},
            upsert=True,
        )
        url = f"{state.settings.portal_origin}/verify#{token}"
        body += [
            {
                "type": "Image",
                "url": qr_image(state.db, terminal, url),
                "size": "large",
                "horizontalAlignment": "center",
                "altText": "QR",
            },
            centred(text(lang, "card_check"), size="small", isSubtle=True),
        ]
    return card(body, [back_button(lang)])


def consented(db, row, user):
    grant = db.mini_consents.find_one({"app_id": row["_id"], "user_id": user["_id"]})
    return bool(grant) and mini_apps.answered(row["mini"], grant)


def consent_view(state, row, lang):
    asked = mini_apps.asked_scopes(state, row["mini"], lang)
    what = ", ".join(s["title"] for s in asked if s["locked"]) or "nickname"
    return card(
        [
            centred(
                text(lang, "consent_title", app=row["name"][:60]),
                size="large",
                weight="bolder",
            ),
            centred(text(lang, "consent_text", what=what[:400])),
        ],
        [
            button(text(lang, "allow"), "21id.allow", "positive", app=row["_id"]),
            button(text(lang, "cancel"), "21id.home"),
        ],
        centre=True,
    )


def grant_consent(request, row, user):
    """The required permissions, as the portal records them; optional ones stay off."""
    db = request.app.state.db
    needed = mini_apps.consent_scopes(row["mini"])
    held = db.mini_consents.find_one({"app_id": row["_id"], "user_id": user["_id"]})
    chosen = mini_apps.required_scopes(row["mini"]) | (
        set(held["scopes"] if held else ()) & needed
    )
    db.mini_consents.update_one(
        {"app_id": row["_id"], "user_id": user["_id"]},
        {
            "$set": {
                "scopes": sorted(chosen),
                "asked": sorted(needed),
                "granted_at": now(),
            },
            "$setOnInsert": {"_id": secrets.token_hex(16)},
        },
        upsert=True,
    )
    security_events.write(
        db,
        action="mini.consent.grant",
        actor_id=user["_id"],
        subject_id=user["_id"],
        request=request,
        meta={"app_id": row["_id"], "scopes": sorted(chosen)},
    )


# Sign-in


def start_login(state, terminal, screen, method, intent="signin"):
    db = state.db
    db.terminal_logins.delete_many({"terminal": terminal["_id"]})
    forget_frames(state, terminal)
    code = secrets.token_urlsafe(32)
    ttl = REGISTER_TTL if intent == "register" else SIGNIN_TTL
    record = {
        "_id": digest(code),
        "terminal": terminal["_id"],
        "method": method,
        "intent": intent,
        "state": "pending",
        "claimed_by": None,
        "expires_at": now() + ttl,
    }
    screen.update(name=method, login=record["_id"])
    if method == "qr":
        url = f"{state.settings.portal_origin}/terminal-login#{code}"
        screen["qr"] = qr_image(db, terminal, url)
    else:
        result = face.check_terminal_face(state, terminal, [])
        record["prompt"] = result["next_prompt"]
        record["checked"] = 0
    db.terminal_logins.insert_one(record)


def frames_key(terminal):
    return "terminal:frames:" + terminal["_id"]


def forget_frames(state, terminal):
    try:
        state.redis.delete(frames_key(terminal))
    except RedisError:
        log.warning("Camera frames were not removed; they expire by themselves")


async def jpeg_body(request):
    if request.headers.get("content-type", "").split(";")[0].strip() != "image/jpeg":
        raise HTTPException(415, "Send image/jpeg")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_FRAME:
            raise HTTPException(413, "Frame too large")
    return bytes(data)


@api.get("/frame")
def frame_wanted(request: Request):
    """A camera asks, without a picture, whether one is wanted: at most every 2 s."""
    return face_check(request.app.state.db, frame_terminal(request))[1]


@api.post("/frame")
async def frame(request: Request):
    # A picture nobody asked for is not even read.
    terminal = await asyncio.to_thread(frame_terminal, request)
    record, answer = await asyncio.to_thread(face_check, request.app.state.db, terminal)
    if answer["status"] != "more":
        return answer
    data = await jpeg_body(request)
    return await asyncio.to_thread(
        accept_frame, request.app.state, terminal, record, data
    )


def frame_terminal(request):
    """The terminal a frame belongs to: its own token, or a camera added to it."""
    token = bearer(request)
    row = (
        request.app.state.db.terminals.find_one(
            {"cameras.token_hash": digest(token), "status": "active"}
        )
        if token
        else None
    )
    return row or terminal_of(request)


def add_frame(state, subject, record, data):
    """Keep one photo of a running check: (answer to the camera, recognised id)."""
    db = state.db
    if not data.startswith(b"\xff\xd8"):
        raise HTTPException(422, "Unreadable frame")
    if spend_budget(state, "terminal-frame:" + subject["_id"], 60) > 200:
        raise problem(429, "rate_limited", "Too many frames")
    key = frames_key(subject)
    try:
        count = state.redis.rpush(key, data)
        state.redis.expire(key, FRAMES_TTL)
    except RedisError:
        raise HTTPException(503, "Face sign-in is unavailable") from None
    answer = {"status": "more", "prompt": record["prompt"]}
    # The whole series is checked again, so not on every frame, and once at a time.
    if count - record["checked"] < 3 and count < MAX_FRAMES:
        return answer, None
    claimed = db.terminal_logins.update_one(
        {"_id": record["_id"], "checking": {"$ne": True}},
        {"$set": {"checking": True, "checked": count}},
    )
    if not claimed.modified_count:
        return answer, None
    update: dict[str, object] = {"checking": False}
    user_id = None
    try:
        frames = state.redis.lrange(key, 0, MAX_FRAMES - 1)
        # A door only asks who it is; a screen opens a session.
        door = {"approval": False} if record.get("method") == "door" else {}
        result = face.check_terminal_face(state, subject, frames, **door)
        if result.get("approve"):
            update.update(
                prompt=None,
                approval=result["approve"],
                number=result["number"],
                expires_at=now() + face.APPROVE_LIFETIME,
            )
            answer = {"status": "done"}
        elif "no_telegram" in result.get("reasons", []):
            update.update(prompt=None, no_telegram=True)
            answer = {"status": "failed"}
        elif result["user_id"]:
            user_id = ObjectId(result["user_id"])
            update["prompt"] = None
            answer = {"status": "done"}
        elif result["next_prompt"] and count < MAX_FRAMES:
            update["prompt"] = result["next_prompt"]
            answer = {"status": "more", "prompt": result["next_prompt"]}
        else:
            update["prompt"] = None
            answer = {"status": "failed"}
    finally:
        db.terminal_logins.update_one({"_id": record["_id"]}, {"$set": update})
    if answer["status"] != "more":
        forget_frames(state, subject)
    return answer, user_id


def face_check(db, terminal):
    """The running face sign-in of a terminal, and what to tell its camera."""
    record = db.terminal_logins.find_one(
        {"terminal": terminal["_id"], "method": "face", "expires_at": {"$gt": now()}}
    )
    if not record:
        return None, {"status": "idle"}
    if record["state"] == "approved" or record.get("approval"):
        return record, {"status": "done"}
    if not record.get("prompt"):
        return record, {"status": "failed"}
    return record, {"status": "more", "prompt": record["prompt"]}


def accept_frame(state, terminal, record, data):
    db = state.db
    answer, user_id = add_frame(state, terminal, record, data)
    if user_id:
        db.terminal_logins.update_one(
            {"_id": record["_id"]},
            {"$set": {"state": "approved", "subject": user_id}},
        )
    return answer


# Doors: faces go from the door camera to 21ID; the app hears only who it was.

DOOR_PAUSE = timedelta(seconds=5)


@api.post("/door")
async def door(request: Request):
    data = await jpeg_body(request)
    return await asyncio.to_thread(door_frame, request, request.app.state, data)


def door_camera(request):
    token = bearer(request)
    row = (
        request.app.state.db.terminals.find_one(
            {
                "cameras.token_hash": digest(token),
                "status": {"$in": ["new", "active"]},
            }
        )
        if token
        else None
    )
    if not row:
        raise problem(401, "terminal_revoked", "This camera is not known")
    camera = next(c["id"] for c in row["cameras"] if c["token_hash"] == digest(token))
    return row, camera


def door_pause(db, key, status):
    db.terminal_logins.replace_one(
        {"_id": key},
        {
            "terminal": key,
            "method": "pause",
            "answer": status,
            "expires_at": now() + DOOR_PAUSE,
        },
        upsert=True,
    )
    return {"status": status}


def door_allow(db, people):
    """The account ids the app named; an unknown nickname counts for nobody."""
    allow = {p.sub for p in people if p.sub}
    names = [p.nickname for p in people if p.nickname]
    if names:
        query = {"nickname": {"$in": names}, "is_verified": True}
        allow |= {str(u["_id"]) for u in db.user.find(query, {"_id": 1})}
    return sorted(allow)


def door_frame(request, state, data):
    db = state.db
    terminal, camera = door_camera(request)
    entry = next(
        (a for a in device_apps.apps_of(db, terminal) if a[1].get("doors")), None
    )
    if not entry or not state.settings.face_enabled:
        return {"status": "idle"}
    row, release, config = entry
    key = f"door:{terminal['_id']}:{camera}"
    subject = {"_id": key, "kind": "panel-480", "campus": terminal.get("campus")}
    record: dict | None = db.terminal_logins.find_one(
        {"_id": key, "expires_at": {"$gt": now()}}
    )
    if record and record["method"] == "pause":
        return {"status": record["answer"]}

    def ask(event, user, model):
        body = {
            "view": "door",
            "event": event,
            "values": {"camera": camera},
            "device": device_apps.device_identity(terminal, config),
            "user": user,
            "locale": "en",
        }
        with mini_runtime.app_slot(row["_id"]):
            return device_apps.ask_door(
                state, row, release, body, model, user_agent="21ID-Door"
            )

    try:
        if not record or record["app"] != row["_id"]:
            reply = ask("21id.door.who", None, device_apps.DoorPeople)
            allow = door_allow(db, reply.people)
            if not allow:
                return door_pause(db, key, "idle")
            forget_frames(state, subject)
            prompt = face.check_terminal_face(state, subject, [])["next_prompt"]
            if not prompt:
                return door_pause(db, key, "failed")
            record = {
                "_id": key,
                "terminal": key,
                "method": "door",
                "app": row["_id"],
                "allow": allow,
                "prompt": prompt,
                "checked": 0,
                "expires_at": now() + timedelta(seconds=FRAMES_TTL),
            }
            db.terminal_logins.replace_one({"_id": key}, record, upsert=True)
        answer, user_id = add_frame(state, subject, record, data)
        if answer["status"] == "more":
            return answer
        # Somebody the app named, or an administrator, who agreed to be
        # recognised in rooms.
        opened, person = False, None
        if user_id and db.web_profiles.find_one(
            {"_id": user_id, "face_room_at": {"$exists": True}}, {"_id": 1}
        ):
            person = db.user.find_one(
                {"_id": user_id, "is_verified": True, "deletion_locked_at": None},
                {"nickname": 1},
            )
        admin_ = person is not None and global_role(state, user_id)
        if person and (admin_ or str(user_id) in record["allow"]):
            who = {"sub": str(user_id), "nickname": person["nickname"].lower()}
            if admin_ and row.get("admin_role"):
                who["global_admin"] = True
            opened = ask("21id.door.face", who, device_apps.DoorOpened).ok
        security_events.write(
            db,
            action="terminal.door",
            outcome="ok" if opened else "denied",
            subject_id=user_id,
            request=request,
            meta={"terminal": terminal["_id"], "app_id": row["_id"]},
        )
    except (device_apps.AppError, HTTPException) as error:
        if isinstance(error, HTTPException) and error.status_code in (422, 429):
            raise
        log.info("Door of app %s failed: %s", row["_id"], error)
        return door_pause(db, key, "failed")
    return door_pause(db, key, "done" if opened else "failed")


def poll_face(state, terminal, screen):
    """Has the student approved the face sign-in this screen is waiting for?"""
    logins = state.db.terminal_logins
    record = logins.find_one(
        {
            "_id": screen.get("login"),
            "terminal": terminal["_id"],
            "method": "face",
            "state": "pending",
            "approval": {"$exists": True},
            "expires_at": {"$gt": now()},
        }
    )
    if not record:
        return
    outcome, user_id = face.terminal_approval(state, terminal, record["approval"])
    if outcome == "pending":
        return
    change: dict[str, object] = {"$unset": {"approval": ""}}
    if user_id:
        change["$set"] = {"state": "approved", "subject": ObjectId(user_id)}
    logins.update_one({"_id": record["_id"]}, change)


def finish_login(request, terminal, screen):
    """An approved sign-in becomes a session, once."""
    db = request.app.state.db
    record = db.terminal_logins.find_one_and_update(
        {
            "_id": screen.get("login"),
            "terminal": terminal["_id"],
            "state": "approved",
            "expires_at": {"$gt": now()},
        },
        {"$set": {"state": "used"}},
    )
    if not record:
        return None
    user = db.user.find_one(
        {"_id": record["subject"], "is_verified": True, "deletion_locked_at": None}
    )
    if not user:
        return None
    end_session(db, terminal)
    session = start_terminal_session(request.app.state, user, terminal)
    security_events.write(
        db,
        action="auth.terminal.signin",
        actor_id=user["_id"],
        subject_id=user["_id"],
        request=request,
        method=record["method"],
        meta={"terminal": terminal["_id"]},
    )
    return user, session


# The view loop

PENDING = timedelta(minutes=2)
DOORS = re.compile("open|door|unlock", re.IGNORECASE)


class View(Strict):
    state: str | None = Field(None, max_length=32)
    event: str | None = Field(None, pattern=r"^[A-Za-z0-9_./:-]{1,60}$")
    values: dict[str, str | int | float | bool] = Field(
        default_factory=dict, max_length=24
    )
    lang: str | None = Field(None, max_length=8)


def app_entry(db, terminal, app_id):
    return next(
        (a for a in device_apps.apps_of(db, terminal) if a[0]["_id"] == app_id), None
    )


def shared_scopes(db, row, user):
    held = mini_apps.allowed_scopes(db, row["_id"], user["_id"])
    return sorted(
        {
            scope
            for scope in set(row["mini"]["scopes"]) & held
            if scope in SHARED_SCOPES or scope.endswith(":read")
        }
        | {"openid"}
    )


def app_session(db, row, terminal, user, scopes, token, lang):
    """The session an app uses for this one request, as `session(req)` of the SDK."""
    raw = "21mini_" + secrets.token_urlsafe(32)
    db.mini_sessions.delete_many({"terminal": terminal["_id"], "app_id": row["_id"]})
    db.mini_sessions.insert_one(
        {
            "_id": digest(raw),
            "app_id": row["_id"],
            "user_id": user["_id"],
            "account": mini_apps.fingerprint(user),
            "scopes": scopes,
            "via": "terminal",
            "terminal": terminal["_id"],
            "terminal_session": hashlib.sha256(token.encode()).hexdigest(),
            "lang": lang,
            "expires_at": now() + timedelta(seconds=IDLE_S),
        }
    )
    return raw


def ask_app(request, terminal, screen, user, token, lang, event=None, values=None):
    """(view, reply) of the app on screen. Follows `navigate` once."""
    state = request.app.state
    row, release, config = app_entry(state.db, terminal, screen["app"])
    session, who = None, None
    if user:
        scopes = shared_scopes(state.db, row, user)
        who = mini_apps.claims_of(state.db, user, scopes)
        session = app_session(state.db, row, terminal, user, scopes, token, lang)
    agent = f"21ID-Terminal/{terminal.get('firmware', '0')} ({terminal['kind']})"

    def call(name, event, values):
        body = {
            "view": name,
            "device": device_apps.device_identity(terminal, config),
            "user": who,
            "locale": lang,
        }
        if event:
            body |= {"event": event, "values": values or {}}
        with mini_runtime.app_slot(row["_id"]):
            return device_apps.call_app(
                state, row, release, body, user_agent=agent, session=session
            )

    reply = call(screen.get("view", "home"), event, values)
    if reply.navigate == "signin" and user:
        raise device_apps.AppError("signed in already")
    # Nothing to draw: the screen leaves the app, or asks who is there first.
    if reply.navigate in ("home", "signin"):
        return None, reply
    if reply.navigate:
        screen["view"] = reply.navigate
        if reply.view is None:
            toast = reply.toast
            reply = call(reply.navigate, None, None)
            if reply.view is None:
                raise device_apps.AppError("invalid")
            reply.toast = toast or reply.toast
    convert_images(state, row["_id"], reply.view)
    return reply.view, reply


def open_app(screen, app_id, view="home"):
    screen.update(name="app", app=app_id, view=view)


@api.post("/view")
def view(
    payload: View,
    request: Request,
    x_terminal_session: str = Header("", max_length=128),
):
    state = request.app.state
    db = state.db
    terminal = terminal_of(request)
    if spend_budget(state, "terminal-view:" + terminal["_id"], 60) > 150:
        raise problem(429, "rate_limited", "Too many requests")
    token = x_terminal_session
    user = (
        terminal_session(db, token, terminal["_id"], touch=bool(payload.event))
        if token
        else None
    )
    lang = (user or {}).get("language") or payload.lang
    lang = lang if lang in LANGS else "en"
    owner = hashlib.sha256(token.encode()).hexdigest() if user else None
    screen: dict = dict(terminal.get("screen") or {})
    toast, opened = None, None
    if not screen or screen.get("owner") != owner:
        # Nothing of the person before: a new or ended session starts at home.
        if screen.get("owner") and not user:
            toast = text(lang, "signed_out")
            end_session(db, terminal)
        screen = {"name": "home", "id": screen.get("id")}
        if token and not user:
            toast = text(lang, "signed_out")
    if not user and screen["name"] in ("qr", "face"):
        if screen["name"] == "face":
            poll_face(state, terminal, screen)
        signed = finish_login(request, terminal, screen)
        if signed:
            user, opened = signed
            token = opened["token"]
            owner = hashlib.sha256(token.encode()).hexdigest()
            lang = user.get("language") if user.get("language") in LANGS else lang
            want, want_view = screen.get("want"), screen.get("want_view")
            pending = screen.get("pending")
            screen = {"name": "home", "id": screen.get("id")}
            if pending:
                screen["pending"] = pending
            if want:
                open_app(screen, want, want_view or "home")
    event = payload.event if payload.state == screen.get("id") else None
    app_event = None
    # Taps on an outdated screen are dropped; the chrome's two buttons always work.
    if payload.event in ("21id.home", "21id.signout"):
        event = payload.event
    before = (screen.get("name"), screen.get("app"), screen.get("view"))

    if event == "21id.home":
        screen = {"name": "home", "id": screen.get("id")}
    elif event == "21id.signout":
        if user:
            end_session(db, terminal, token)
            toast = text(lang, "signed_out")
        user, token, owner, opened = None, "", None, None
        screen = {"name": "home", "id": screen.get("id")}
    elif event == "21id.open":
        entry = app_entry(db, terminal, str(payload.values.get("app", "")))
        if entry and (user or entry[1]["public"]):
            open_app(screen, entry[0]["_id"])
        elif entry:
            screen.update(name="signin", want=entry[0]["_id"], want_view="home")
    elif event in ("21id.signin.qr", "21id.register") and not user:
        intent = "register" if event == "21id.register" else "signin"
        start_login(state, terminal, screen, "qr", intent)
    elif event == "21id.signin.face" and not user:
        if face_possible(state, terminal):
            start_login(state, terminal, screen, "face")
    elif event == "21id.profile" and user:
        screen.update(name="profile")
    elif event == "21id.allow" and user and screen.get("name") == "app":
        entry = app_entry(db, terminal, screen["app"])
        if entry:
            grant_consent(request, entry[0], user)
    elif event and screen.get("name") == "app" and not event.startswith("21id."):
        app_event = event

    body, reply, camera, refresh, title = None, None, None, None, terminal["name"]
    subtitle = ""
    name = screen["name"]
    if name == "app":
        entry = app_entry(db, terminal, screen["app"])
        if not entry or not (user or entry[1]["public"]):
            name = screen["name"] = "home"
        elif user and not consented(db, entry[0], user):
            title = entry[0]["name"]
            body = consent_view(state, entry[0], lang)
        else:
            title = entry[0]["name"]
            values = payload.values
            # What was tapped before sign-in is done once, by the person who signed in.
            if user and (pending := screen.pop("pending", None)):
                if (
                    not app_event
                    and pending["app"] == screen["app"]
                    and pending["until"] > now().timestamp()
                ):
                    app_event, values = pending["event"], pending["values"]
            try:
                body, reply = ask_app(
                    request,
                    terminal,
                    screen,
                    user,
                    token,
                    lang,
                    app_event,
                    values,
                )
                subtitle = reply.title if reply.title != title else ""
                refresh, toast = reply.refresh_s, reply.toast or toast
                if body is None:
                    if reply.navigate == "signin":
                        # Back to the same view of the app after signing in.
                        screen.update(
                            want=screen["app"], want_view=screen.get("view", "home")
                        )
                        # Only what the app calls safe to repeat, and never a door.
                        screen.pop("pending", None)
                        if reply.resume and app_event and not DOORS.search(app_event):
                            screen["pending"] = {
                                "app": screen["app"],
                                "event": app_event,
                                "values": values,
                                "until": (now() + PENDING).timestamp(),
                            }
                    name = screen["name"] = reply.navigate
                    refresh = None
            except (device_apps.AppError, HTTPException) as error:
                log.info("Device app %s failed: %s", screen["app"], error)
                body = card(
                    [centred(text(lang, "app_error"), size="medium")],
                    [
                        button(text(lang, "retry"), "21id.retry", "positive"),
                        back_button(lang),
                    ],
                    centre=True,
                )
    if name == "home":
        body, refresh = home_view(state, terminal, user, lang), 60
    elif name == "signin":
        body = choice_view(state, terminal, lang)
    elif name == "qr":
        body, refresh = qr_view(db, terminal, screen, lang), 2
    elif name == "face":
        body, camera = face_view(db, screen, lang)
        waiting = db.terminal_logins.find_one(
            {"_id": screen.get("login"), "approval": {"$exists": True}}, {"_id": 1}
        )
        refresh = 1 if camera else 2 if waiting else None
    elif name == "profile":
        if user:
            body = profile_view(state, terminal, user, lang)
        else:
            screen["name"] = "home"
            body = home_view(state, terminal, None, lang)
    if name not in ("qr", "face") and screen.pop("login", None):
        db.terminal_logins.delete_many({"terminal": terminal["_id"]})
        forget_frames(state, terminal)
    if (screen["name"], screen.get("app"), screen.get("view")) != before or not (
        screen.get("id")
    ):
        screen["id"] = secrets.token_urlsafe(9)
    screen["owner"] = owner
    db.terminals.update_one({"_id": terminal["_id"]}, {"$set": {"screen": screen}})
    session = None
    if user:
        session = {
            "nickname": user["nickname"],
            "expires_in": remaining(db, token, terminal["_id"]),
            "warn_s": WARN_S,
        }
        if opened:
            session["token"] = opened["token"]
    return {
        "state": screen["id"],
        "view": body,
        "title": title[:60],
        "subtitle": subtitle[:60],
        "refresh_s": refresh,
        "toast": toast,
        "session": session,
        "camera": camera,
    }


# The phone side of a QR sign-in


class Code(Strict):
    code: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


def claim(request, payload):
    """The first account that opens a code keeps it: nobody else can use it."""
    db = request.app.state.db
    user = current(request)[2]
    key = digest(payload.code)
    record = db.terminal_logins.find_one({"_id": key, "expires_at": {"$gt": now()}})
    if not record:
        raise problem(410, "qr_expired", "This sign-in code has expired.")
    taken = db.terminal_logins.update_one(
        {"_id": key, "state": "pending", "claimed_by": {"$in": [None, user["_id"]]}},
        {"$set": {"claimed_by": user["_id"]}},
    )
    if not taken.matched_count:
        raise problem(409, "qr_used", "This sign-in code was already used.")
    terminal = db.terminals.find_one({"_id": record["terminal"], "status": "active"})
    if not terminal:
        raise problem(410, "qr_expired", "This sign-in code has expired.")
    return record, terminal, user


@phone.post("/preview")
def preview(payload: Code, request: Request):
    record, terminal, user = claim(request, payload)
    profile = request.app.state.db.web_profiles.find_one({"_id": user["_id"]}) or {}
    return {
        "terminal": {k: terminal.get(k) for k in ("name", "campus", "location")},
        "intent": record["intent"],
        "face_enrolled": "face_reference" in profile,
        "expires_at": record["expires_at"],
    }


@phone.post("/approve")
def approve(payload: Code, request: Request):
    record, terminal, user = claim(request, payload)
    db = request.app.state.db
    done = db.terminal_logins.update_one(
        {"_id": record["_id"], "state": "pending", "claimed_by": user["_id"]},
        {"$set": {"state": "approved", "subject": user["_id"]}},
    )
    if not done.modified_count:
        raise problem(409, "qr_used", "This sign-in code was already used.")
    security_events.write(
        db,
        action="auth.terminal.approve",
        actor_id=user["_id"],
        subject_id=user["_id"],
        request=request,
        meta={"terminal": terminal["_id"]},
    )
    return {"ok": True}


# Administration


class Place(Strict):
    name: str = Field(min_length=1, max_length=64)
    campus: str = Field(min_length=1, max_length=64)
    location: str = Field("", max_length=128)


class Terminal(Place):
    kind: Literal["panel-480", "browser"]


def terminal_view(row):
    keys = ("kind", "name", "campus", "location", "status", "firmware", "last_seen")
    seen = row.get("last_seen")
    return {
        "id": row["_id"],
        **{k: row.get(k) for k in keys},
        "online": row["status"] == "active" and bool(seen) and now() - seen < ONLINE,
        "cameras": [c["id"] for c in row.get("cameras", [])],
        "apps": row.get("app_configs", {}),
    }


def terminal_or_404(db, key):
    row = db.terminals.find_one({"_id": key})
    if not row:
        raise problem(404, "terminal_not_found", "Terminal not found")
    return row


def audit(state, actor, action, key):
    security_events.write(
        state.db, action="terminal." + action, actor_id=actor, meta={"terminal": key}
    )


def changing(request):
    state, actor = operator(request)
    require_recent(request)
    return state, actor


class ScreenSecurity(Strict):
    screen_face_alone: bool


@router.get("/api/admin/security")
def security_settings(request: Request):
    state, _ = operator(request)
    return {"screen_face_alone": face.screen_face_alone(state.db)}


@router.put("/api/admin/security", status_code=204)
def save_security_settings(payload: ScreenSecurity, request: Request):
    state, actor = changing(request)
    state.db.security_settings.update_one(
        {"_id": "security"}, {"$set": payload.model_dump()}, upsert=True
    )
    security_events.write(
        state.db,
        action="admin.security.change",
        actor_id=actor,
        request=request,
        meta=payload.model_dump(),
    )


@admin.get("")
def listing(request: Request):
    state, _ = operator(request)
    db = state.db
    names = {
        a["_id"]: a["name"]
        for a in db.web_apps.find({"mini": {"$exists": True}}, {"name": 1})
    }
    return {
        "items": [
            terminal_view(row)
            for row in db.terminals.find().sort(
                [("campus", 1), ("location", 1), ("name", 1)]
            )
        ],
        "groups": [
            {
                "campus": g["campus"],
                "location": g["location"],
                "apps": g.get("app_configs", {}),
            }
            for g in db.terminal_groups.find().sort("_id", 1)
        ],
        "app_names": names,
    }


@admin.post("", status_code=201)
def create(payload: Terminal, request: Request):
    state, actor = changing(request)
    key = str(uuid4())
    state.db.terminals.insert_one(
        {
            "_id": key,
            **payload.model_dump(),
            "status": "new",
            "camera_ids": [],
            "cameras": [],
            "app_configs": {},
            "created_by": actor,
            "created_at": now(),
        }
    )
    audit(state, actor, "create", key)
    return {"id": key}


@admin.patch("/{key}", status_code=204)
def change(key: str, payload: Place, request: Request):
    state, actor = changing(request)
    terminal_or_404(state.db, key)
    state.db.terminals.update_one({"_id": key}, {"$set": payload.model_dump()})
    audit(state, actor, "change", key)


class PairCode(Strict):
    code: str = Field(max_length=16)


@admin.post("/{key}/pair", status_code=204)
def confirm(key: str, payload: PairCode, request: Request):
    state, actor = changing(request)
    row = terminal_or_404(state.db, key)
    limited(state, f"terminal-confirm:{actor}", 2)
    code = payload.code.replace("-", "").replace(" ", "").upper()
    found = state.db.terminal_pairings.update_one(
        {
            "code": code,
            "kind": row["kind"],
            "terminal": None,
            "expires_at": {"$gt": now()},
        },
        {"$set": {"terminal": key}},
    )
    if not found.modified_count:
        raise problem(404, "pairing_not_found", "No terminal shows this code")
    # Only the newest code counts.
    state.db.terminal_pairings.delete_many({"terminal": key, "code": {"$ne": code}})
    # The device that held the old token is out from this moment.
    block(state.db, row, "new")
    state.db.terminals.update_one({"_id": key}, {"$unset": {"token_hash": ""}})
    audit(state, actor, "pair", key)


@admin.post("/{key}/revoke", status_code=204)
def revoke(key: str, request: Request):
    state, actor = changing(request)
    row = terminal_or_404(state.db, key)
    # A device that was confirmed but has not fetched its token must not get one now.
    state.db.terminal_pairings.delete_many({"terminal": key})
    block(state.db, row, "revoked")
    state.db.terminals.update_one(
        {"_id": key},
        {"$unset": {"token_hash": ""}, "$set": {"cameras": [], "camera_ids": []}},
    )
    audit(state, actor, "revoke", key)


@admin.post("/{key}/cameras", status_code=201)
def add_camera(key: str, request: Request):
    """A camera of its own, with a token that can only send frames."""
    state, actor = changing(request)
    row = terminal_or_404(state.db, key)
    if len(row.get("cameras", [])) >= 4:
        raise problem(409, "too_many_cameras", "A terminal has at most 4 cameras")
    camera, token = "cam-" + secrets.token_hex(4), "21cam_" + secrets.token_urlsafe(32)
    state.db.terminals.update_one(
        {"_id": key},
        {
            "$push": {
                "cameras": {"id": camera, "token_hash": digest(token)},
                "camera_ids": camera,
            }
        },
    )
    audit(state, actor, "camera.add", key)
    return {"id": camera, "token": token}


@admin.delete("/{key}/cameras/{camera}", status_code=204)
def remove_camera(key: str, camera: str, request: Request):
    state, actor = changing(request)
    terminal_or_404(state.db, key)
    state.db.terminals.update_one(
        {"_id": key}, {"$pull": {"cameras": {"id": camera}, "camera_ids": camera}}
    )
    audit(state, actor, "camera.remove", key)


for part in (api, phone, admin):
    router.include_router(part)
