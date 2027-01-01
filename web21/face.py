import hashlib
import hmac
import logging
import math
import secrets
from datetime import timedelta
from itertools import pairwise
from threading import Lock
from uuid import uuid4

from fastapi import APIRouter, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, StrictBool
from pymongo import ReturnDocument
from pymongo.errors import BulkWriteError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException

from . import confirm as approvals
from . import face_engine, security_events
from .app_logins import forget_everywhere
from .client_ip import client_ip, ip_group
from .developers import Problem
from .onboarding import (
    Attempt,
    begin,
    check_budget,
    complete,
    digest,
    limited,
    match,
    record_event,
    spend_budget,
)
from .sessions import (
    FACE_SIGNIN,
    consume_grant,
    current,
    end_trust,
    fresh,
    known_device,
    now,
)

# Bump when the consent text shown before a camera capture changes meaning.
# Version 2 added signing in without a nickname; version 3 added terminals and door
# cameras, with a switch that is on. Sign-in stays valid with version 2.
CONSENT_VERSION = 3
# The text of a page that has no such switch.
CONSENT_WITHOUT_TERMINALS = 2
# References enrolled under an older text are not searched.
SEARCH_CONSENT_VERSION = 2
# How long keyed capture digests are kept to reject an identical re-upload.
CAPTURE_RETENTION = timedelta(days=90)
CAPTURE_ATTEMPTS = 3
# Profile field with the student's own "on" or "off" for terminals.
ROOM_CHOICE = "face_room_choice"
CHALLENGE_LIFETIME = timedelta(seconds=90)
# How long a face sign-in on a new browser waits for the tap in Telegram.
APPROVE_LIFETIME = timedelta(minutes=2)
# Random head turns the server asks for: two at sign-in, three at setup.
DIRECTIONS = face_engine.PROMPTS
SIGN_IN_PROMPTS = 2
SETUP_PROMPTS = 3
# Photos from a screen with a camera come slowly and are judged more strictly.
PANEL_KINDS = ("panel-480",)
PANEL_PROMPTS = 3
PANEL_EXTRA = 0.03
PANEL_FRAMES = 24
TERMINAL_LIFETIME = timedelta(seconds=120)
# Longest pause between two photos of one capture, as the page reports it.
MAX_FRAME_GAP_MS = 30_000
# Failures free of any wait, then waits that double, by what is counted.
LOCK_FREE = {"account": 5, "device": 5, "network": 30}
LOCK_BASE = 30
LOCK_MAX = 3600
LOCK_KEPT = timedelta(hours=24)
RISK_KEPT = timedelta(days=90)
RISK_WEIGHTS = {
    "low_liveness": 0.4,
    "models_disagree": 0.3,
    "screen_pattern": 0.4,
    "outline": 0.3,
    "no_motion": 0.4,
    "jump": 0.3,
    "repeated": 0.5,
    "no_match": 0.4,
    "locked": 0.5,
}
# Searching everyone: the chance that a person who is not enrolled gets somebody's
# name in one search is at most this.
SEARCH_FAR = 0.001
# Lead the best reference must have over the second best.
SEARCH_MARGIN = 0.05
# False accepts per comparison of the recogniser at a threshold (scripts/face_eval.py
# on LFW). The last rate rests on a handful of pairs; a school is harder than LFW,
# which the confirmation step and the margin are there for.
FAR_AT = ((0.40, 2.2e-4), (0.45, 1.9e-5), (0.50, 9e-7))
DEVICE_COOKIE = "__Host-21id_face"
# Live preview frames one challenge may send for on-screen guidance.
LIVE_FRAMES = 300
# Face sign-in budgets as (scope, window seconds, allowed). Only face sign-in is
# blocked; school email, Telegram and passkeys never consult these.
# Starts, so that challenges cannot be redrawn until one fits:
SEARCH_START_BUDGETS = (
    ("face-id-start:{device}", 900, 8),
    ("face-id-start-ip:{ip}", 900, 30),
)
SEARCH_BUDGETS = (
    ("face-id:{device}", 900, 4),
    ("face-id-ip:{ip}", 900, 10),
)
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
_MAX_REQUEST_BYTES = face_engine.MAX_FRAMES * face_engine.MAX_FRAME_BYTES + 64 * 1024
_MAX_FRAME_BYTES = face_engine.MAX_FRAME_BYTES + 4 * 1024

