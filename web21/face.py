import hashlib
import hmac
import logging
import secrets
from datetime import timedelta
from threading import Lock

from fastapi import APIRouter, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import StrictBool
from pymongo.errors import DuplicateKeyError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException

from . import face_engine, security_events
from .client_ip import client_ip, ip_group
from .onboarding import (
    Code,
    Nickname,
    begin,
    check_budget,
    complete,
    digest,
    language_of,
    limited,
    mac,
    match,
    record_event,
    send_email,
    spend_budget,
)
from .sessions import current, now

# Bump when the consent text shown before a camera capture changes meaning.
CONSENT_VERSION = 1
# How long keyed capture digests are kept to reject an identical re-upload.
CAPTURE_RETENTION = timedelta(days=90)
CAPTURE_ATTEMPTS = 3
CHALLENGE_LIFETIME = timedelta(seconds=90)
GRANT_LIFETIME = timedelta(minutes=5)
# Each capture asks for all four head turns once, in a random order (24 orders).
DIRECTIONS = ("left", "right", "up", "down")
# Live preview frames one challenge may send for on-screen guidance.
LIVE_FRAMES = 300
# Face sign-in budgets as (scope, window seconds, allowed). Only face sign-in is
# blocked; school email, Telegram and passkeys never consult these.
# Starts, so that challenges cannot be redrawn until one fits:
START_BUDGETS = (
    ("face-start:{nickname}:{ip}", 900, 6),
    ("face-start-ip:{ip}", 900, 40),
)
FAILURE_BUDGETS = (
    ("face:{nickname}:{ip}", 900, 5),
    ("face-ip:{ip}", 900, 20),
)
# Charged only for a capture that was judged and did not match. Anything cheaper
# would let a stranger block a student's face sign-in with junk uploads.
MISMATCH_BUDGET = ("face-nick:{nickname}", 3600, 20)

_capture_slot = Lock()
_MAX_REQUEST_BYTES = face_engine.MAX_CAPTURE_BYTES + 64 * 1024
_MAX_FRAME_BYTES = face_engine.MAX_LIVE_BYTES + 4 * 1024

_ERRORS = {
    "face_unavailable": (503, "Face ID is unavailable. Use school email or Telegram."),
    "face_busy": (503, "Face verification is busy. Try again."),
    "consent_required": (400, "Consent is required to start the camera check"),
    "wrong_account": (403, "Choose your own account"),
    "reauth_required": (
        428,
        "Sign in again before setting up Face ID",
    ),
    "rate_limited": (429, "Please wait before trying again."),
    "too_many_failures": (
        429,
        "Too many face checks. Use school email or Telegram.",
    ),
    "capture_expired": (410, "Capture expired. Start again."),
    "account_changed": (403, "Account changed"),
    "video_invalid": (422, "Capture a WebM or MP4 video up to 12 MiB"),
    "video_unreadable": (422, "This video could not be read. Record again."),
    "video_too_short": (422, "The video is too short. Follow every prompt."),
    "capture_reused": (403, "Record a new video"),
    "no_face": (422, "No face seen. Face the camera in good light."),
    "multiple_faces": (422, "Only one person can be in the picture"),
    "face_too_small": (422, "Move closer to the camera"),
    "movement_not_matched": (422, "Turn your head as each prompt asks"),
    "not_verified": (403, "Could not verify this capture"),
    "enrollment_cancelled": (410, "Enrollment was cancelled"),
    "email_unavailable": (503, "Face sign-in needs school email. Use school email."),
    "code_invalid": (400, "Invalid or expired code"),
    "code_used": (410, "Code already used"),
    "account_unavailable": (403, "Account unavailable"),
}


class FaceError(HTTPException):
    """Rendered as ``{code, message, ...}``; ``detail`` mirrors ``message``."""

    def __init__(self, code, **extra):
        status, message = _ERRORS[code]
        super().__init__(status, message)
        self.code = code
        self.extra = extra


