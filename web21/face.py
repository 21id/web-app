"""One-to-one comparison against a trusted reference, never a profile upload."""

import math
import secrets
from datetime import timedelta

import httpx
from fastapi import APIRouter, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StrictBool

from .onboarding import Nickname, begin, complete, limited, match
from .sessions import current, now

router = APIRouter(prefix="/api/face")


class Start(Nickname):
    enroll: StrictBool
    consent: StrictBool


class Evidence(BaseModel):
    model_config = ConfigDict(strict=True)
    challenge: str
    nickname: str
    live: bool
    single_face: bool
    directions: list[str]
    reference: list[FiniteFloat] = Field(min_length=128, max_length=1024)
    capture: list[FiniteFloat] = Field(min_length=128, max_length=1024)


def available(settings):
    return bool(
        getattr(settings, "face_endpoint", "").startswith("https://")
        and settings.face_key
        and settings.face_threshold
    )


def matches(proof: Evidence, row, threshold: float):
    if (
        not proof.live
        or not proof.single_face
        or proof.challenge != row["_id"]
        or proof.nickname != row["nickname"]
        or proof.directions != row["directions"]
    ):
        return False
    a, b = proof.reference, proof.capture
    if len(a) != len(b):
        return False
    norm = math.hypot(*a) * math.hypot(*b)
    if not norm or not math.isfinite(norm):
        return False
    score = sum(x * y for x, y in zip(a, b, strict=True)) / norm
    return math.isfinite(score) and score >= threshold


@router.post("/start")
def start(payload: Start, request: Request, response: Response):
    state = request.app.state
    if not payload.consent:
        raise HTTPException(400, "Consent is required to start the camera check")
    if not available(state.settings):
        raise HTTPException(
            503, "Face ID is unavailable. Use school email or Telegram."
        )
    nick = payload.nickname.lower()
    subject = None
    if payload.enroll:
        user = current(request)[2]
        if user["nickname"] != nick:
            raise HTTPException(403, "Choose your own account")
        subject = user["_id"]
    limited(state, "face:" + nick, 30)
    directions = secrets.SystemRandom().sample(["left", "right", "up", "down"], 4)
    row = begin(
        request,
        response,
        nick,
        "face",
        directions=directions,
        enroll=payload.enroll,
        subject=subject,
        consented_at=now(),
        expires_at=now() + timedelta(seconds=90),
    )
    return {"id": row["_id"], "directions": directions, "expires_at": row["expires_at"]}


@router.post("/finish")
def finish(
    request: Request,
    response: Response,
    video: UploadFile,
    id: str = Form(max_length=36),
):
    state = request.app.state
    cfg = state.settings
    if not available(cfg):
        raise HTTPException(503, "Face ID is unavailable")
    query = {**match(request, id), "method": "face"}
    row = state.db.web_logins.find_one_and_update(
        query, {"$set": {"state": "checking"}}
    )
    if not row:
        raise HTTPException(410, "Capture expired. Start again.")
    if row["enroll"] and current(request)[2]["_id"] != row["subject"]:
        raise HTTPException(403, "Account changed")
    raw = video.file.read(12 * 1024 * 1024 + 1)
    if (
        not raw
        or len(raw) > 12 * 1024 * 1024
        or (video.content_type or "").split(";")[0] not in ("video/mp4", "video/webm")
    ):
        raise HTTPException(422, "Capture a WebM or MP4 video up to 12 MiB")
    try:
        # The provider must independently extract motion, detect replay and
        # presentation attacks and load the reference from School 21.
        result = httpx.post(
            cfg.face_endpoint,
            headers={"Authorization": "Bearer " + cfg.face_key},
            data={
                "challenge": id,
                "nickname": row["nickname"],
                "directions": ",".join(row["directions"]),
            },
            files={"video": ("capture", raw, video.content_type)},
            timeout=20,
            follow_redirects=False,
        )
        evidence = Evidence.model_validate(result.raise_for_status().json())
    except httpx.HTTPError, ValueError:
        raise HTTPException(
            503, "Face verification unavailable. Use school email."
        ) from None
    if not matches(evidence, row, cfg.face_threshold) or row["expires_at"] <= now():
        raise HTTPException(403, "Could not verify this capture")
    if row["enroll"]:
        state.db.web_profiles.update_one(
            {"_id": row["subject"]},
            {"$set": {"face_consent_at": row["consented_at"]}},
            upsert=True,
        )
        return {"status": "ready"}
    existing = state.db.user.find_one(
        {"nickname": row["nickname"], "is_verified": True}
    )
    if existing and not state.db.web_profiles.find_one(
        {"_id": existing["_id"], "face_consent_at": {"$exists": True}}
    ):
        raise HTTPException(
            403, "Enable Face ID in your profile after signing in with email."
        )
    return complete(request, response, row)


@router.delete("")
def disable(request: Request):
    db = request.app.state.db
    user = current(request)[2]
    db.web_profiles.update_one(
        {"_id": user["_id"]}, {"$unset": {"face_consent_at": ""}}
    )
    db.web_logins.delete_many({"nickname": user["nickname"], "method": "face"})
    member = "members." + str(user["_id"])
    db.web_devices.update_many({member: "face"}, {"$unset": {member: ""}})
    db.web_devices.delete_many({"members": {}})
    db.web_handoffs.delete_many({"subject": user["_id"], "method": "face"})