_ERRORS = {
    "face_unavailable": (503, "Face ID is unavailable. Use school email or Telegram."),
    "face_busy": (503, "Face verification is busy. Try again."),
    "consent_required": (400, "Consent is required to start the camera check"),
    "wrong_account": (403, "Choose your own account"),
    "reauth_required": (
        428,
        "Sign in again before setting up Face ID",
    ),
    "telegram_required": (
        403,
        "On a new device Face ID needs Telegram. Use another way to sign in.",
    ),
    "not_approved": (403, "The sign-in was not approved in Telegram."),
    "rate_limited": (429, "Please wait before trying again."),
    "too_many_failures": (
        429,
        "Too many face checks. Use school email or Telegram.",
    ),
    "capture_expired": (410, "Capture expired. Start again."),
    "account_changed": (403, "Account changed"),
    "capture_invalid": (422, "The photos could not be read. Try again."),
    "video_invalid": (422, "The photos are too large. Try again."),
    "capture_reused": (403, "Take new photos"),
    "not_live": (403, "Could not confirm a live person. Look into the camera."),
    "not_recognised": (403, "Face sign-in did not work. Use your nickname."),
    "no_face": (422, "No face seen. Face the camera in good light."),
    "multiple_faces": (422, "Only one person can be in the picture"),
    "face_too_small": (422, "Move closer to the camera"),
    "movement_not_matched": (422, "Turn your head a little, as asked"),
    "not_verified": (403, "Could not verify this capture"),
    "enrollment_cancelled": (410, "Enrollment was cancelled"),
    "account_unavailable": (403, "Account unavailable"),
}


class FaceError(HTTPException):
    """Rendered as ``{code, message, ...}``; ``detail`` mirrors ``message``."""

    def __init__(self, code, **extra):
        status, message = _ERRORS[code]
        super().__init__(status, message)
        self.code = code
        self.extra = extra
        # Named reasons for the risk record; never sent to the visitor.
        self.reasons: list[str] = []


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
    """The submitted photos: one capture at a time per worker."""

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


class Start(BaseModel):
    # Without a nickname the face is searched for among everyone enrolled.
    nickname: str | None = Field(default=None, pattern=r"^[a-zA-Z]{1,8}$")
    enroll: StrictBool
    consent: StrictBool
    room: StrictBool | None = Field(
        default=None,
        description="First setup only: the terminal switch as the student saw it. "
        "Left out by a page without the switch, recognition stays off.",
    )


class Confirm(Attempt):
    accept: StrictBool


def search_threshold(base, enrolled, extra=0.0):
    """The match threshold for a search over ``enrolled`` references.

    Each comparison may only be as likely to be wrong as ``SEARCH_FAR`` shared by
    all of them, read off (and beyond the table, extrapolated from) ``FAR_AT``.
    """
    target = math.log(SEARCH_FAR / max(enrolled, 1))
    pairs = list(pairwise(FAR_AT))
    (low, a), (high, b) = next(
        (pair for pair in pairs if target >= math.log(pair[1][1])), pairs[-1]
    )
    at = low + (high - low) * (target - math.log(a)) / (math.log(b) - math.log(a))
    return max(base + extra, at)


