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
from .onboarding import Nickname, begin, complete, limited, match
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
    return complete(request, response, row)


router.add_api_route(
    "/finish", finish, methods=["POST"], route_class_override=CaptureRoute
)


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