class FaceRoute(APIRoute):
    def get_route_handler(self):
        handle = self.inner_handler()

        async def render(request: Request):
            try:
                return await handle(request)
            except FaceError as error:
                wait = error.extra.get("retry_after")
                return JSONResponse(
                    {
                        "code": error.code,
                        "message": error.detail,
                        "detail": error.detail,
                        **error.extra,
                    },
                    status_code=error.status_code,
                    headers={"Retry-After": str(wait)} if wait else None,
                )

        return render

    def inner_handler(self):
        return super().get_route_handler()


class UploadRoute(FaceRoute):
    """A multipart route whose body is bounded while it is being parsed."""

    max_bytes = _MAX_FRAME_BYTES

    def inner_handler(self):
        handle = super().inner_handler()

        async def upload(request: Request):
            # FastAPI normally parses multipart before calling the endpoint.
            if not available(request.app.state.settings):
                raise FaceError("face_unavailable")
            received = 0
            oversized = False

            async def receive():
                nonlocal received, oversized
                message = await request.receive()
                if message["type"] == "http.request":
                    received += len(message.get("body", b""))
                    if received > self.max_bytes:
                        oversized = True
                        # Use the parser's error path so it closes partial upload files.
                        raise MultiPartException("Capture too large")
                return message

            try:
                return await handle(Request(request.scope, receive=receive))
            except StarletteHTTPException:
                if oversized:
                    raise FaceError("video_invalid") from None
                raise

        return upload


class CaptureRoute(UploadRoute):
    """The recorded clip: one at a time per worker."""

    max_bytes = _MAX_REQUEST_BYTES

    def inner_handler(self):
        handle = super().inner_handler()

        async def capture(request: Request):
            if not available(request.app.state.settings):
                raise FaceError("face_unavailable")
            if not _capture_slot.acquire(blocking=False):
                raise FaceError("face_busy", retry_after=5)
            try:
                return await handle(request)
            finally:
                _capture_slot.release()

        return capture


router = APIRouter(prefix="/api/face", route_class=FaceRoute)
logger = logging.getLogger(__name__)


class Start(Nickname):
    enroll: StrictBool
    consent: StrictBool


def initialize(settings):
    face_engine.initialize(settings)


def available(settings):
    return face_engine.available(settings)


async def indexes(db):
    # Digests stored before retention existed start their clock now.
    db.web_face_captures.update_many(
        {"at": {"$exists": False}}, {"$set": {"at": now()}}
    )
    db.web_face_captures.create_index(
        "at", expireAfterSeconds=int(CAPTURE_RETENTION.total_seconds())
    )


def _audit(request, action, outcome="ok", subject=None, actor=None, **meta):
    """Security history. ``meta`` carries reason codes only, never scores or face data."""
    security_events.write(
        request.app.state.db,
        action=action,
        outcome=outcome,
        actor_id=actor,
        subject_id=subject,
        request=request,
        method="face",
        meta=meta,
    )


def _cooldown(state, key, seconds):
    try:
        limited(state, key, seconds)
    except HTTPException as error:
        if error.status_code != 429:
            raise
        raise FaceError("rate_limited", retry_after=seconds) from None


def _budgets(request, nickname, budgets):
    ip = digest(ip_group(client_ip(request)))
    return [
        (key.format(nickname=nickname, ip=ip), window, allowed)
        for key, window, allowed in budgets
    ]


def _check_budgets(state, budgets):
    for key, _, allowed in budgets:
        try:
            check_budget(state, key, allowed)
        except HTTPException as error:
            if error.status_code != 429:
                raise
            raise FaceError("too_many_failures") from None


def _spend(state, budgets):
    for key, window, _ in budgets:
        spend_budget(state, key, window)


def _directions():
    return secrets.SystemRandom().sample(DIRECTIONS, len(DIRECTIONS))


def _grant_query(device, subject):
    return {
        "_id": device["_id"],
        "face_reauth.subject": subject,
        "face_reauth.at": {"$gt": now() - GRANT_LIFETIME},
    }


