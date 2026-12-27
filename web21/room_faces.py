"""Door-camera face matching against a small, caller-supplied roster.

Frames arrive one at a time from the private room-identity endpoint. Nothing is
persisted: no frame, crop or feature leaves this call. Per-camera ephemeral
state keeps only the matched subject, face landmarks and deadlines, and is wiped
on approve, deny, timeout or when the face disappears.

Only verified accounts that enrolled a face AND separately opted in to room
matching (``web_profiles.face_room_at``) can match. A match alone never
approves: the person must also turn their head in a short random sequence of
left/right moves, so a still photo is not enough.

Statuses: ``idle`` (nothing to do), ``left``/``right`` (ask for that head turn),
``approved`` (+subject, nickname) and ``denied``.

``left`` expects the nose to move towards the image's left edge. That is the
person's own left only if the door camera delivers mirrored frames; browser
capture in ``face_engine`` is unmirrored and uses the opposite sign. Nothing in
the camera firmware states which applies, so verify on the real device.
"""

import math
import re
import secrets
import time
from threading import Lock

from . import face_engine

MAX_CANDIDATES = 64
STEPS = 2
STEP_SECONDS = 8.0
SESSION_SECONDS = 25.0
MIN_FRAME_GAP = 0.15
DENY_COOLDOWN = 5.0
MAX_STATES = 256
MARGIN = 0.05
MIN_FACE_FRACTION = 0.18
_NICK = re.compile(r"^[a-z]{1,8}$")
_CAMERA = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")

_lock = Lock()
_states = {}


def _now():
    return time.monotonic()


def _clean(candidates):
    seen = []
    for item in candidates:
        nick = str(item).strip().lower()
        if _NICK.match(nick) and nick not in seen:
            seen.append(nick)
        if len(seen) >= MAX_CANDIDATES:
            break
    return seen


def _roster(settings, db, nicknames):
    """Verified, face-enrolled, room-opted-in roster members: nick -> (subject, reference)."""
    users = db.user.find({"nickname": {"$in": nicknames}, "is_verified": True})
    by_id = {u["_id"]: u["nickname"] for u in users}
    if not by_id:
        return {}
    out = {}
    for profile in db.web_profiles.find(
        {
            "_id": {"$in": list(by_id)},
            "face_reference": {"$exists": True},
            "face_room_at": {"$exists": True},
        }
    ):
        try:
            ref = face_engine.decrypt(settings, profile["face_reference"])
        except Exception:
            continue
        out[by_id[profile["_id"]]] = (str(profile["_id"]), ref)
    return out


def _analyze(settings, frame, horizontal, vertical):
    """Return (landmarks, feature) for exactly one large, centered face, else None."""
    import numpy as np

    _, _, detector, recognizer, _ = face_engine._engine(settings)
    if not face_engine._decoder_slot.acquire(blocking=False):
        raise RuntimeError("Face detector is busy")
    try:
        if frame.ndim != 3 or frame.shape[2] != 3:
            return None
        h, w = frame.shape[:2]
        if not face_engine._size_allowed(w, h):
            return None
        detector.setInputSize((w, h))
        _, faces = detector.detect(frame)
        if faces is None or len(faces) != 1 or not np.isfinite(faces[0]).all():
            return None
        face = faces[0]
        x, y, fw, fh = (float(v) for v in face[:4])
        cx, cy = x + fw / 2, y + fh / 2
        if (
            fw < w * MIN_FACE_FRACTION
            or abs(cx - w / 2) > w * horizontal / 200
            or abs(cy - h / 2) > h * vertical / 200
        ):
            return None
        if face_engine.pose(face) is None:
            return None
        feature = recognizer.feature(recognizer.alignCrop(frame, face)).flatten()
        return [float(v) for v in face[4:14]], feature.tolist()
    finally:
        face_engine._decoder_slot.release()


def _cosine(a, b):
    if len(a) != len(b) or not a:
        return -1.0
    norm = math.hypot(*a) * math.hypot(*b)
    if not norm:
        return -1.0
    score = sum(x * y for x, y in zip(a, b, strict=True)) / norm
    return score if math.isfinite(score) else -1.0


