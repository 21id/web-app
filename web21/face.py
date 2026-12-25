"""Local face capture and comparison against an enrolled reference."""

import hashlib
import hmac
import secrets
from datetime import timedelta
from threading import Lock

from fastapi import APIRouter, Form, HTTPException, Request, Response, UploadFile
from fastapi.routing import APIRoute
from pydantic import StrictBool
from pymongo.errors import DuplicateKeyError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException

from . import face_engine
from .onboarding import (
    Code,
    Nickname,
    begin,
    complete,
    digest,
    limited,
    mac,
    match,
    record_event,
    send_email,
)
from .sessions import current, now

router = APIRouter(prefix="/api/face")

_capture_slot = Lock()
_MAX_REQUEST_BYTES = face_engine.MAX_CAPTURE_BYTES + 64 * 1024
_CAPTURE_SIZE_DETAIL = "Capture a WebM or MP4 video up to 12 MiB"


class CaptureRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def capture(request: Request):
            # FastAPI normally parses multipart before calling the endpoint.
            if not available(request.app.state.settings):
                raise HTTPException(503, "Face ID is unavailable")
            if not _capture_slot.acquire(blocking=False):
                raise HTTPException(503, "Face verification is busy. Try again.")
            received = 0
            oversized = False

            async def receive():
                nonlocal received, oversized
                message = await request.receive()
                if message["type"] == "http.request":
                    received += len(message.get("body", b""))
                    if received > _MAX_REQUEST_BYTES:
                        oversized = True
                        # Use the parser's error path so it closes partial upload files.
                        raise MultiPartException(_CAPTURE_SIZE_DETAIL)
                return message

            try:
                return await handle(Request(request.scope, receive=receive))
            except StarletteHTTPException:
                if oversized:
                    raise HTTPException(422, _CAPTURE_SIZE_DETAIL) from None
                raise
            finally:
                _capture_slot.release()

        return capture


class Start(Nickname):
    enroll: StrictBool
    consent: StrictBool


def initialize(settings):
    face_engine.initialize(settings)


def available(settings):
    return face_engine.available(settings)


def second_factor_ready(state):
    """Face sign-in is only offered when the school-email second factor can be delivered."""
    cfg = state.settings
    if getattr(state, "synthetic_demo", False):
        return True
    return bool(
        getattr(cfg, "smtp_host", "")
        and getattr(cfg, "smtp_sender", "")
        and getattr(cfg, "smtp_login", "")
        and getattr(cfg, "smtp_password", "")
        and len(getattr(cfg, "otp_key", "")) >= 32
    )


def _second_factor(request, response, row):
    """A matched face never opens a session: the same subject must also enter a school-email code."""
    state = request.app.state
    db = state.db
    nick = row["nickname"]
    if not second_factor_ready(state):
        raise HTTPException(503, "Face sign-in needs school email. Use school email.")
    limited(state, "face-email:" + nick, 60)
    limited(
        state,
        "face-email-ip:" + digest(request.client.host if request.client else ""),
        3,
    )
    code = f"{secrets.randbelow(1000000):06d}"
    db.web_logins.update_one(
        {"_id": row["_id"], "state": "checking"},
        {
            "$set": {
                "state": "otp",
                "tries": 5,
                "mac": mac(state, row["_id"], code),
                "expires_at": now() + timedelta(minutes=5),
            }
        },
    )
    if getattr(state, "synthetic_demo", False):
        return {"status": "second_factor", "id": row["_id"], "demo_code": code}
    try:
        send_email(state.settings, nick, code)
    except HTTPException:
        db.web_logins.delete_one({"_id": row["_id"]})
        record_event(db, nick, "face.second_factor", "failed")
        raise
    record_event(db, nick, "face.second_factor", "sent")
    return {"status": "second_factor", "id": row["_id"]}