def email_code_required(settings):
    return getattr(settings, "face_email_code", False)


def second_factor_ready(state):
    """Whether the optional school-email code can be delivered."""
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
    """With ``FACE_EMAIL_CODE`` the matched student must also enter a school-email code."""
    state = request.app.state
    db = state.db
    nick = row["nickname"]
    if not second_factor_ready(state):
        raise FaceError("email_unavailable")
    _cooldown(state, "face-email:" + nick, 60)
    _cooldown(state, "face-email-ip:" + digest(ip_group(client_ip(request))), 3)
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
        send_email(state.settings, nick, code, language_of(db, nick))
    except HTTPException:
        db.web_logins.delete_one({"_id": row["_id"]})
        record_event(db, nick, "face.second_factor", "failed")
        _audit(request, "face.second_factor", "failed", row["subject"])
        raise FaceError("email_unavailable") from None
    record_event(db, nick, "face.second_factor", "sent")
    _audit(request, "face.second_factor", subject=row["subject"])
    return {"status": "second_factor", "id": row["_id"]}


@router.post("/start")
def start(payload: Start, request: Request, response: Response):
    if not payload.consent:
        raise FaceError("consent_required")
    state = request.app.state
    if not available(state.settings):
        raise FaceError("face_unavailable")
    nick = payload.nickname.lower()
    cooldown = f"face:{nick}:{digest(ip_group(client_ip(request)))}"
    if payload.enroll:
        device, _, user = current(request)
        if user["nickname"] != nick:
            raise FaceError("wrong_account")
        subject = user["_id"]
        # The grant is consumed by a successful enrollment, so a bad capture can
        # be retried without proving the account again.
        if not state.db.web_devices.find_one(_grant_query(device, subject)):
            raise FaceError("reauth_required")
        _cooldown(state, cooldown, 5)
        state.db.web_profiles.update_one(
            {"_id": subject}, {"$setOnInsert": {"face_generation": 0}}, upsert=True
        )
    else:
        if email_code_required(state.settings) and not second_factor_ready(state):
            raise FaceError("email_unavailable")
        _check_budgets(
            state, _budgets(request, nick, (*FAILURE_BUDGETS, MISMATCH_BUDGET))
        )
        _cooldown(state, cooldown, 5)
        # Counted before the challenge is drawn, so parallel starts cannot overrun.
        for key, window, allowed in _budgets(request, nick, START_BUDGETS):
            if spend_budget(state, key, window) > allowed:
                raise FaceError("too_many_failures")
        # Unknown and unenrolled nicknames get the same challenge and fail later,
        # exactly like a face that does not match.
        user = state.db.user.find_one({"nickname": nick, "is_verified": True})
        subject = user["_id"] if user else None
    profile = state.db.web_profiles.find_one({"_id": subject}) or {}
    if not payload.enroll and "face_reference" not in profile:
        subject = None
    row = begin(
        request,
        response,
        nick,
        "face",
        directions=_directions(),
        enroll=payload.enroll,
        subject=subject,
        consented_at=now(),
        consent_version=CONSENT_VERSION,
        generation=profile.get("face_generation", 0),
        attempts=CAPTURE_ATTEMPTS,
        expires_at=now() + CHALLENGE_LIFETIME,
    )
    return {
        "id": row["_id"],
        "directions": row["directions"],
        "expires_at": row["expires_at"],
    }


def _retry(db, row, refund):
    """Reopen the challenge with new directions; None once its attempts are spent."""
    attempts = row["attempts"] - (0 if refund else 1)
    if attempts <= 0:
        return None
    retry = {
        "directions": _directions(),
        "expires_at": now() + CHALLENGE_LIFETIME,
    }
    if not db.web_logins.update_one(
        {"_id": row["_id"], "state": "checking"},
        {
            "$set": {**retry, "state": "new", "attempts": attempts},
            "$unset": {"track": "", "frames": ""},
        },
    ).modified_count:
        return None
    return {
        "id": row["_id"],
        "directions": retry["directions"],
        "expires_at": retry["expires_at"].isoformat(),
    }


