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
WEBM_CODECS = frozenset(("VP80", "VP90", "vp08", "vp09"))
MP4_CODECS = frozenset(("avc1", "avc3", "h264", "H264"))

_ready = None
_decoder_slot = Lock()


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
    import cv2

    if not raw or len(raw) > MAX_CAPTURE_BYTES:
        return None
    if raw.startswith(b"\x1a\x45\xdf\xa3"):
        codecs = WEBM_CODECS
    elif raw[4:8] == b"ftyp":
        codecs = MP4_CODECS
    else:
        return None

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
                    return None
                # Container metadata is an early filter, not a native decoder sandbox:
                # probing can allocate, and the bitstream may change resolution.
                return _inspect_frames(
                    cfg, cap, detector, recognizer, codecs, directions
                )
            finally:
                cap.release()
    finally:
        _decoder_slot.release()


def _inspect_frames(cfg, cap, detector, recognizer, codecs, directions):
    import cv2
    import numpy as np

    fps = cap.get(cv2.CAP_PROP_FPS)
    count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
    codec = cap.get(cv2.CAP_PROP_FOURCC)
    if (
        not math.isfinite(fps)
        or not 5 <= fps <= 60
        or not math.isfinite(count)
        or not fps * 8 <= count <= fps * 20
        or not math.isfinite(codec)
        or not 0 <= codec <= 0xFFFFFFFF
        or int(codec).to_bytes(4, "little").decode("latin-1") not in codecs
        or not _size_allowed(
            cap.get(cv2.CAP_PROP_FRAME_WIDTH), cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
        )
    ):
        return None
    samples = []
    for index in range(5):
        poses = []
        features = []
        for offset in (0.9, 1.3, 1.7, 2.0):
            if not cap.set(cv2.CAP_PROP_POS_MSEC, (index * 2.4 + offset) * 1000):
                return None
            ok, frame = cap.read()
            if not ok:
                continue
            if frame.ndim != 3 or frame.shape[2] != 3:
                return None
            h, w = frame.shape[:2]
            if not _size_allowed(w, h):
                return None
            detector.setInputSize((w, h))
            _, faces = detector.detect(frame)
            if faces is None or len(faces) != 1 or not np.isfinite(faces[0]).all():
                return None
            face = faces[0]
            eye1, eye2, nose, mouth1, mouth2 = [
                face[i : i + 2] for i in (4, 6, 8, 10, 12)
            ]
            eye_mid = (eye1 + eye2) / 2
            mouth_mid = (mouth1 + mouth2) / 2
            width = abs(float(eye2[0] - eye1[0]))
            height = abs(float(mouth_mid[1] - eye_mid[1]))
            if width < 20 or height < 15:
                return None
            poses.append(
                (
                    (float(nose[0] - eye_mid[0])) / width,
                    (float(nose[1] - eye_mid[1])) / height,
                )
            )
            features.append(
                recognizer.feature(recognizer.alignCrop(frame, face)).flatten()
            )
        if len(poses) < 3:
            return None
        samples.append((np.median(poses, axis=0), np.mean(features, axis=0)))
    center = samples[0][0]
    for direction, (pose, _) in zip(directions, samples[1:], strict=True):
        dx, dy = pose - center
        if not {
            "left": dx < -0.12,
            "right": dx > 0.12,
            "up": dy < -0.09,
            "down": dy > 0.09,
        }[direction]:
            return None
    reference = samples[0][1]
    norm = np.linalg.norm(reference)
    if not math.isfinite(norm) or norm <= 0:
        return None
    for _, embedding in samples[1:]:
        denominator = norm * np.linalg.norm(embedding)
        if not math.isfinite(denominator) or denominator <= 0:
            return None
        score = float(np.dot(reference, embedding) / denominator)
        if not math.isfinite(score) or score < cfg.face_threshold:
            return None
    return reference.tolist()


def matches(a, b, threshold):
    if len(a) != len(b) or not a:
        return False
    norm = math.hypot(*a) * math.hypot(*b)
    score = sum(x * y for x, y in zip(a, b, strict=True)) / norm if norm else 0
    return math.isfinite(score) and score >= threshold
