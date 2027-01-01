"""Local, explicitly provisioned OpenCV face recognition.

Liveness is a passive anti-spoofing model, screen checks and one small head turn.
None of it is certified presentation-attack detection.
"""

import hashlib
import logging
import math
from itertools import pairwise
from threading import Lock
from typing import Any

MAX_EDGE = 1280
MAX_PIXELS = 1280 * 720
# Door cameras (room_faces) ask for a larger sideways turn.
TURN_X = 0.12
# Sign-in and setup ask for a small turn: nose movement away from the person's OWN
# straight-ahead pose, as a share of eye distance. Roughly 9 degrees.
TURN = 0.06
# What can be asked; the server picks the order and how long each must be held.
PROMPTS = ("left", "right")
# A turn must be seen in this many consecutive frames.
HOLD_SAMPLES = 2
# Straight ahead: this many consecutive frames that agree with each other.
CENTER_SAMPLES = 3
CENTER_SPREAD = 0.04
CENTER_MAX_X = 0.2
# A turn the other way counts as wrong; more than MAX_WRONG of them fail.
MAX_WRONG = 2
# A capture is a short run of JPEG photos, the same ones the live guidance saw.
MIN_FRAMES = 5
MAX_FRAMES = 16
MAX_FRAME_BYTES = 96 * 1024
MAX_FRAME_EDGE = 640
# Every frame must show the person of the straight-ahead frames. Turns are small
# and the photos seconds apart, so this is as strict as a search (false accept
# about 1e-6 per comparison).
SAME_PERSON = 0.5
# YuNet confidence. Hair over the forehead costs a few points; faces stay above 0.8.
DETECTOR_SCORE = 0.75
# MiniFASNet V2 and V1SE (Silent-Face-Anti-Spoofing): the face box is enlarged by
# these factors, and class 1 of the output means a live face.
SPOOF_SCALES = (2.7, 4.0)
MIN_LIVE = 0.6
# Every frame must reach this, and each model on its own must average this over them.
MIN_LIVE_FRAME = 0.3
MIN_LIVE_MODEL = 0.5
# A head does not teleport between two photos: nose pose (share of eye distance),
# face centre and size (shares of the face width).
MAX_POSE_JUMP = 0.45
MAX_BOX_SHIFT = 1.0
MAX_BOX_SCALE = 1.6
# A screen's pixel grid shows as a spike in the face spectrum; webcam faces of
# real people measured up to 20, photographed pixel grids in the hundreds.
MAX_MOIRE = 60.0
# Consecutive photos of a live person always differ a little (grey levels).
MIN_MOTION = 0.5

_ready = None
_decoder_slot = Lock()


class CaptureError(Exception):
    """A rejected capture. ``code`` is safe to show: it never carries a score."""

    def __init__(self, code, reasons=(), **detail):
        super().__init__(code)
        self.code = code
        # Named reasons for the risk record; never shown to the visitor.
        self.reasons: list[str] = list(reasons)
        # Pose progress only (step, percent, count); safe to show and log.
        self.detail = detail


def pose(face):
    """Nose offset from the eye midpoint in a YuNet row, or None if the face is too small."""
    eye1, eye2, nose, mouth1, mouth2 = [face[i : i + 2] for i in (4, 6, 8, 10, 12)]
    eye_mid = (eye1 + eye2) / 2
    mouth_mid = (mouth1 + mouth2) / 2
    width = abs(float(eye2[0] - eye1[0]))
    height = abs(float(mouth_mid[1] - eye_mid[1]))
    if width < 20 or height < 15:
        return None
    return (
        float(nose[0] - eye_mid[0]) / width,
        float(nose[1] - eye_mid[1]) / height,
    )


def _shape(points):
    """``pose`` of a flat ``[x, y] * 5`` landmark list."""
    import numpy as np

    return pose(np.concatenate([np.zeros(4), np.asarray(points, dtype=float)]))