def _enroll(request, row, embedding):
    state = request.app.state
    device, _, user = current(request)
    if not state.db.web_devices.update_one(
        _grant_query(device, user["_id"]), {"$unset": {"face_reauth": ""}}
    ).modified_count:
        raise FaceError("reauth_required")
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
                "face_consent_version": row["consent_version"],
                "face_reference": face_engine.encrypt(state.settings, embedding),
            },
            "$inc": {"face_generation": 1},
        },
    )
    if not updated.matched_count:
        raise FaceError("enrollment_cancelled")


def _check_capture(request, row, video):
    """Validate one upload against its challenge and return the face embedding."""
    state = request.app.state
    if (video.content_type or "").split(";")[0] not in ("video/mp4", "video/webm"):
        raise FaceError("video_invalid")
    raw = video.file.read(face_engine.MAX_CAPTURE_BYTES + 1)
    if not raw or len(raw) > face_engine.MAX_CAPTURE_BYTES:
        raise FaceError("video_invalid")
    capture = hmac.new(
        state.settings.face_encryption_key.encode(), raw, hashlib.sha256
    ).hexdigest()
    try:
        state.db.web_face_captures.insert_one({"_id": capture, "at": now()})
    except DuplicateKeyError:
        raise FaceError("capture_reused") from None
    try:
        embedding = face_engine.inspect(state.settings, raw, row["directions"])
    except face_engine.CaptureError as error:
        if error.detail:
            # Pose numbers only: which step stopped and how far the turn got.
            logger.warning("face capture %s: %s", error.code, error.detail)
        raise FaceError(error.code, **error.detail) from None
    except Exception:
        # Nothing was judged (busy or broken engine): allow the same file again.
        state.db.web_face_captures.delete_one({"_id": capture})
        raise
    if row["expires_at"] <= now():
        raise FaceError("capture_expired")
    return embedding


def _matches_enrolled(state, row, embedding):
    profile = row["subject"] and state.db.web_profiles.find_one({"_id": row["subject"]})
    return bool(
        profile
        and "face_reference" in profile
        and face_engine.matches(
            face_engine.decrypt(state.settings, profile["face_reference"]),
            embedding,
            state.settings.face_threshold,
        )
    )


def _matched_user(state, row):
    """The verified account the face matched must still own the typed nickname."""
    user = state.db.user.find_one({"nickname": row["nickname"], "is_verified": True})
    if not user or user["_id"] != row["subject"]:
        raise FaceError("account_unavailable")


def finish(
    request: Request,
    response: Response,
    video: UploadFile,
    id: str = Form(max_length=36),
):
    state = request.app.state
    if not available(state.settings):
        raise FaceError("face_unavailable")
    row = state.db.web_logins.find_one_and_update(
        {**match(request, id), "method": "face"}, {"$set": {"state": "checking"}}
    )
    if not row:
        raise FaceError("capture_expired")
    enroll = row["enroll"]
    actor = None
    if enroll:
        actor = current(request)[2]["_id"]
        if actor != row["subject"]:
            raise FaceError("account_changed")
    action = "face.enroll" if enroll else "face.verify"
    budgets, mismatch = [], []
    if not enroll:
        budgets = _budgets(request, row["nickname"], FAILURE_BUDGETS)
        mismatch = _budgets(request, row["nickname"], (MISMATCH_BUDGET,))
    try:
        _check_budgets(state, budgets + mismatch)
        embedding = _check_capture(request, row, video)
        if enroll:
            _enroll(request, row, embedding)
        elif not _matches_enrolled(state, row, embedding):
            raise FaceError("not_verified")
    except FaceError as error:
        if error.code != "too_many_failures":
            _spend(state, budgets)
            if error.code == "not_verified":
                _spend(state, mismatch)
            if error.code not in ("reauth_required", "enrollment_cancelled"):
                if retry := _retry(state.db, row, refund=False):
                    error.extra["retry"] = retry
        _audit(request, action, "denied", row["subject"], actor, reason=error.code)
        raise
    except HTTPException:
        raise
    except Exception:
        error = FaceError("face_unavailable")
        if retry := _retry(state.db, row, refund=True):
            error.extra["retry"] = retry
        _audit(request, action, "failed", row["subject"], actor, reason=error.code)
        raise error from None
    _audit(request, action, subject=row["subject"], actor=actor)
    if enroll:
        return {"status": "ready"}
    if email_code_required(state.settings):
        return _second_factor(request, response, row)
    _matched_user(state, row)
    return complete(request, response, row)


