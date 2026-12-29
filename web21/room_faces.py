"""Door-camera face matching against a small, caller-supplied roster.

Frames arrive one at a time from the private room-identity endpoint. Nothing is
persisted: no frame, crop or feature leaves this call. Per-camera ephemeral
state keeps only the matched nickname, face landmarks, deadlines, frame digests
and the small grey face crops of the motion check, and is wiped on approve, deny,
timeout or when the face disappears.

Only verified accounts that enrolled a face AND have room matching switched on
(``web_profiles.face_room_at``) can match. A match alone never approves. The
attempt starts from a face that looks ahead; the person then turns as asked
``STEPS`` times, in a random order with both sides in it, and looks ahead again
between the turns. All frames of the attempt must then pass the passive liveness
checks of face sign-in. A missing model or a failing check denies.

This raises the effort of an attack with pictures. It is not certified
presentation-attack detection, and it has not been measured with real door
cameras.

Every attempt that does not end in approval, also an abandoned one, starts a
short cooldown for the camera and the matched student. A wrong turn, a replayed
frame or a failed liveness check doubles the student's wait each time. A blocked
student's attempts on other cameras end too. Cooldowns live in this process.

Statuses: ``idle`` (nothing to show, also while waiting for the person to look
ahead again), ``left``/``right`` (ask for that head turn), ``approved``
(+subject, nickname) and ``denied``.

``left`` expects the nose to move towards the image's left edge. That is the
person's own left only if the door camera delivers mirrored frames; browser
capture in ``face_engine`` is unmirrored and uses the opposite sign. Nothing in
the camera firmware states which applies, so verify on the real device.
"""

import hashlib
import logging
import math
import re
import secrets
import time
from collections import OrderedDict
from itertools import product
from threading import Lock

from . import face_engine
from .face import search_threshold

MAX_CANDIDATES = 64
STEPS = 3
# Both sides are in every sequence, so one turned picture is never enough.
SEQUENCES = tuple(
    s for s in product(("left", "right"), repeat=STEPS) if len(set(s)) == 2
)
STEP_SECONDS = 8.0
SESSION_SECONDS = 25.0
MIN_FRAME_GAP = 0.15
# Most frames one attempt may use.
MAX_ATTEMPT_FRAMES = 100
# Nose offset (share of eye distance) of a face that looks ahead: the first frame,
# and how close to it the head must come back between turns.
FRONTAL_X = 0.07
RETURN_X = 0.05
DENY_COOLDOWN = 5.0
# A student's cooldown doubles with every remembered strike, up to this.
MAX_COOLDOWN = 300.0
FAILURE_MEMORY = 900.0
MAX_STATES = 256
MAX_BLOCKS = 1024
MAX_DIGESTS = 4096
MARGIN = 0.05
MIN_FACE_FRACTION = 0.18
_NICK = re.compile(r"^[a-z]{1,8}$")
_CAMERA = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")

_lock = Lock()
# Open attempts by camera.
_states = {}
# ("camera", id) or ("student", nickname) -> (blocked until, strikes, forget at).
_blocks = OrderedDict()
# Digests of frames used by any attempt: a live camera never repeats one.
_digests = OrderedDict()


class Busy(RuntimeError):
    pass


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
    """Verified, face-enrolled, room-matching roster members: nick -> (subject, reference)."""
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
    """Return (landmarks, feature, liveness measures, digest) for exactly one large,
    centered face, else None. Raises when a check cannot run."""
    import numpy as np

    _, detector, recognizer, _, spoof = face_engine._engine(settings)
    if not face_engine._decoder_slot.acquire(blocking=False):
        raise Busy("Face detector is busy")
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
        return (
            [float(v) for v in face[4:14]],
            feature.tolist(),
            face_engine._measure(spoof, frame, face[:4]),
            hashlib.sha256(frame.tobytes()).digest(),
        )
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
    threshold = search_threshold(settings.face_threshold, len(roster))
    scored = sorted(
        ((_cosine(ref, feature), nick) for nick, (_, ref) in roster.items()),
        reverse=True,
    )
    if not scored or scored[0][0] < threshold:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < MARGIN:
        return None
    return scored[0][1]


def reset():
    with _lock:
        _states.clear()
        _blocks.clear()
        _digests.clear()


def _blocked(kind, key, now):
    entry = _blocks.get((kind, key))
    return bool(entry) and now < entry[0]


def _fail(camera_id, nickname, now, *, strike=False):
    """End the attempt, if any, and start the cooldowns. Call with ``_lock`` held.

    Only a ``strike`` (evidence of an attack) lengthens the student's wait: walking
    past a camera or showing one picture must not lock a student out.
    """
    _states.pop(camera_id, None)
    key = ("student", nickname)
    until, strikes, forget = _blocks.pop(key, (0.0, 0, 0.0))
    if now >= forget:
        strikes = 0
    wait = DENY_COOLDOWN
    if strike:
        strikes += 1
        wait = min(DENY_COOLDOWN * 2 ** (strikes - 1), MAX_COOLDOWN)
        forget = now + FAILURE_MEMORY
    _blocks[key] = (max(until, now + wait), strikes, forget)
    _blocks[("camera", camera_id)] = (now + DENY_COOLDOWN, 0, now)
    while len(_blocks) > MAX_BLOCKS:
        _blocks.popitem(last=False)


