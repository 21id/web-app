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
# Turn thresholds, as nose offset relative to eye distance / eye-to-mouth height.
TURN_X = 0.12
TURN_Y = 0.09
# The browser records one "look straight" segment and then one per direction.
SEGMENT_SECONDS = 2.4
SAMPLE_OFFSETS = (0.9, 1.3, 1.7, 2.0)
# 20 seconds at 60 fps with headroom; bounds decoding when timestamps are broken.
MAX_FRAMES = 1500
WEBM_CODECS = frozenset(("VP80", "VP90", "vp08", "vp09"))
MP4_CODECS = frozenset(("avc1", "avc3", "h264", "H264"))

_ready = None
_decoder_slot = Lock()


class CaptureError(Exception):
    """A rejected capture. ``code`` is safe to show: it never carries a score."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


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


def turned(direction, center, current):
    """Whether the head moved in ``direction``, meaning the person's OWN left/right.

    The recording is not mirrored (only the on-screen preview is), so turning to
    one's own left moves the nose towards the right edge of the image.
    """
    dx, dy = current[0] - center[0], current[1] - center[1]
    return bool(
        {
            "left": dx > TURN_X,
            "right": dx < -TURN_X,
            "up": dy < -TURN_Y,
            "down": dy > TURN_Y,
        }[direction]
    )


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
    if not _decoder_slot.acquire(blocking=False):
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


def _frames_at(cap, targets):
    """Decode in order and yield ``(segment, frame)`` at each target time.

    Browser WebM/MP4 recordings often carry no duration, frame count or seek
    index, so only per-frame timestamps are used. Each frame serves one target.
    """
    import cv2

    origin = None
    pending = 0
    for _ in range(MAX_FRAMES):
        if not cap.grab():
            return
        stamp = cap.get(cv2.CAP_PROP_POS_MSEC)
        if not math.isfinite(stamp):
            raise CaptureError("video_unreadable")
        if origin is None:
            origin = stamp
        elapsed = (stamp - origin) / 1000
        if elapsed < targets[pending][1]:
            continue
        segment = targets[pending][0]
        ok, frame = cap.retrieve()
        if not ok:
            raise CaptureError("video_unreadable")
        yield segment, frame
        while pending < len(targets) and targets[pending][1] <= elapsed:
            pending += 1
        if pending == len(targets):
            return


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
    segments = len(directions) + 1
    targets = [
        (index, index * SEGMENT_SECONDS + offset)
        for index in range(segments)
        for offset in SAMPLE_OFFSETS
    ]
    poses = [[] for _ in range(segments)]
    features = [[] for _ in range(segments)]
    for index, frame in _frames_at(cap, targets):
        if frame.ndim != 3 or frame.shape[2] != 3:
            raise CaptureError("video_unreadable")
        h, w = frame.shape[:2]
        if not _size_allowed(w, h):
            raise CaptureError("video_unreadable")
        detector.setInputSize((w, h))
        _, faces = detector.detect(frame)
        if faces is None or not len(faces):
            raise CaptureError("no_face")
        if len(faces) > 1:
            raise CaptureError("multiple_faces")
        face = faces[0]
        if not np.isfinite(face).all():
            raise CaptureError("no_face")
        head = pose(face)
        if head is None:
            raise CaptureError("face_too_small")
        poses[index].append(head)
        features[index].append(
            recognizer.feature(recognizer.alignCrop(frame, face)).flatten()
        )
    if any(len(samples) < 3 for samples in poses):
        raise CaptureError("video_too_short")
    medians = [np.median(samples, axis=0) for samples in poses]
    for direction, current in zip(directions, medians[1:], strict=True):
        if not turned(direction, medians[0], current):
            raise CaptureError("movement_not_matched")
    embeddings = [np.mean(samples, axis=0) for samples in features]
    reference = embeddings[0]
    norm = np.linalg.norm(reference)
    if not math.isfinite(norm) or norm <= 0:
        raise CaptureError("not_verified")
    for embedding in embeddings[1:]:
        denominator = norm * np.linalg.norm(embedding)
        if not math.isfinite(denominator) or denominator <= 0:
            raise CaptureError("not_verified")
        score = float(np.dot(reference, embedding) / denominator)
        if not math.isfinite(score) or score < cfg.face_threshold:
            raise CaptureError("not_verified")
    return reference.tolist()


def matches(a, b, threshold):
    if len(a) != len(b) or not a:
        return False
    norm = math.hypot(*a) * math.hypot(*b)
    score = sum(x * y for x, y in zip(a, b, strict=True)) / norm if norm else 0
    return math.isfinite(score) and score >= threshold