def initialize(settings):
    face_engine.initialize(settings)
    if settings.face_enabled:
        # The simulation misses its targets and no real spoof was tried: scripts/face_eval.py.
        logger.warning("Face ID: sign-in by face alone is not validated")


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
    device = digest(request.cookies.get(DEVICE_COOKIE, ""))
    return [
        (key.format(nickname=nickname, ip=ip, device=device), window, allowed)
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


def _challenge(count):
    """``count`` turns from a random side, each with its own random hold.

    With two sides a turn is never asked twice in a row, so they alternate.
    """
    first = secrets.randbelow(2)
    return {
        "directions": [DIRECTIONS[(first + i) % 2] for i in range(count)],
        # Two or three photos: the page keeps three at each turn it saw.
        "holds": [2 + secrets.randbelow(2) for _ in range(count)],
    }


def screen_face_alone(db):
    """The administrators' choice to let a face alone sign in at a 21ID screen."""
    return bool(
        (db.security_settings.find_one({"_id": "security"}) or {}).get(
            "screen_face_alone"
        )
    )


def _screen_holder(terminal_id):
    return "screen:" + terminal_id


def terminal_approval(state, terminal, approval):
    """``(outcome, user_id)`` of the Telegram approval asked for at this screen."""
    holder = _screen_holder(terminal["_id"])
    row = state.db.web_confirmations.find_one(
        {"_id": approval, "holder": holder, "action": FACE_SIGNIN}
    )
    if not row:
        return "expired", None
    try:
        outcome = approvals.check(state, approval, row["subject"], FACE_SIGNIN, holder)
    except Problem as problem:
        if problem.status_code != 410:
            raise
        return "expired", None
    return outcome, str(row["subject"]) if outcome == "approved" else None


def _lock_keys(request, account):
    device = request.cookies.get(DEVICE_COOKIE, "")
    return {
        "account": account and "account:" + str(account),
        "device": device and "device:" + digest(device),
        "network": "network:" + digest(ip_group(client_ip(request))),
    }


def _check_locks(db, keys):
    """Refuse while any of the account, device or network is waiting."""
    found = db.web_face_locks.find_one(
        {"_id": {"$in": [k for k in keys.values() if k]}, "until": {"$gt": now()}},
        sort=[("until", -1)],
    )
    if found:
        wait = math.ceil((found["until"] - now()).total_seconds())
        raise FaceError("too_many_failures", retry_after=wait)


def _failed(db, keys, kinds):
    """Count a failure; past the free ones each doubles the wait."""
    for kind in kinds:
        if not (key := keys.get(kind)):
            continue
        row = db.web_face_locks.find_one_and_update(
            {"_id": key},
            {"$inc": {"fails": 1}, "$set": {"expires_at": now() + LOCK_KEPT}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        if (over := row["fails"] - LOCK_FREE[kind]) > 0:
            wait = min(LOCK_BASE * 2 ** min(over - 1, 10), LOCK_MAX)
            db.web_face_locks.update_one(
                {"_id": key}, {"$set": {"until": now() + timedelta(seconds=wait)}}
            )


def _risk(db, subject, action, outcome, reasons=()):
    """Why a capture was judged the way it was: names only, no images, kept 90 days."""
    score = min(1.0, sum(RISK_WEIGHTS.get(r, 0.2) for r in reasons))
    db.web_face_risk.insert_one(
        {
            "_id": str(uuid4()),
            "subject": subject,
            "action": action,
            "outcome": outcome,
            "reasons": list(reasons),
            "score": round(score, 2),
            "at": now(),
            "expires_at": now() + RISK_KEPT,
        }
    )


@router.post("/start")
def start(payload: Start, request: Request, response: Response):
    if not payload.consent:
        raise FaceError("consent_required")
    state = request.app.state
    if not available(state.settings):
        raise FaceError("face_unavailable")
    nick = (payload.nickname or "").lower()
    if payload.enroll and not nick:
        raise FaceError("wrong_account")
    cooldown = f"face:{nick}:{digest(ip_group(client_ip(request)))}"
    if payload.enroll:
        device, _, user = current(request)
        if user["nickname"] != nick:
            raise FaceError("wrong_account")
        subject = user["_id"]
        # The grant is consumed by a successful enrollment, so a bad capture can
        # be retried without proving the account again.
        if not fresh(state.db, device, subject, "face_setup"):
            raise FaceError("reauth_required", action="face_setup")
        _cooldown(state, cooldown, 5)
        state.db.web_profiles.update_one(
            {"_id": subject}, {"$setOnInsert": {"face_generation": 0}}, upsert=True
        )
    elif not nick:
        if not request.cookies.get(DEVICE_COOKIE):
            # Counts tries per browser; clearing it still meets the address limit.
            value = secrets.token_urlsafe(24)
            response.set_cookie(
                DEVICE_COOKIE,
                value,
                secure=True,
                httponly=True,
                samesite="lax",
                max_age=365 * 86400,
            )
            request.cookies[DEVICE_COOKIE] = value
        _check_budgets(state, _budgets(request, "", SEARCH_BUDGETS))
        for key, window, allowed in _budgets(request, "", SEARCH_START_BUDGETS):
            if spend_budget(state, key, window) > allowed:
                raise FaceError("too_many_failures")
        subject = None
    else:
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
    if nick and not payload.enroll and "face_reference" not in profile:
        subject = None
    row = begin(
        request,
        response,
        nick,
        "face",
        **_challenge(SETUP_PROMPTS if payload.enroll else SIGN_IN_PROMPTS),
        enroll=payload.enroll,
        room=payload.room,
        subject=subject,
        consented_at=now(),
        consent_version=max(
            CONSENT_WITHOUT_TERMINALS, profile.get("face_consent_version", 0)
        )
        if payload.room is None
        else CONSENT_VERSION,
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
        **_challenge(SETUP_PROMPTS if row["enroll"] else SIGN_IN_PROMPTS),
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


def _room_choice(on):
    """An explicit choice; ``face_room_at`` is the switch that cameras read."""
    stamp = now()
    chosen = {ROOM_CHOICE: "on" if on else "off", "face_room_choice_at": stamp}
    if on:
        return {"$set": {**chosen, "face_room_at": stamp}}
    return {"$set": chosen, "$unset": {"face_room_at": ""}}


def _enroll(request, row, embedding):
    """Store the reference. Only the first one sets the terminal switch."""
    state = request.app.state
    device, _, user = current(request)
    if not consume_grant(state.db, device, user["_id"], "face_setup"):
        raise FaceError("reauth_required", action="face_setup")
    profile = state.db.web_profiles.find_one({"_id": row["subject"]}) or {}
    first = "face_reference" not in profile
    asked = first and row["room"] is not None
    change = _room_choice(row["room"]) if asked else {"$set": {}}
    updated = state.db.web_profiles.update_one(
        {
            "_id": row["subject"],
            "face_reference": {"$exists": not first},
            "$or": [
                {"face_generation": row["generation"]},
                {"face_generation": {"$exists": False}},
            ],
        },
        {
            **change,
            "$set": {
                **change["$set"],
                "face_consent_at": row["consented_at"],
                "face_consent_version": row["consent_version"],
                "face_reference": face_engine.encrypt(state.settings, embedding),
            },
            "$inc": {"face_generation": 1},
        },
    )
    if not updated.matched_count:
        raise FaceError("enrollment_cancelled")
    # A new factor: other browsers must prove themselves again.
    end_trust(state.db, user["_id"], keep=device["_id"])
    if asked and row["room"]:
        uid = user["_id"]
        _audit(request, "face.room.enable", subject=uid, actor=uid, source="setup")


def _frame_digests(settings, images):
    key = settings.face_encryption_key.encode()
    return [hmac.new(key, raw, hashlib.sha256).hexdigest() for raw in images]


def _claim_frames(state, images):
    """Refuse a photo seen before, in this capture or any of the last 90 days."""
    digests = _frame_digests(state.settings, images)
    if len(set(digests)) != len(digests):
        raise face_engine.CaptureError("capture_reused", ["repeated"])
    try:
        state.db.web_face_captures.insert_many(
            [{"_id": d, "at": now()} for d in digests], ordered=False
        )
    except BulkWriteError:
        raise face_engine.CaptureError("capture_reused", ["repeated"]) from None
    return digests


def _check_times(times, count):
    """The page says when each photo was taken: in order, without long holes."""
    try:
        stamps = [float(v) for v in times.split(",")]
    except ValueError:
        raise FaceError("capture_invalid") from None
    if (
        len(stamps) != count
        or not all(map(math.isfinite, stamps))
        or any(not 0 < b - a <= MAX_FRAME_GAP_MS for a, b in pairwise(stamps))
    ):
        raise FaceError("capture_invalid")


def _check_capture(request, row, frames, each):
    """Validate the photos against their challenge and return the face embedding."""
    state = request.app.state
    if not 0 < len(frames) <= face_engine.MAX_FRAMES:
        raise FaceError("capture_invalid")
    images = []
    for frame in frames:
        raw = frame.file.read(face_engine.MAX_FRAME_BYTES + 1)
        if not raw or len(raw) > face_engine.MAX_FRAME_BYTES:
            raise FaceError("capture_invalid")
        images.append(raw)
    claimed = []
    try:
        claimed = _claim_frames(state, images)
        embedding = face_engine.inspect(
            state.settings,
            images,
            row["directions"],
            each,
            face_engine.MAX_FRAMES,
            row.get("holds"),
        )
    except face_engine.CaptureError as error:
        if error.detail:
            # Pose numbers only: which step stopped and how far the turn got.
            logger.warning("face capture %s: %s", error.code, error.detail)
        raised = FaceError(error.code, **error.detail)
        raised.reasons = error.reasons
        raise raised from None
    except Exception:
        # Nothing was judged (busy or broken engine): allow the same photos again.
        state.db.web_face_captures.delete_many({"_id": {"$in": claimed}})
        raise
    if row["expires_at"] <= now():
        raise FaceError("capture_expired")
    return embedding


def _search(state, embedding, each, campus=None, extra=0.0):
    """The profile of the one enrolled student the face clearly is, or None.

    The average must clearly match, and every single photo in ``each`` must match
    that same student best.
    """
    db = state.db
    nearby = {}
    if campus:
        members = db.user.find(
            {"is_verified": True, "campus.short_name": campus}, {"_id": 1}
        )
        nearby = {"_id": {"$in": [u["_id"] for u in members]}}
    profiles = list(
        db.web_profiles.find(
            {
                **nearby,
                "face_reference": {"$exists": True},
                "face_consent_version": {"$gte": SEARCH_CONSENT_VERSION},
            },
            {"face_reference": 1, "face_generation": 1},
        )
    )
    references = [
        (i, face_engine.decrypt(state.settings, p["face_reference"]))
        for i, p in enumerate(profiles)
    ]
    best = face_engine.best_match(
        references,
        embedding,
        search_threshold(
            state.settings.face_threshold,
            len(profiles),
            getattr(state.settings, "face_search_extra", 0.0),
        )
        + extra,
        SEARCH_MARGIN,
    )
    if best is None or any(
        face_engine.best_match(references, one, state.settings.face_threshold, 0)
        != best
        for one in each
    ):
        return None
    return profiles[best]


def _tell(request, user):
    """A match is written down and the matched student is told, confirmed or not."""
    db = request.app.state.db
    db.web_delivery_outbox.insert_one(
        {
            "_id": str(uuid4()),
            "kind": "signin_notice",
            "subject": user["_id"],
            "app_name": "21ID Face ID",
            "device": request.headers.get("user-agent", "")[:120],
            "status": "pending",
            "created_at": now(),
        }
    )
    record_event(db, user["nickname"], "face.identify", "matched")
    _audit(request, "face.identify", subject=user["_id"])


def _identify(request, row, embedding, each):
    """Find who it is and ask them to confirm; nobody is signed in yet."""
    state = request.app.state
    profile = _search(state, embedding, each)
    user = profile and state.db.user.find_one(
        {"_id": profile["_id"], "is_verified": True}
    )
    if not user:
        raise FaceError("not_recognised")
    state.db.web_logins.update_one(
        {"_id": row["_id"], "state": "checking"},
        {
            "$set": {
                "state": "confirm",
                "nickname": user["nickname"],
                "subject": user["_id"],
                "generation": profile.get("face_generation", 0),
                "expires_at": now() + CHALLENGE_LIFETIME,
            }
        },
    )
    _tell(request, user)
    return {"status": "confirm", "id": row["_id"], "nickname": user["nickname"]}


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
    frames: list[UploadFile],
    id: str = Form(max_length=36),
    times: str = Form("", max_length=1024),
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
    search = not enroll and not row["nickname"]
    action = "face.enroll" if enroll else "face.identify" if search else "face.verify"
    keys = _lock_keys(request, None if search or enroll else row["subject"])
    budgets, mismatch = [], []
    if search:
        budgets = _budgets(request, "", SEARCH_BUDGETS)
    elif not enroll:
        budgets = _budgets(request, row["nickname"], FAILURE_BUDGETS)
        mismatch = _budgets(request, row["nickname"], (MISMATCH_BUDGET,))
    try:
        _check_budgets(state, budgets + mismatch)
        if not enroll:
            _check_locks(state.db, keys)
        _check_times(times, len(frames))
        each = []
        embedding = _check_capture(request, row, frames, each)
        if enroll:
            _enroll(request, row, embedding)
        elif search:
            found = _identify(request, row, embedding, each)
            _risk(state.db, None, action, "passed")
            return found
        elif not _matches_enrolled(state, row, embedding):
            raise FaceError("not_verified")
    except FaceError as error:
        reasons = error.reasons
        if error.code in ("not_verified", "not_recognised"):
            reasons = ["no_match"]
        elif error.code == "too_many_failures":
            reasons = ["locked"]
        _risk(state.db, row["subject"], action, "denied", reasons)
        if not enroll and (reasons and error.code != "too_many_failures"):
            # Only a face that did not match counts against the account, so that
            # junk sent for somebody else's nickname cannot lock them out.
            kinds = ["device", "network"]
            if error.code == "not_verified":
                kinds.append("account")
            _failed(state.db, keys, kinds)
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
    _risk(state.db, row["subject"], action, "passed")
    if enroll:
        return {"status": "ready"}
    return _sign_in(request, response, row)


def _succeeded(db, request, row):
    keys = _lock_keys(request, row["subject"])
    db.web_face_locks.delete_many(
        {"_id": {"$in": [k for k in (keys["account"], keys["device"]) if k]}}
    )


def _sign_in(request, response, row):
    """Face alone on a trusted browser; anywhere else also a tap in Telegram."""
    state = request.app.state
    _matched_user(state, row)
    _succeeded(state.db, request, row)
    if known_device(request, row["subject"]):
        return complete(request, response, row)
    user = state.db.user.find_one({"_id": row["subject"]})
    if not approvals.available(state, user):
        state.db.web_logins.delete_one({"_id": row["_id"]})
        raise FaceError("telegram_required")
    sent = approvals.start(request, user, FACE_SIGNIN, row["_id"])
    state.db.web_logins.update_one(
        {"_id": row["_id"], "state": "checking"},
        {
            "$set": {
                "state": "approve",
                "approval": sent["id"],
                "expires_at": now() + APPROVE_LIFETIME,
            }
        },
    )
    return {"status": "approve", "id": row["_id"], "number": sent["number"]}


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
    raw = image.file.read(face_engine.MAX_FRAME_BYTES + 1)
    try:
        track, result = face_engine.observe(
            state.settings,
            raw,
            row["directions"],
            row.get("track"),
            debug,
            row.get("holds"),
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


@router.post("/confirm")
def confirm(payload: Confirm, request: Request, response: Response):
    """ "Is this you?": only a yes signs in the student the search found."""
    state = request.app.state
    if not available(state.settings):
        raise FaceError("face_unavailable")
    row = state.db.web_logins.find_one_and_update(
        {**match(request, payload.id, "confirm"), "method": "face"},
        {"$set": {"state": "checking"}},
    )
    if not row:
        raise FaceError("capture_expired")
    if not payload.accept:
        state.db.web_logins.delete_one({"_id": row["_id"]})
        _spend(state, _budgets(request, "", SEARCH_BUDGETS))
        _audit(request, "face.identify", "denied", row["subject"], reason="not_me")
        return {"status": "rejected"}
    return _sign_in(request, response, row)


class Approval(BaseModel):
    id: str = Field(max_length=36)


@router.post("/approve")
def approve(payload: Approval, request: Request, response: Response):
    """Has the student approved this face sign-in in Telegram?"""
    state = request.app.state
    if not available(state.settings):
        raise FaceError("face_unavailable")
    row = state.db.web_logins.find_one(
        {**match(request, payload.id, "approve"), "method": "face"}
    )
    if not row:
        raise FaceError("capture_expired")
    outcome = approvals.check(
        state, row["approval"], row["subject"], FACE_SIGNIN, row["_id"]
    )
    if outcome == "pending":
        return {"status": "waiting"}
    if outcome != "approved":
        state.db.web_logins.delete_one({"_id": row["_id"]})
        _audit(request, "face.verify", "denied", row["subject"], reason="not_approved")
        raise FaceError("not_approved")
    if not state.db.web_logins.update_one(
        match(request, row["_id"], "approve"), {"$set": {"state": "checking"}}
    ).modified_count:
        raise FaceError("capture_expired")
    _matched_user(state, row)
    return complete(request, response, row)


def _prompt_reached(settings, images, directions, holds=None):
    """Which asked prompt the photos have reached: ``straight`` until centred."""
    track = None
    result = None
    for raw in images:
        track, result = face_engine.observe(
            settings, raw, directions, track, False, holds
        )
    if not result or not result["centered"]:
        return "straight", result
    return (None if result["done"] else directions[result["step"]]), result


def check_terminal_face(state, terminal, frames, named=None, approval=True):
    """Recognise the student in front of a screen with a camera.

    ``frames`` are all JPEG photos of this try so far; no image is kept between calls,
    only the prompts. ``next_prompt`` says what to ask next; with ``user_id`` or
    without a prompt the try is over.
    """

    def answer(prompt=None, *reasons, user=None):
        return {"user_id": user, "next_prompt": prompt, "reasons": list(reasons)}

    if not available(state.settings):
        return answer(None, "unavailable")
    db, key = state.db, terminal["_id"]
    nick = (named or "").lower()
    strict = terminal.get("kind") in PANEL_KINDS
    user = db.user.find_one({"nickname": nick, "is_verified": True}) if nick else None
    keys = {
        "account": user and "account:" + str(user["_id"]),
        "device": "terminal:" + key,
        "network": None,
    }
    try:
        _check_locks(db, keys)
    except FaceError:
        return answer(None, "locked")
    row = db.web_terminal_faces.find_one({"_id": key, "expires_at": {"$gt": now()}})
    if not row or row["named"] != nick or not frames:
        if frames:
            return answer(None, "expired")
        row = {
            "_id": key,
            "named": nick,
            **_challenge(PANEL_PROMPTS if strict else SIGN_IN_PROMPTS),
            "expires_at": now() + TERMINAL_LIFETIME,
        }
        db.web_terminal_faces.replace_one({"_id": key}, row, upsert=True)
        return answer("straight", "continue")
    limit = PANEL_FRAMES if strict else face_engine.MAX_FRAMES
    if len(frames) > limit or any(
        not 0 < len(raw) <= face_engine.MAX_FRAME_BYTES for raw in frames
    ):
        db.web_terminal_faces.delete_one({"_id": key})
        return answer(None, "low_quality")
    try:
        prompt, seen = _prompt_reached(
            state.settings, frames, row["directions"], row.get("holds")
        )
        if prompt is not None or len(frames) < face_engine.MIN_FRAMES:
            if seen and seen["failed"]:
                db.web_terminal_faces.delete_one({"_id": key})
                return answer(None, "prompt_not_done")
            if len(frames) >= limit:
                db.web_terminal_faces.delete_one({"_id": key})
                poor = seen and seen["face"] != "ok"
                return answer(None, "low_quality" if poor else "prompt_not_done")
            return answer(prompt or "straight", "continue")
        # Judged once: these photos cannot be sent again.
        if not db.web_terminal_faces.delete_one({"_id": key}).deleted_count:
            return answer(None, "expired")
        _claim_frames(state, frames)
        each = []
        embedding = face_engine.inspect(
            state.settings,
            frames,
            row["directions"],
            each,
            maximum=limit,
            holds=row.get("holds"),
        )
    except face_engine.CaptureError as error:
        db.web_terminal_faces.delete_one({"_id": key})
        _risk(db, user and user["_id"], "face.terminal", "denied", error.reasons)
        _failed(db, keys, ["device"] if error.reasons else [])
        if error.code in (
            "no_face",
            "face_too_small",
            "multiple_faces",
            "capture_invalid",
        ):
            return answer(None, "low_quality")
        if error.code == "movement_not_matched":
            return answer(None, "prompt_not_done")
        return answer(
            None, "repeated" if error.code == "capture_reused" else "not_live"
        )
    except Exception:
        logger.warning("terminal face check failed")
        return answer(None, "unavailable")
    extra = PANEL_EXTRA if strict else 0.0
    if nick:
        profile = user and db.web_profiles.find_one(
            {"_id": user["_id"], "face_reference": {"$exists": True}}
        )
        found = (
            user
            and profile
            and face_engine.matches(
                face_engine.decrypt(state.settings, profile["face_reference"]),
                embedding,
                state.settings.face_threshold + extra,
            )
        )
    else:
        campus = terminal.get("campus") if strict else None
        match_ = _search(state, embedding, each, campus=campus, extra=extra)
        user = match_ and db.user.find_one({"_id": match_["_id"], "is_verified": True})
        found = bool(user)
    if not found or not user or user.get("deletion_locked_at"):
        _risk(db, user and user["_id"], "face.terminal", "denied", ["no_match"])
        _failed(db, keys, ["device", "account"])
        return answer(None, "no_match")
    _risk(db, user["_id"], "face.terminal", "passed")
    record_event(db, user["nickname"], "face.terminal", "matched")
    # A door asks who it is (``approval=False``). A screen that starts a session also
    # takes a tap in Telegram, unless the administrators allow a face alone.
    if not approval or screen_face_alone(db):
        return answer(None, user=str(user["_id"]))
    if not approvals.available(state, user):
        return answer(None, "no_telegram")
    place = (terminal.get("name"), terminal.get("location"), terminal.get("campus"))
    sent = approvals.send(
        state,
        user,
        FACE_SIGNIN,
        _screen_holder(key),
        device=("21ID screen: " + ", ".join(filter(None, place)))[:80],
    )
    return {**answer(None, "approve"), "approve": sent["id"], "number": sent["number"]}


def revoke(db, user):
    """Remove the face reference and every sign-in that depends on it.

    The terminal choice stays, so that an earlier off outlives a new setup.
    """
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
    forget_everywhere(request.app.state, user)
    revoke(request.app.state.db, user)
    end_trust(request.app.state.db, user["_id"], keep=request.state.device_id)
    _audit(request, "face.remove", subject=user["_id"], actor=user["_id"])


@router.get("/room")
def room_status(request: Request):
    user = current(request)[2]
    profile = request.app.state.db.web_profiles.find_one({"_id": user["_id"]}) or {}
    return {
        "enabled": "face_room_at" in profile,
        "enrolled": "face_reference" in profile,
        # None: enrolled before the choice was recorded, so the switch stayed off.
        "choice": profile.get(ROOM_CHOICE)
        or ("on" if "face_room_at" in profile else None),
    }


@router.put("/room")
def room_enable(request: Request):
    """Turn matching by terminals and door cameras on; needs an enrolled face."""
    user = current(request)[2]
    if not user.get("is_verified"):
        raise HTTPException(403, "Only verified students can enable this")
    updated = request.app.state.db.web_profiles.update_one(
        {"_id": user["_id"], "face_reference": {"$exists": True}},
        _room_choice(True),
    )
    if not updated.matched_count:
        raise HTTPException(409, "Enroll Face ID first")
    _audit(request, "face.room.enable", subject=user["_id"], actor=user["_id"])
    return {"enabled": True}


@router.delete("/room")
def room_disable(request: Request):
    user = current(request)[2]
    request.app.state.db.web_profiles.update_one(
        {"_id": user["_id"]}, _room_choice(False), upsert=True
    )
    _audit(request, "face.room.disable", subject=user["_id"], actor=user["_id"])
    return {"enabled": False}