def _abandon(camera_id, now):
    with _lock:
        state = _states.get(camera_id)
        if state:
            _fail(camera_id, state["nickname"], now)


def _deny(camera_id, nickname, now, *, strike=False):
    _fail(camera_id, nickname, now, strike=strike)
    return {"status": "denied"}


def _use(digest):
    _digests[digest] = None
    while len(_digests) > MAX_DIGESTS:
        _digests.popitem(last=False)


def _expire(now):
    """Fail every attempt that ran out of time, as of when it did."""
    for key, state in list(_states.items()):
        ended = min(state["expires"], state["deadline"])
        if ended <= now:
            _fail(key, state["nickname"], ended)


def _make_room(now):
    while len(_states) >= MAX_STATES:
        key = next(iter(_states))
        _fail(key, _states[key]["nickname"], now)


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
        _expire(now)
        state = _states.get(camera_id)
        if _blocked("camera", camera_id, now):
            return {"status": "idle"}
        if state and now - state["seen"] < MIN_FRAME_GAP:
            return {"status": "idle"}
        if state:
            state["seen"] = now
    nicks = _clean(candidates)
    roster = _roster(settings, db, nicks) if nicks else {}
    if not roster:
        _abandon(camera_id, now)
        return {"status": "idle"}
    try:
        result = _analyze(settings, frame, horizontal, vertical)
    except Busy:
        return {"status": "idle"}
    except Exception:
        logging.getLogger(__name__).warning("Door face check could not run")
        _abandon(camera_id, now)
        return {"status": "denied"}
    if result is None:
        # Face lost mid-challenge: the attempt is over.
        _abandon(camera_id, now)
        return {"status": "idle"}
    points, feature, measure, digest = result
    nick = _best(settings, feature, roster)
    with _lock:
        state = _states.get(camera_id)
        if state is None:
            return _start(camera_id, nick, points, measure, digest, now)
        return _advance(camera_id, state, nick, points, measure, digest, roster, now)


def _start(camera_id, nick, points, measure, digest, now):
    shape = face_engine._shape(points)
    if (
        nick is None
        or shape is None
        or abs(shape[0]) > FRONTAL_X
        or digest in _digests
        or _blocked("camera", camera_id, now)
        or _blocked("student", nick, now)
    ):
        return {"status": "idle"}
    _make_room(now)
    _use(digest)
    steps = secrets.choice(SEQUENCES)
    _states[camera_id] = {
        "nickname": nick,
        "base": points,
        "steps": steps,
        "index": 0,
        "returning": False,
        "measures": [measure],
        "seen": now,
        "deadline": now + STEP_SECONDS,
        "expires": now + SESSION_SECONDS,
    }
    return {"status": steps[0]}


def _advance(camera_id, state, nick, points, measure, digest, roster, now):
    name = state["nickname"]
    if _blocked("student", name, now):
        # Another camera's attempt failed: this one ends without a further cooldown.
        del _states[camera_id]
        return {"status": "denied"}
    if digest in _digests:
        return _deny(camera_id, name, now, strike=True)
    if (
        nick != name
        or nick not in roster
        or len(state["measures"]) >= MAX_ATTEMPT_FRAMES
    ):
        return _deny(camera_id, name, now)
    _use(digest)
    state["measures"].append(measure)
    want = state["steps"][state["index"]]
    waiting = {"status": "idle" if state["returning"] else want}
    seen = face_engine.seen_from(state["base"], points)
    if seen is None:
        return waiting
    delta = seen[0] - face_engine._shape(state["base"])[0]
    if state["returning"]:
        if abs(delta) > RETURN_X:
            return waiting
        state["returning"] = False
        state["deadline"] = now + STEP_SECONDS
        return {"status": want}
    turned = -delta if want == "left" else delta
    if turned < -face_engine.TURN_X:
        return _deny(camera_id, name, now, strike=True)
    if turned <= face_engine.TURN_X:
        return waiting
    state["index"] += 1
    if state["index"] < len(state["steps"]):
        state["returning"] = True
        state["deadline"] = now + STEP_SECONDS
        return {"status": "idle"}
    try:
        face_engine._judge(state["measures"])
    except face_engine.CaptureError:
        return _deny(camera_id, name, now, strike=True)
    except Exception:
        return _deny(camera_id, name, now)
    del _states[camera_id]
    _blocks.pop(("student", name), None)
    return {"status": "approved", "subject": roster[name][0], "nickname": name}