def seen_from(center, points):
    """The pose of ``points`` as viewed with the face plane of ``center``.

    Eyes and mouth corners lie almost in one plane. Mapping the current four onto
    those of the straight-ahead frame removes everything a flat picture can do
    (moving, rolling, tilting, perspective); what is left of the nose movement is
    the depth of a head. None if the four points are degenerate.
    """
    import numpy as np

    now = np.asarray(points, dtype=float).reshape(5, 2)
    base = np.asarray(center, dtype=float).reshape(5, 2)
    corners = [0, 1, 3, 4]
    origin = base[corners].mean(axis=0)
    scale = np.linalg.norm(base[1] - base[0])
    rows, values = [], []
    for (x, y), (u, v) in zip(
        (now[corners] - origin) / scale,
        (base[corners] - origin) / scale,
        strict=True,
    ):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        values += [u, v]
    try:
        h = np.append(np.linalg.solve(rows, values), 1).reshape(3, 3)
    except np.linalg.LinAlgError:
        return None
    nose = h @ np.append((now[2] - origin) / scale, 1)
    if not np.isfinite(nose).all() or abs(nose[2]) < 1e-6:
        return None
    mapped = base.copy()
    mapped[2] = nose[:2] / nose[2] * scale + origin
    return _shape(mapped.ravel().tolist())


def offsets(center, points):
    """How far the head is from ``center`` to each side, in thresholds.

    Sides are the person's OWN. Frames are not mirrored (only the on-screen
    preview is), so turning to one's own left moves the nose towards the right
    edge of the image. None if the landmarks are degenerate.
    """
    head = seen_from(center, points)
    if head is None:
        return None
    start = _shape(center)
    turn = (head[0] - start[0]) / TURN
    return {"left": turn, "right": -turn}


class Track:
    """Follows small head turns through the asked ``directions``, at any speed.

    It is fed the five landmarks of each frame as ``[x, y] * 5``. ``state`` is
    plain data so that live guidance can keep it between requests.
    """

    def __init__(self, directions, state=None, holds=None):
        self.directions = directions
        self.holds = holds
        self.state: dict[str, Any] = state or {
            "center": None,
            "recent": [],
            "step": 0,
            "hold": 0,
            "off": 0,
            "wrong": 0,
            "reached": 0.0,
        }

    @property
    def done(self):
        return self.state["step"] >= len(self.directions)

    @property
    def failed(self):
        return self.state["wrong"] > MAX_WRONG

    def lost(self):
        self.state["hold"] = self.state["off"] = 0
        if self.state["center"] is None:
            self.state["recent"] = []

    def feed(self, points):
        """Take one frame's landmarks; return ``center`` or ``step`` when one is reached."""
        state = self.state
        if self.done or self.failed:
            return None
        if state["center"] is None:
            head = _shape(points)
            if head is None:
                return None
            recent = [*state["recent"], list(points)][-CENTER_SAMPLES:]
            shapes = [_shape(p) for p in recent]
            spread = max(
                max(s[axis] for s in shapes) - min(s[axis] for s in shapes)
                for axis in (0, 1)
            )
            if abs(head[0]) > CENTER_MAX_X:
                recent = []
            elif spread > CENTER_SPREAD:
                recent = recent[-1:]
            state["recent"] = recent
            if len(recent) < CENTER_SAMPLES:
                return None
            state["center"] = [sum(v) / len(v) for v in zip(*recent, strict=True)]
            return "center"
        found = offsets(state["center"], points)
        if found is None:
            return None
        amount = found[self.directions[state["step"]]]
        state["reached"] = max(state["reached"], min(amount, 1.0))
        if amount >= 1:
            state["off"] = 0
            state["hold"] += 1
            needed = self.holds[state["step"]] if self.holds else HOLD_SAMPLES
            if state["hold"] < needed:
                return None
            state.update(step=state["step"] + 1, hold=0, reached=0.0)
            return "step"
        # One noisy frame does not undo a turn that was already seen.
        state["hold"] = max(state["hold"] - 1, 0)
        # The previous turn may still be held, or be on its way back.
        previous = self.directions[state["step"] - 1] if state["step"] else None
        wrong = amount <= -1 and previous is None
        state["off"] = state["off"] + 1 if wrong else 0
        if state["off"] == HOLD_SAMPLES:
            state["wrong"] += 1
        return None

    def report(self):
        """Why the track is not complete: numbers about poses only."""
        state = self.state
        step = 0 if state["center"] is None else state["step"] + 1
        return {
            "step": step,
            "direction": self.directions[step - 1] if step else "center",
            "reached": min(round(state["reached"] * 100), 99),
            "wrong": state["wrong"],
        }