@router.post("/start")
def start(payload: Start, request: Request, response: Response):
    if not payload.consent:
        raise HTTPException(400, "Consent is required to start the camera check")
    state = request.app.state
    if not available(state.settings):
        raise HTTPException(
            503, "Face ID is unavailable. Use school email or Telegram."
        )
    nick = payload.nickname.lower()
    subject = None
    if payload.enroll:
        device, _, user = current(request)
        if user["nickname"] != nick:
            raise HTTPException(403, "Choose your own account")
        subject = user["_id"]
        grant_query = {
            "_id": device["_id"],
            "face_reauth.subject": subject,
            "face_reauth.at": {"$gt": now() - timedelta(minutes=5)},
        }
        if not state.db.web_devices.find_one(grant_query):
            raise HTTPException(
                428, "Sign in again with school email or Telegram before enrolling"
            )
        limited(state, "face:" + nick, 30)
        if not state.db.web_devices.update_one(
            grant_query, {"$unset": {"face_reauth": ""}}
        ).modified_count:
            raise HTTPException(
                428, "Sign in again with school email or Telegram before enrolling"
            )
    else:
        if not second_factor_ready(state):
            raise HTTPException(
                503, "Face sign-in needs school email. Use school email."
            )
        user = state.db.user.find_one({"nickname": nick, "is_verified": True})
        if not user or not state.db.web_profiles.find_one(
            {"_id": user["_id"], "face_reference": {"$exists": True}}
        ):
            raise HTTPException(403, "Face ID is not enrolled")
        subject = user["_id"]
        limited(state, "face:" + nick, 30)
    state.db.web_profiles.update_one(
        {"_id": subject}, {"$setOnInsert": {"face_generation": 0}}, upsert=True
    )
    profile = state.db.web_profiles.find_one({"_id": subject})
    generation = profile.get("face_generation", 0)
    choices = ["left", "right", "up", "down"]
    directions = []
    for _ in range(4):
        directions.append(
            secrets.choice(
                [d for d in choices if not directions or d != directions[-1]]
            )
        )
    row = begin(
        request,
        response,
        nick,
        "face",
        directions=directions,
        enroll=payload.enroll,
        subject=subject,
        consented_at=now(),
        generation=generation,
        expires_at=now() + timedelta(seconds=90),
    )
    return {"id": row["_id"], "directions": directions, "expires_at": row["expires_at"]}


def finish(
    request: Request,
    response: Response,
    video: UploadFile,
    id: str = Form(max_length=36),
):
    state = request.app.state
    if not available(state.settings):
        raise HTTPException(503, "Face ID is unavailable")
    row = state.db.web_logins.find_one_and_update(
        {**match(request, id), "method": "face"}, {"$set": {"state": "checking"}}
    )
    if not row:
        raise HTTPException(410, "Capture expired. Start again.")
    if row["enroll"] and current(request)[2]["_id"] != row["subject"]:
        raise HTTPException(403, "Account changed")
    if (video.content_type or "").split(";")[0] not in ("video/mp4", "video/webm"):
        raise HTTPException(422, _CAPTURE_SIZE_DETAIL)
    raw = video.file.read(face_engine.MAX_CAPTURE_BYTES + 1)
    if not raw or len(raw) > face_engine.MAX_CAPTURE_BYTES:
        raise HTTPException(422, _CAPTURE_SIZE_DETAIL)
    digest = hmac.new(
        state.settings.face_encryption_key.encode(), raw, hashlib.sha256
    ).hexdigest()
    try:
        state.db.web_face_captures.insert_one({"_id": digest})
    except DuplicateKeyError:
        raise HTTPException(403, "Could not verify this capture") from None
    try:
        embedding = face_engine.inspect(state.settings, raw, row["directions"])
        if embedding is None or row["expires_at"] <= now():
            raise HTTPException(403, "Could not verify this capture")
        if row["enroll"]:
            updated = state.db.web_profiles.update_one(
                {
                    "_id": row["subject"],
                    "$or": [
                        {"face_generation": row["generation"]},
                        {"face_generation": {"$exists": False}},
                    ],
                },
                {
                    "$set": {
                        "face_consent_at": row["consented_at"],
                        "face_reference": face_engine.encrypt(
                            state.settings, embedding
                        ),
                    },
                    "$inc": {"face_generation": 1},
                },
            )
            if not updated.matched_count:
                raise HTTPException(410, "Enrollment was cancelled")
            return {"status": "ready"}
        profile = state.db.web_profiles.find_one({"_id": row["subject"]})
        if not profile or not face_engine.matches(
            face_engine.decrypt(state.settings, profile["face_reference"]),
            embedding,
            state.settings.face_threshold,
        ):
            raise HTTPException(403, "Could not verify this capture")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            503, "Face verification unavailable. Use school email."
        ) from None
    return _second_factor(request, response, row)