def frame(
    request: Request,
    image: UploadFile,
    id: str = Form(max_length=36),
    debug: bool = Form(False),
):
    """Say how far the asked head turn got. Guidance only: ``/finish`` decides."""
    state = request.app.state
    row = state.db.web_logins.find_one_and_update(
        {
            **match(request, id),
            "method": "face",
            "$or": [{"frames": {"$exists": False}}, {"frames": {"$lt": LIVE_FRAMES}}],
        },
        {"$inc": {"frames": 1}},
    )
    if not row:
        raise FaceError("capture_expired")
    raw = image.file.read(face_engine.MAX_LIVE_BYTES + 1)
    try:
        track, result = face_engine.observe(
            state.settings, raw, row["directions"], row.get("track"), debug
        )
    except face_engine.CaptureError as error:
        raise FaceError(error.code) from None
    state.db.web_logins.update_one(match(request, id), {"$set": {"track": track}})
    return result


router.add_api_route(
    "/frame", frame, methods=["POST"], route_class_override=UploadRoute
)
router.add_api_route(
    "/finish", finish, methods=["POST"], route_class_override=CaptureRoute
)


@router.post("/verify")
def verify(payload: Code, request: Request, response: Response):
    """Optional school-email code for the subject the face matched."""
    state = request.app.state
    if not available(state.settings):
        raise FaceError("face_unavailable")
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
            _audit(request, "face.second_factor", "denied", row["subject"])
        # ``tries`` is the value before this attempt was counted.
        raise FaceError("code_invalid", attempts_left=row["tries"] - 1 if row else 0)
    _matched_user(state, row)
    if not state.db.web_logins.update_one(
        match(request, payload.id, "otp"), {"$set": {"state": "verified"}}
    ).modified_count:
        raise FaceError("code_used")
    return complete(request, response, row)


def revoke(db, user):
    """Remove the face reference and every sign-in that depends on it."""
    db.web_profiles.update_one(
        {"_id": user["_id"]},
        {
            "$unset": {
                "face_consent_at": "",
                "face_consent_version": "",
                "face_reference": "",
                "face_room_at": "",
            },
            "$inc": {"face_generation": 1},
        },
        upsert=True,
    )
    db.web_logins.delete_many({"nickname": user["nickname"], "method": "face"})
    member = "members." + str(user["_id"])
    # Sessions store the enrollment generation: "face:<n>".
    db.web_devices.update_many(
        {member: {"$regex": "^face(:|$)"}}, {"$unset": {member: ""}}
    )
    db.web_devices.delete_many({"members": {}})
    db.web_handoffs.delete_many({"subject": user["_id"], "method": "face"})


@router.delete("")
def disable(request: Request):
    user = current(request)[2]
    revoke(request.app.state.db, user)
    _audit(request, "face.remove", subject=user["_id"], actor=user["_id"])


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
    _audit(request, "face.room.enable", subject=user["_id"], actor=user["_id"])
    return {"enabled": True}


@router.delete("/room")
def room_disable(request: Request):
    user = current(request)[2]
    request.app.state.db.web_profiles.update_one(
        {"_id": user["_id"]}, {"$unset": {"face_room_at": ""}}
    )
    _audit(request, "face.room.disable", subject=user["_id"], actor=user["_id"])
    return {"enabled": False}