def initialize(cfg):
    global _ready, MIN_LIVE, MIN_LIVE_FRAME, MIN_LIVE_MODEL, MAX_MOIRE
    _ready = None
    MIN_LIVE = getattr(cfg, "face_live_mean", MIN_LIVE)
    MIN_LIVE_FRAME = getattr(cfg, "face_live_frame", MIN_LIVE_FRAME)
    MIN_LIVE_MODEL = getattr(cfg, "face_live_model", MIN_LIVE_MODEL)
    MAX_MOIRE = getattr(cfg, "face_max_moire", MAX_MOIRE)
    if not cfg.face_enabled:
        return
    try:
        import cv2
        from cryptography.fernet import Fernet

        if cfg.face_threshold is None or not 0 < cfg.face_threshold <= 1:
            raise ValueError("Invalid face threshold")
        fernet = Fernet(cfg.face_encryption_key.encode())
        for path, expected in (
            (cfg.face_detector, cfg.face_detector_sha256),
            (cfg.face_recognizer, cfg.face_recognizer_sha256),
            (cfg.face_antispoof, cfg.face_antispoof_sha256),
            (cfg.face_antispoof_wide, cfg.face_antispoof_wide_sha256),
        ):
            with open(path, "rb") as model:
                if hashlib.file_digest(model, "sha256").hexdigest() != expected:
                    raise ValueError("Face model digest mismatch")
        detector = cv2.FaceDetectorYN.create(
            cfg.face_detector, "", (320, 320), DETECTOR_SCORE, 0.3, 5000
        )
        recognizer = cv2.FaceRecognizerSF.create(cfg.face_recognizer, "")
        spoof = [
            cv2.dnn.readNetFromONNX(p)
            for p in (cfg.face_antispoof, cfg.face_antispoof_wide)
        ]
        if detector is None or recognizer is None:
            raise ValueError("Face model could not load")
    except Exception:
        # Configuration/native library failures must not disable other sign-ins.
        logging.getLogger(__name__).warning("Face ID startup readiness failed")
        return
    _ready = (cfg, detector, recognizer, fernet, spoof)


def available(cfg):
    ready = _ready
    return bool(cfg.face_enabled and ready is not None and ready[0] is cfg)


def encrypt(cfg, embedding):
    import json

    return _engine(cfg)[3].encrypt(json.dumps(embedding).encode()).decode()


def decrypt(cfg, value):
    import json

    return json.loads(_engine(cfg)[3].decrypt(value.encode()))


def _engine(cfg):
    ready = _ready
    if not cfg.face_enabled or ready is None or ready[0] is not cfg:
        raise RuntimeError("Face ID is unavailable")
    return ready


def _size_allowed(width, height):
    return (
        math.isfinite(width)
        and math.isfinite(height)
        and 0 < width <= MAX_EDGE
        and 0 < height <= MAX_EDGE
        and width * height <= MAX_PIXELS
    )


def _faces(detector, frame):
    h, w = frame.shape[:2]
    detector.setInputSize((w, h))
    _, faces = detector.detect(frame)
    return [] if faces is None else faces


def _head(faces):
    """``(face, landmarks, problem)`` for the faces of one frame."""
    import numpy as np

    if not len(faces):
        return None, None, "none"
    if len(faces) > 1:
        return None, None, "many"
    face = faces[0]
    if not np.isfinite(face).all():
        return None, None, "none"
    if not pose(face):
        return None, None, "small"
    return face, [float(v) for v in face[4:14]], None


def _model_scores(nets, frame, box):
    """Each model's probability that the face in ``box`` is live, not a print or screen."""
    import cv2
    import numpy as np

    h, w = frame.shape[:2]
    x, y, bw, bh = (float(v) for v in box)
    scores = []
    for net, wanted in zip(nets, SPOOF_SCALES, strict=True):
        scale = min(wanted, (h - 1) / bh, (w - 1) / bw)
        cw, ch = bw * scale, bh * scale
        left = min(max(x + bw / 2 - cw / 2, 0), w - 1 - cw)
        top = min(max(y + bh / 2 - ch / 2, 0), h - 1 - ch)
        crop = frame[int(top) : int(top + ch) + 1, int(left) : int(left + cw) + 1]
        # The models take raw 0-255 BGR values.
        net.setInput(cv2.dnn.blobFromImage(cv2.resize(crop, (80, 80))))
        out = net.forward()[0]
        odds = np.exp(out - out.max())
        scores.append(float(odds[1] / odds.sum()))
    return scores


def _live_score(nets, frame, box):
    scores = _model_scores(nets, frame, box)
    return sum(scores) / len(scores)


def _face_grey(frame, box, size):
    import cv2

    x, y, w, h = (int(v) for v in box)
    crop = frame[max(y, 0) : y + h, max(x, 0) : x + w]
    grey = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    return cv2.resize(grey, (size, size), interpolation=cv2.INTER_AREA)


