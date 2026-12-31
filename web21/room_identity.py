"""Private room-identity bridge for the smart-device backend and the Telegram bot.

Never exposed to browsers: every route needs a service bearer token. Frames are decoded in memory only;
they are not written to disk, logged or kept after the request. Error details are generic.
"""

import asyncio
import hmac
import re
import secrets
import threading
from datetime import timedelta
from typing import Literal

import cv2
import numpy as np
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from .developers import Problem
from .onboarding import digest, limited, spend_budget
from .sessions import now

router = APIRouter(prefix="/api/room-identity")

MAX_FRAME_BYTES = 128 * 1024
MAX_SIDE = 1280
MIN_SIDE = 32
MAX_CANDIDATES = 200
CODE_TTL = 60
# Named checks as (scope, window seconds, allowed): one student, then everybody.
RESOLVE_BUDGETS = (("room-resolve:{nickname}", 60, 10), ("room-resolve", 60, 120))
CODE_PREFIX = "21room:"
STATUSES = ("idle", "left", "right", "approved", "denied")
_NICK = re.compile(r"[a-z]{1,8}")
_CAMERA = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_slots = threading.BoundedSemaphore(2)


def _bearer(request: Request, configured: str):
    if len(configured) < 32:
        raise HTTPException(503, "Room identity is not configured")
    given = request.headers.get("authorization", "")
    scheme, _, value = given.partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(
        value.encode(), configured.encode()
    ):
        raise HTTPException(401, "Unauthorized")


def _identity_auth(request: Request):
    _bearer(request, getattr(request.app.state.settings, "room_identity_token", ""))


def _verified(db, **query):
    return db.user.find_one({"is_verified": True, "deletion_locked_at": None, **query})


def _jpeg_size(data: bytes):
    """(width, height) from the first SOF marker, without decoding pixels."""
    if data[:2] != b"\xff\xd8":
        return None
    i, n = 2, len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker in (0x01, *range(0xD0, 0xD8)):
            i += 2
            continue
        length = int.from_bytes(data[i + 2 : i + 4], "big")
        if length < 2:
            return None
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            if i + 9 > n:
                return None
            return (
                int.from_bytes(data[i + 7 : i + 9], "big"),
                int.from_bytes(data[i + 5 : i + 7], "big"),
            )
        i += 2 + length
    return None


def decode(data: bytes):
    """Bounded JPEG -> BGR array, or None."""
    size = _jpeg_size(data)
    if not size or not (MIN_SIDE <= min(size) and max(size) <= MAX_SIDE):
        return None
    frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    return frame if frame is not None and frame.ndim == 3 else None


async def _body(request: Request):
    declared = request.headers.get("content-length", "")
    if declared and (not declared.isdigit() or int(declared) > MAX_FRAME_BYTES):
        raise HTTPException(413, "Frame too large")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_FRAME_BYTES:
            raise HTTPException(413, "Frame too large")
    return bytes(data)


def _candidates(raw: str):
    if not raw.isascii():
        raise HTTPException(422, "X-Candidates: invalid")
    names = [n.strip().lower() for n in raw.split(",") if n.strip()]
    if len(names) > MAX_CANDIDATES or any(not _NICK.fullmatch(n) for n in names):
        raise HTTPException(422, "X-Candidates: invalid")
    return list(dict.fromkeys(names))


