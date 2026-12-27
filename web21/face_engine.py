"""Local, explicitly provisioned OpenCV face recognition.

Head movement is a basic challenge, not certified presentation-attack detection.
"""

import hashlib
import logging
import math
import os
import re
import stat
import tempfile
from threading import Lock

MAX_CAPTURE_BYTES = 12 * 1024 * 1024
MAX_EDGE = 1280
MAX_PIXELS = 1280 * 720
# Door cameras (room_faces) ask for a larger sideways turn.
TURN_X = 0.12
# Capture thresholds: nose movement away from the person's OWN straight-ahead pose,
# as a share of eye distance (sideways) or eye-to-mouth height (vertical).
# Roughly a 13 degree turn and a 9 to 11 degree tilt.
THRESHOLDS = {"left": 0.09, "right": 0.09, "up": 0.03, "down": 0.05}
# Lifting the chin barely moves the detector's nose point (measured on webcam
# frames), but the mouth looks wider against the eyes. That widening is added to
# the nose movement, which must itself be at least UP_MIN_NOSE: a flat picture
# moves the nose by nothing.
UP_MOUTH_WEIGHT = 0.35
UP_MIN_NOSE = 0.008
# A turn must be seen in this many consecutive samples.
HOLD_SAMPLES = 2
# Straight ahead: this many consecutive samples that agree with each other.
CENTER_SAMPLES = 3
CENTER_SPREAD = 0.04
CENTER_MAX_X = 0.2
# A full turn in a direction that was not asked counts as wrong; more than
# MAX_WRONG of them fail the capture, so that waving the head around does not pass.
MAX_WRONG = 2
# The clip is sampled at this interval, for at most this long.
SAMPLE_SECONDS = 0.15
MAX_SECONDS = 30
MIN_SAMPLES = 10
# Far-turned faces score lower against the straight-ahead one, so the turns are
# held to this (still above strangers, who mostly score below it).
TURNED_MATCH = 0.3
MAX_MISSING_SHARE = 0.3
# Live preview frames (guidance only).
MAX_LIVE_BYTES = 96 * 1024
MAX_LIVE_EDGE = 640
# 25 seconds at 60 fps; bounds decoding when timestamps are broken.
MAX_FRAMES = 1800
WEBM_CODECS = frozenset(("VP80", "VP90", "vp08", "vp09"))
MP4_CODECS = frozenset(("avc1", "avc3", "h264", "H264"))

_ready = None
_decoder_slot = Lock()


class CaptureError(Exception):
    """A rejected capture. ``code`` is safe to show: it never carries a score."""

    def __init__(self, code, **detail):
        super().__init__(code)
        self.code = code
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


def _mouth_width(points):
    """Mouth width against eye distance, from a flat ``[x, y] * 5`` list."""
    return math.dist(points[6:8], points[8:10]) / math.dist(points[0:2], points[2:4])


def offsets(center, points):
    """How far the head is from ``center`` per direction, in thresholds.

    Directions are the person's OWN. Frames are not mirrored (only the on-screen
    preview is), so turning to one's own left moves the nose towards the right
    edge of the image. None if the landmarks are degenerate.
    """
    head = seen_from(center, points)
    if head is None:
        return None
    base = _shape(center)
    dx, dy = head[0] - base[0], head[1] - base[1]
    up = -dy
    if up >= UP_MIN_NOSE:
        wider = _mouth_width(points) - _mouth_width(center)
        up += UP_MOUTH_WEIGHT * max(wider, 0)
    return {
        "left": dx / THRESHOLDS["left"],
        "right": -dx / THRESHOLDS["right"],
        "up": up / THRESHOLDS["up"],
        "down": dy / THRESHOLDS["down"],
    }