router.add_api_route(
    "/finish", finish, methods=["POST"], route_class_override=CaptureRoute
)


@router.post("/verify")
def verify(payload: Code, request: Request, response: Response):
    """Second factor of face sign-in: school-email code for the subject the face matched."""
    state = request.app.state
    if not available(state.settings):
        raise HTTPException(503, "Face ID is unavailable")
    row = state.db.web_logins.find_one_and_update(
        {
            **match(request, payload.id, "otp"),
            "method": "face",
            "enroll": False,
            "tries": {"$gt": 0},
        },
        {"$inc": {"tries": -1}},
    )
    if not row or not hmac.compare_digest(
        row.get("mac", ""), mac(state, payload.id, payload.code)
    ):
        if row:
            record_event(state.db, row["nickname"], "face.second_factor", "failed")
        raise HTTPException(400, "Invalid or expired code")
    user = state.db.user.find_one({"nickname": row["nickname"], "is_verified": True})
    if not user or user["_id"] != row["subject"]:
        raise HTTPException(403, "Account unavailable")
    if not state.db.web_logins.update_one(
        match(request, payload.id, "otp"), {"$set": {"state": "verified"}}
    ).modified_count:
        raise HTTPException(410, "Code already used")
    return complete(request, response, row)


@router.delete("")
def disable(request: Request):
    db = request.app.state.db
    user = current(request)[2]
    db.web_profiles.update_one(
        {"_id": user["_id"]},
        {
            "$unset": {
                "face_consent_at": "",
                "face_reference": "",
                "face_room_at": "",
            },
            "$inc": {"face_generation": 1},
        },
        upsert=True,
    )
    db.web_logins.delete_many({"nickname": user["nickname"], "method": "face"})
    member = "members." + str(user["_id"])
    db.web_devices.update_many({member: "face"}, {"$unset": {member: ""}})
    db.web_devices.delete_many({"members": {}})
    db.web_handoffs.delete_many({"subject": user["_id"], "method": "face"})


@router.get("/room")
def room_status(request: Request):
    user = current(request)[2]
    profile = request.app.state.db.web_profiles.find_one({"_id": user["_id"]}) or {}
    return {
        "enabled": "face_room_at" in profile,
        "enrolled": "face_reference" in profile,
    }


@router.put("/room")
def room_enable(request: Request):
    """Explicit, revocable opt-in to matching by door cameras; needs an enrolled face."""
    user = current(request)[2]
    if not user.get("is_verified"):
        raise HTTPException(403, "Only verified students can enable this")
    updated = request.app.state.db.web_profiles.update_one(
        {"_id": user["_id"], "face_reference": {"$exists": True}},
        {"$set": {"face_room_at": now()}},
    )
    if not updated.matched_count:
        raise HTTPException(409, "Enroll Face ID first")
    return {"enabled": True}


@router.delete("/room")
def room_disable(request: Request):
    user = current(request)[2]
    request.app.state.db.web_profiles.update_one(
        {"_id": user["_id"]}, {"$unset": {"face_room_at": ""}}
    )
    return {"enabled": False}