def _moire(frame, box):
    """Strongest periodic spike in the face spectrum against its surroundings."""
    import numpy as np

    grey = _face_grey(frame, box, 128).astype(np.float32)
    window = np.outer(np.hanning(128), np.hanning(128))
    spectrum = np.abs(np.fft.fftshift(np.fft.fft2((grey - grey.mean()) * window)))
    yy, xx = np.mgrid[-64:64, -64:64]
    radius = np.hypot(xx, yy)
    worst = 0.0
    for low in range(20, 60, 8):
        band = spectrum[(radius >= low) & (radius < low + 8)]
        worst = max(worst, float(band.max() / (np.median(band) + 1e-6)))
    return worst


def _framed(frame, box):
    """Whether a four-cornered outline, like a phone or a print, surrounds the face."""
    import cv2

    x, y, w, h = (float(v) for v in box)
    grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    # The stubs do not allow the default 3x3 kernel that None selects.
    edges = cv2.dilate(cv2.Canny(grey, 50, 150), None)  # ty: ignore[no-matching-overload]
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    largest = min(8 * w * h, 0.92 * grey.size)
    corners = [(x + i * w, y + j * h) for i in (0.15, 0.85) for j in (0.15, 0.85)]
    for contour in contours:
        if not 1.3 * w * h <= cv2.contourArea(contour) <= largest:
            continue
        outline = cv2.approxPolyDP(contour, 0.02 * cv2.arcLength(contour, True), True)
        if (
            len(outline) == 4
            and cv2.isContourConvex(outline)
            and all(cv2.pointPolygonTest(outline, c, False) > 0 for c in corners)
        ):
            return True
    return False


def _moved(crops):
    """The largest change between consecutive face crops."""
    import numpy as np

    return max(
        (float(np.abs(a.astype(np.int16) - b).mean()) for a, b in pairwise(crops)),
        default=0.0,
    )


class _Live(float):
    """The mean of both models, with each one's own score kept beside it."""

    models: tuple[float, ...]

    def __new__(cls, scores):
        self = super().__new__(cls, sum(scores) / len(scores))
        self.models = tuple(scores)
        return self


def _measure(nets, frame, box):
    """What the passive checks see in one frame; ``_judge`` decides over a capture."""
    return (
        _Live(_model_scores(nets, frame, box)),
        _moire(frame, box) > MAX_MOIRE,
        _framed(frame, box),
        _face_grey(frame, box, 64),
    )


def _judge(measures):
    """Raise unless every measured frame of one capture looks like a live person."""
    frames, moire, framed, crops = zip(*measures, strict=True)
    models = [getattr(live, "models", (live, live)) for live in frames]
    reasons = []
    if min(frames) < MIN_LIVE_FRAME or sum(frames) / len(frames) < MIN_LIVE:
        reasons.append("low_liveness")
    if any(sum(one) / len(one) < MIN_LIVE_MODEL for one in zip(*models, strict=True)):
        reasons.append("models_disagree")
    if any(moire):
        reasons.append("screen_pattern")
    if any(framed):
        reasons.append("outline")
    if _moved(crops) < MIN_MOTION:
        reasons.append("no_motion")
    if reasons:
        raise CaptureError("not_live", reasons)


def _continuous(faces):
    """Raise when the head jumps between two consecutive photos, as with spliced ones."""
    for one, two in pairwise(faces):
        a, b = pose(one), pose(two)
        shift = math.hypot(
            float(one[0] + one[2] / 2 - two[0] - two[2] / 2),
            float(one[1] + one[3] / 2 - two[1] - two[3] / 2),
        )
        scale = float(max(one[2], two[2]) / min(one[2], two[2]))
        if (
            abs(a[0] - b[0]) > MAX_POSE_JUMP
            or shift > MAX_BOX_SHIFT * float(one[2])
            or scale > MAX_BOX_SCALE
        ):
            raise CaptureError("not_live", ["jump"])


def _check_live(nets, seen):
    """Passive checks over the ``(frame, face)`` pairs of one capture."""
    _continuous([face for _, face in seen])
    _judge([_measure(nets, frame, face[:4]) for frame, face in seen])