class Track:
    """Follows head turns through the asked ``directions``, at any speed.

    It is fed the five landmarks of each frame as ``[x, y] * 5``. ``state`` is
    plain data so that live guidance can keep it between requests.
    """

    def __init__(self, directions, state=None):
        self.directions = directions
        self.state = state or {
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
        step = state["step"]
        want = self.directions[step]
        found = offsets(state["center"], points)
        if found is None:
            return None
        amount = found[want]
        horizontal = want in ("left", "right")
        # The asked axis must dominate, so a diagonal wobble does not count.
        other = max(v for d, v in found.items() if (d in ("up", "down")) == horizontal)
        state["reached"] = max(state["reached"], min(amount, 1.0))
        if amount >= 1 and amount >= other:
            state["off"] = 0
            state["hold"] += 1
            if state["hold"] < HOLD_SAMPLES:
                return None
            state.update(step=step + 1, hold=0, reached=0.0)
            return "step"
        # One noisy sample does not undo a turn that was already seen.
        state["hold"] = max(state["hold"] - 1, 0)
        # The previous turn may still be held, or be on its way back.
        previous = self.directions[step - 1] if step else None
        wrong = any(
            value >= 1 and value > amount
            for name, value in found.items()
            if name not in (want, previous)
        )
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


def _capture_dir():
    # Starlette's multipart spool and OpenCV's input must both use a private
    # tmpfs. Require it rather than silently falling back to a disk-backed /tmp.
    path = os.path.realpath(tempfile.gettempdir())
    info = os.stat(path)
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError(
            "Capture temp directory must be owned by the app and mode 0700"
        )
    mount = ""
    filesystem = None
    with open(
        "/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape"
    ) as entries:
        for line in entries:
            fixed, _, extra = line.partition(" - ")
            candidate = re.sub(
                r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fixed.split()[4]
            )
            if (
                path == candidate or path.startswith(candidate.rstrip("/") + "/")
            ) and len(candidate) >= len(mount):
                mount, filesystem = candidate, extra.split()[0]
    if filesystem != "tmpfs":
        raise ValueError("Capture temp directory must be on tmpfs")
    return path


def initialize(cfg):
    global _ready
    _ready = None
    if not cfg.face_enabled:
        return
    try:
        import cv2
        from cryptography.fernet import Fernet

        if cfg.face_threshold is None or not 0 < cfg.face_threshold <= 1:
            raise ValueError("Invalid face threshold")
        directory = _capture_dir()
        with tempfile.TemporaryFile(dir=directory) as file:
            # Require writable storage and a path the local decoder can reopen.
            with open(f"/proc/self/fd/{file.fileno()}", "rb"):
                pass
        fernet = Fernet(cfg.face_encryption_key.encode())
        for path, expected in (
            (cfg.face_detector, cfg.face_detector_sha256),
            (cfg.face_recognizer, cfg.face_recognizer_sha256),
        ):
            with open(path, "rb") as model:
                if hashlib.file_digest(model, "sha256").hexdigest() != expected:
                    raise ValueError("Face model digest mismatch")
        if not cv2.videoio_registry.hasBackend(cv2.CAP_FFMPEG):
            raise ValueError("OpenCV FFmpeg video backend unavailable")
        detector = cv2.FaceDetectorYN.create(
            cfg.face_detector, "", (320, 320), 0.85, 0.3, 5000
        )
        recognizer = cv2.FaceRecognizerSF.create(cfg.face_recognizer, "")
        if detector is None or recognizer is None:
            raise ValueError("Face model could not load")
    except Exception:
        # Configuration/native library failures must not disable other sign-ins.
        logging.getLogger(__name__).warning("Face ID startup readiness failed")
        return
    _ready = (cfg, directory, detector, recognizer, fernet)


def available(cfg):
    ready = _ready
    return bool(cfg.face_enabled and ready is not None and ready[0] is cfg)


def encrypt(cfg, embedding):
    import json

    return _engine(cfg)[4].encrypt(json.dumps(embedding).encode()).decode()


def decrypt(cfg, value):
    import json

    return json.loads(_engine(cfg)[4].decrypt(value.encode()))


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


def inspect(cfg, raw, directions):
    """Return the face embedding of a clip that follows ``directions``."""
    import cv2

    if not raw or len(raw) > MAX_CAPTURE_BYTES:
        raise CaptureError("video_invalid")
    if raw.startswith(b"\x1a\x45\xdf\xa3"):
        codecs = WEBM_CODECS
    elif raw[4:8] == b"ftyp":
        codecs = MP4_CODECS
    else:
        raise CaptureError("video_invalid")

    _, directory, detector, recognizer, _ = _engine(cfg)
    # Keep the mutable model instances exclusive even if the request is cancelled
    # while the synchronous worker is still in native code.
    # A live preview frame holds the slot for milliseconds.
    if not _decoder_slot.acquire(timeout=1):
        raise RuntimeError("Face decoder is busy")
    try:
        # The anonymous file is reclaimed even on worker death; FFmpeg still
        # needs a seekable pathname, so reopen the descriptor through procfs.
        with tempfile.TemporaryFile(dir=directory) as file:
            file.write(raw)
            file.flush()
            cap = cv2.VideoCapture()
            try:
                if not cap.open(
                    f"/proc/self/fd/{file.fileno()}",
                    cv2.CAP_FFMPEG,
                    [cv2.CAP_PROP_N_THREADS, 1],
                ):
                    raise CaptureError("video_unreadable")
                # Container metadata is an early filter, not a native decoder sandbox:
                # probing can allocate, and the bitstream may change resolution.
                return _inspect_frames(
                    cfg, cap, detector, recognizer, codecs, directions
                )
            finally:
                cap.release()
    finally:
        _decoder_slot.release()


def _sampled_frames(cap):
    """Decode in order and yield one frame per sampling interval.

    Browser WebM/MP4 recordings often carry no duration, frame count or seek
    index, so only per-frame timestamps are used.
    """
    import cv2

    origin = None
    due = 0.0
    for _ in range(MAX_FRAMES):
        if not cap.grab():
            return
        stamp = cap.get(cv2.CAP_PROP_POS_MSEC)
        if not math.isfinite(stamp):
            raise CaptureError("video_unreadable")
        if origin is None:
            origin = stamp
        elapsed = (stamp - origin) / 1000
        if elapsed > MAX_SECONDS:
            return
        if elapsed < due:
            continue
        due = max(due + SAMPLE_SECONDS, elapsed)
        ok, frame = cap.retrieve()
        if not ok:
            raise CaptureError("video_unreadable")
        yield frame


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


def _inspect_frames(cfg, cap, detector, recognizer, codecs, directions):
    import cv2
    import numpy as np

    codec = cap.get(cv2.CAP_PROP_FOURCC)
    if (
        not math.isfinite(codec)
        or not 0 <= codec <= 0xFFFFFFFF
        or int(codec).to_bytes(4, "little").decode("latin-1") not in codecs
        or not _size_allowed(
            cap.get(cv2.CAP_PROP_FRAME_WIDTH), cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
        )
    ):
        raise CaptureError("video_unreadable")

    track = Track(directions)
    recent = []
    groups = []
    samples = 0
    missing = {"none": 0, "small": 0}
    for frame in _sampled_frames(cap):
        if frame.ndim != 3 or frame.shape[2] != 3:
            raise CaptureError("video_unreadable")
        h, w = frame.shape[:2]
        if not _size_allowed(w, h):
            raise CaptureError("video_unreadable")
        samples += 1
        face, head, problem = _head(_faces(detector, frame))
        if problem == "many":
            raise CaptureError("multiple_faces")
        if problem:
            missing[problem] += 1
            recent = []
            track.lost()
            continue
        recent = [*recent, (frame, face)][-CENTER_SAMPLES:]
        event = track.feed(head)
        if event:
            count = CENTER_SAMPLES if event == "center" else HOLD_SAMPLES
            # The same person must be seen looking straight and at every turn.
            groups.append(
                np.mean(
                    [
                        recognizer.feature(recognizer.alignCrop(f, found)).flatten()
                        for f, found in recent[-count:]
                    ],
                    axis=0,
                )
            )
        if track.done or track.failed:
            break
    lost = sum(missing.values())
    if lost and (lost == samples or lost > samples * MAX_MISSING_SHARE):
        raise CaptureError(
            "face_too_small" if missing["small"] > missing["none"] else "no_face"
        )
    if not track.done:
        if samples < MIN_SAMPLES:
            raise CaptureError("video_too_short")
        raise CaptureError("movement_not_matched", **track.report())
    reference = groups[0]
    norm = np.linalg.norm(reference)
    if not math.isfinite(norm) or norm <= 0:
        raise CaptureError("not_verified")
    for embedding in groups[1:]:
        denominator = norm * np.linalg.norm(embedding)
        if not math.isfinite(denominator) or denominator <= 0:
            raise CaptureError("not_verified")
        score = float(np.dot(reference, embedding) / denominator)
        if not math.isfinite(score) or score < min(cfg.face_threshold, TURNED_MATCH):
            raise CaptureError("not_verified")
    return reference.tolist()


def _live_frame(raw):
    """Decode one small JPEG preview frame, checking its size before decoding."""
    import io

    import numpy as np
    from PIL import Image

    if not raw or len(raw) > MAX_LIVE_BYTES:
        raise CaptureError("video_invalid")
    try:
        with Image.open(io.BytesIO(raw), formats=("JPEG",)) as image:
            if max(image.size) > MAX_LIVE_EDGE:
                raise CaptureError("video_invalid")
            return np.asarray(image.convert("RGB"))[:, :, ::-1].copy()
    except OSError:
        raise CaptureError("video_invalid") from None


def observe(cfg, raw, directions, state, debug=False):
    """Live guidance for one preview frame. The recorded clip is still verified."""
    detector = _engine(cfg)[2]
    frame = _live_frame(raw)
    track = Track(directions, state)
    face = points = None
    if not _decoder_slot.acquire(blocking=False):
        problem = "busy"
    else:
        try:
            face, points, problem = _head(_faces(detector, frame))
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
        # The caller's own frame only: geometry and pose, never face features.
        found = offsets(center, points) if center and points else None
        result["debug"] = {
            "size": [frame.shape[1], frame.shape[0]],
            "box": face is not None and [round(float(v)) for v in face[:4]] or None,
            "points": points and [round(v) for v in points],
            "offsets": found
            and {d: round(v * THRESHOLDS[d], 3) for d, v in found.items()},
            "thresholds": THRESHOLDS,
        }
    return track.state, result


def matches(a, b, threshold):
    if len(a) != len(b) or not a:
        return False
    norm = math.hypot(*a) * math.hypot(*b)
    score = sum(x * y for x, y in zip(a, b, strict=True)) / norm if norm else 0
    return math.isfinite(score) and score >= threshold