def _qr_text(frame):
    """Try a fixed, small set of detectors/preprocessings; first valid code wins."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    long_side = max(gray.shape)
    scaled = gray
    if long_side > 800:
        k = 800 / long_side
        scaled = cv2.resize(gray, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    elif long_side < 480:
        scaled = cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    _, otsu = cv2.threshold(scaled, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    detectors = [cv2.QRCodeDetector]
    if hasattr(cv2, "QRCodeDetectorAruco"):
        detectors.insert(0, cv2.QRCodeDetectorAruco)
    for image in (gray, scaled, otsu):
        for make in detectors:
            try:
                text, _, _ = make().detectAndDecode(image)
            except cv2.error:
                continue
            if text.startswith(CODE_PREFIX):
                return text
    return ""


def consume_code(db, text: str):
    """Atomically redeem a personal code; the verified user or None."""
    token = text[len(CODE_PREFIX) :]
    if not _TOKEN.fullmatch(token):
        return None
    row = db.web_room_codes.find_one_and_delete(
        {"_id": digest(token), "expires_at": {"$gt": now()}}
    )
    return _verified(db, _id=row["user"]) if row else None


def _face(state, camera_id, frame, candidates, horizontal, vertical, mode):
    try:
        from .room_faces import identify
    except ImportError:
        return {"status": "idle"}
    try:
        result = identify(
            state.settings,
            state.db,
            camera_id,
            frame,
            candidates,
            horizontal,
            vertical,
            mode,
        )
    except Exception:
        return {"status": "idle"}
    return _checked(state.db, result, candidates)


def _checked(db, result, candidates):
    """Accept only a well-formed result whose person is a verified roster member."""
    if not isinstance(result, dict):
        return {"status": "idle"}
    status = result.get("status")
    if status not in STATUSES:
        return {"status": "idle"}
    if status != "approved":
        return {"status": status}
    nickname = result.get("nickname")
    subject = result.get("subject")
    if not isinstance(nickname, str) or not isinstance(subject, str):
        return {"status": "denied"}
    nickname = nickname.lower()
    user = _verified(db, nickname=nickname) if nickname in candidates else None
    if not user or str(user["_id"]) != subject:
        return {"status": "denied"}
    return {"status": "approved", "subject": subject, "nickname": nickname}


def identify_frame(state, camera_id, frame, candidates, horizontal, vertical, mode):
    text = _qr_text(frame)
    if text:
        user = consume_code(state.db, text)
        nickname = user.get("nickname", "").lower() if user else ""
        if user and nickname in candidates:
            return {
                "status": "approved",
                "subject": str(user["_id"]),
                "nickname": nickname,
            }
        return {"status": "denied"}
    if not candidates:
        return {"status": "idle"}
    return _face(state, camera_id, frame, candidates, horizontal, vertical, mode)


@router.post("/frame", dependencies=[Depends(_identity_auth)])
async def frame(
    request: Request,
    x_camera_id: str = Header(),
    x_horizontal: int = Header(ge=10, le=100),
    x_vertical: int = Header(ge=10, le=100),
    x_mode: Literal["auto", "button"] = Header(),
    x_candidates: str = Header(default=""),
):
    if (
        request.headers.get("content-type", "").split(";")[0].strip().lower()
        != "image/jpeg"
    ):
        raise HTTPException(415, "Send image/jpeg")
    if not _CAMERA.fullmatch(x_camera_id):
        raise HTTPException(422, "X-Camera-Id: invalid")
    candidates = _candidates(x_candidates)
    if not _slots.acquire(blocking=False):
        raise HTTPException(503, "Busy")
    try:
        data = await _body(request)
        result = await asyncio.to_thread(
            _process,
            request.app.state,
            data,
            x_camera_id,
            candidates,
            x_horizontal,
            x_vertical,
            x_mode,
        )
    finally:
        _slots.release()
    return result


def _process(state, data, camera_id, candidates, horizontal, vertical, mode):
    frame = decode(data)
    if frame is None:
        raise HTTPException(422, "Unreadable frame")
    return identify_frame(
        state, camera_id, frame, candidates, horizontal, vertical, mode
    )


@router.get("/resolve")
def resolve(request: Request, nickname: str = Query(pattern=r"^[a-zA-Z]{1,8}$")):
    _identity_auth(request)
    user = _verified(request.app.state.db, nickname=nickname.lower())
    if not user:
        raise unknown_student()
    return subject_of(user)


def unknown_student():
    return Problem(404, "student_not_found", "Student not found")


def subject_of(user):
    return {"subject": str(user["_id"]), "nickname": user["nickname"].lower()}


class Resolve(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nickname: str = Field(pattern=r"^[a-zA-Z]{1,8}$")
    purpose: Literal["face"]
    app_id: str | None = Field(
        None, max_length=80, description="The app this terminal works for"
    )


def _blocked(db, uid, app_id):
    app = db.web_apps.find_one({"client_id": app_id}, {"_id": 1}) or {}
    return bool(
        db.user_blocks.find_one(
            {
                "user_id": uid,
                "blocked_kind": "app",
                "blocked_id": {"$in": [app_id, app.get("_id", app_id)]},
            }
        )
    )


@router.post("/resolve")
def resolve_face(payload: Resolve, request: Request):
    """Whether a terminal can recognise this one named student, and if not, why.

    `/frame` never answers this: over a roster the reason would point at a passer-by.
    """
    _identity_auth(request)
    state = request.app.state
    nickname = payload.nickname.lower()
    for key, window, allowed in RESOLVE_BUDGETS:
        if spend_budget(state, key.format(nickname=nickname), window) > allowed:
            raise Problem(
                429,
                "rate_limited",
                "Please wait before trying again.",
                headers={"Retry-After": str(window)},
                retry_after=window,
            )
    user = _verified(state.db, nickname=nickname)
    if not user:
        raise unknown_student()
    if payload.app_id and _blocked(state.db, user["_id"], payload.app_id):
        raise Problem(403, "student_blocked", "This student blocked the app.")
    profile = state.db.web_profiles.find_one({"_id": user["_id"]}) or {}
    if "face_reference" not in profile:
        raise Problem(409, "face_not_enrolled", "Face ID is not set up.")
    if "face_room_at" not in profile:
        raise Problem(
            409,
            "face_recognition_refused",
            "This student turned off recognition at terminals.",
        )
    return subject_of(user)


class Issue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_id: StrictInt


@router.post("/issue")
def issue(payload: Issue, request: Request):
    state = request.app.state
    _bearer(request, getattr(state.settings, "room_bot_token", ""))
    if payload.telegram_id <= 0:
        raise HTTPException(422, "telegram_id: invalid")
    limited(state, "roomqr:" + str(payload.telegram_id), 3)
    user = _verified(state.db, telegram_id=payload.telegram_id)
    if not user:
        raise HTTPException(404, "Not available")
    codes = state.db.web_room_codes
    codes.create_index("expires_at", expireAfterSeconds=0)
    codes.create_index("user")
    token = secrets.token_urlsafe(32)
    codes.delete_many({"user": user["_id"]})
    codes.insert_one(
        {
            "_id": digest(token),
            "user": user["_id"],
            "expires_at": now() + timedelta(seconds=CODE_TTL),
        }
    )
    return {"code": CODE_PREFIX + token, "expires_in": CODE_TTL}