def _best(settings, feature, roster):
    scored = sorted(
        ((_cosine(ref, feature), nick) for nick, (_, ref) in roster.items()),
        reverse=True,
    )
    if not scored or scored[0][0] < settings.face_threshold:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < MARGIN:
        return None
    return scored[0][1]


def reset(camera_id=None):
    with _lock:
        if camera_id is None:
            _states.clear()
        else:
            _states.pop(camera_id, None)


def _prune(now):
    for key in [
        k for k, s in _states.items() if s["expires"] <= now and not s.get("until")
    ]:
        del _states[key]
    while len(_states) >= MAX_STATES:
        _states.pop(next(iter(_states)))


def identify(settings, db, camera_id, frame, candidates, horizontal, vertical, mode):
    """One frame in, one contract dict out. ``frame`` is a BGR ndarray.

    A door match that grants on its own stays off unless the operator explicitly sets ``face_room_standalone``.
    """
    if not getattr(settings, "face_room_standalone", False):
        return {"status": "denied"}
    if (
        not _CAMERA.match(camera_id or "")
        or mode not in ("auto", "button")
        or not 10 <= horizontal <= 100
        or not 10 <= vertical <= 100
    ):
        return {"status": "denied"}
    now = _now()
    with _lock:
        state = _states.get(camera_id)
        if state and state.get("until"):
            if now < state["until"]:
                return {"status": "idle"}
            del _states[camera_id]
            state = None
        if state and (state["expires"] <= now or state["deadline"] <= now):
            del _states[camera_id]
            state = None
        if state and now - state["seen"] < MIN_FRAME_GAP:
            return {"status": "idle"}
        if state:
            state["seen"] = now
    nicks = _clean(candidates)
    if not nicks:
        reset(camera_id)
        return {"status": "idle"}
    roster = _roster(settings, db, nicks)
    if not roster:
        reset(camera_id)
        return {"status": "idle"}
    result = _analyze(settings, frame, horizontal, vertical)
    if result is None:
        with _lock:
            if camera_id in _states and not _states[camera_id].get("until"):
                # Face lost mid-challenge: drop the progress instead of waiting.
                del _states[camera_id]
        return {"status": "idle"}
    points, feature = result
    nick = _best(settings, feature, roster)
    with _lock:
        state = _states.get(camera_id)
        if state is not None and not state.get("until"):
            if nick != state["nickname"] or nick not in roster:
                return _deny(camera_id, now)
            want = state["steps"][state["index"]]
            seen = face_engine.seen_from(state["base"], points)
            if seen is None:
                return {"status": want}
            delta = seen[0] - face_engine._shape(state["base"])[0]
            if (want == "left" and delta < -face_engine.TURN_X) or (
                want == "right" and delta > face_engine.TURN_X
            ):
                state["index"] += 1
                if state["index"] >= len(state["steps"]):
                    del _states[camera_id]
                    return {
                        "status": "approved",
                        "subject": roster[nick][0],
                        "nickname": nick,
                    }
                state["deadline"] = now + STEP_SECONDS
                # Come back to the baseline before the next turn counts.
                state["base"] = points
                return {"status": state["steps"][state["index"]]}
            if (want == "left" and delta > face_engine.TURN_X) or (
                want == "right" and delta < -face_engine.TURN_X
            ):
                return _deny(camera_id, now)
            return {"status": want}
        if nick is None:
            return {"status": "idle"}
        _prune(now)
        steps = []
        for _ in range(STEPS):
            steps.append(
                secrets.choice(
                    [d for d in ("left", "right") if not steps or d != steps[-1]]
                )
            )
        _states[camera_id] = {
            "nickname": nick,
            "base": points,
            "steps": steps,
            "index": 0,
            "seen": now,
            "deadline": now + STEP_SECONDS,
            "expires": now + SESSION_SECONDS,
        }
        return {"status": steps[0]}


def _deny(camera_id, now):
    _states[camera_id] = {"until": now + DENY_COOLDOWN, "expires": now + DENY_COOLDOWN}
    return {"status": "denied"}