def inspect(cfg, frames, directions, each=None, maximum=MAX_FRAMES, holds=None):
    """Return the face embedding of photos that follow ``directions`` and look live.

    Every photo must show exactly one face, of one person. A list passed as
    ``each`` receives the embedding of every photo.
    """
    import numpy as np

    if not MIN_FRAMES <= len(frames) <= maximum:
        raise CaptureError("capture_invalid")
    images = [_live_frame(raw) for raw in frames]
    _, detector, recognizer, _, spoof = _engine(cfg)
    # Keep the mutable model instances exclusive; a live preview frame holds the
    # slot for milliseconds.
    if not _decoder_slot.acquire(timeout=1):
        raise RuntimeError("Face detector is busy")
    try:
        track = Track(directions, holds=holds)
        seen = []
        features = []
        straight: Any = None
        for image in images:
            face, head, problem = _head(_faces(detector, image))
            if problem:
                raise CaptureError(
                    {
                        "many": "multiple_faces",
                        "small": "face_too_small",
                        "none": "no_face",
                    }[problem]
                )
            seen.append((image, face))
            feature = recognizer.feature(recognizer.alignCrop(image, face)).flatten()
            features.append(feature / (np.linalg.norm(feature) or 1))
            if track.feed(head) == "center":
                straight = np.mean(features[-CENTER_SAMPLES:], axis=0)
        if not track.done or track.failed:
            raise CaptureError("movement_not_matched", **track.report())
        norm = np.linalg.norm(straight)
        if not math.isfinite(norm) or norm <= 0:
            raise CaptureError("not_verified")
        if any(not float(np.dot(straight, f) / norm) >= SAME_PERSON for f in features):
            raise CaptureError("not_verified")
        _check_live(spoof, seen)
    finally:
        _decoder_slot.release()
    if each is not None:
        each.extend(f.tolist() for f in features)
    reference = np.mean(features, axis=0)
    return (reference / np.linalg.norm(reference)).tolist()


def _live_frame(raw):
    """Decode one small JPEG photo, checking its size before decoding."""
    import io

    import numpy as np
    from PIL import Image

    if not raw or len(raw) > MAX_FRAME_BYTES:
        raise CaptureError("capture_invalid")
    try:
        with Image.open(io.BytesIO(raw), formats=("JPEG",)) as image:
            if max(image.size) > MAX_FRAME_EDGE:
                raise CaptureError("capture_invalid")
            return np.asarray(image.convert("RGB"))[:, :, ::-1].copy()
    except OSError:
        raise CaptureError("capture_invalid") from None


def observe(cfg, raw, directions, state, debug=False, holds=None):
    """Live guidance for one photo. The submitted photos are still verified."""
    _, detector, _, _, spoof = _engine(cfg)
    frame = _live_frame(raw)
    track = Track(directions, state, holds)
    face = points = checks = None
    if not _decoder_slot.acquire(blocking=False):
        problem = "busy"
    else:
        try:
            face, points, problem = _head(_faces(detector, frame))
            if debug and not problem:
                checks = {
                    "live": round(_live_score(spoof, frame, face[:4]), 1),
                    "min_live": MIN_LIVE,
                    "moire": round(_moire(frame, face[:4])),
                    "max_moire": MAX_MOIRE,
                    "framed": _framed(frame, face[:4]),
                }
        finally:
            _decoder_slot.release()
        if problem:
            track.lost()
        else:
            track.feed(points)
    center = track.state["center"]
    result = {
        "face": problem or "ok",
        "centered": center is not None,
        "step": track.state["step"],
        "progress": round(track.state["reached"], 2),
        "done": track.done,
        "failed": track.failed,
    }
    if debug:
        # The caller's own photo only: geometry, pose and checks, never features.
        found = offsets(center, points) if center and points else None
        result["debug"] = {
            "size": [frame.shape[1], frame.shape[0]],
            "box": face is not None and [round(float(v)) for v in face[:4]] or None,
            "points": points and [round(v) for v in points],
            "offsets": found and {d: round(v * TURN, 3) for d, v in found.items()},
            "threshold": TURN,
            "checks": checks,
        }
    return track.state, result


def best_match(references, embedding, threshold, margin):
    """The key of the one reference that clearly matches, or None.

    ``references`` is ``(key, embedding)`` pairs. The best must reach ``threshold``
    and lead the second best by ``margin``.
    """
    scored = sorted(
        ((similarity(ref, embedding), key) for key, ref in references),
        key=lambda pair: pair[0],
        reverse=True,
    )
    if not scored or scored[0][0] < threshold:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < margin:
        return None
    return scored[0][1]


def similarity(a, b):
    if len(a) != len(b) or not a:
        return -1.0
    norm = math.hypot(*a) * math.hypot(*b)
    score = sum(x * y for x, y in zip(a, b, strict=True)) / norm if norm else -1.0
    return score if math.isfinite(score) else -1.0


def matches(a, b, threshold):
    return similarity(a, b) >= threshold
