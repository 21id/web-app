"""Local, explicitly provisioned OpenCV face recognition.

Head movement is a basic challenge, not certified presentation-attack detection.
"""

import hashlib
import math
import os
import tempfile


def available(cfg):
    try:
        import cv2
        from cryptography.fernet import Fernet

        Fernet(cfg.face_encryption_key.encode())
        for path, expected in (
            (cfg.face_detector, cfg.face_detector_sha256),
            (cfg.face_recognizer, cfg.face_recognizer_sha256),
        ):
            if (
                len(expected) != 64
                or hashlib.sha256(open(path, "rb").read()).hexdigest() != expected
            ):
                return False
        return bool(
            cfg.face_enabled
            and cfg.face_threshold
            and cv2.FaceDetectorYN
            and cv2.FaceRecognizerSF
        )
    except ImportError, OSError, ValueError, AttributeError:
        return False


def encrypt(cfg, embedding):
    import json

    from cryptography.fernet import Fernet

    return (
        Fernet(cfg.face_encryption_key.encode())
        .encrypt(json.dumps(embedding).encode())
        .decode()
    )


def decrypt(cfg, value):
    import json

    from cryptography.fernet import Fernet

    return json.loads(Fernet(cfg.face_encryption_key.encode()).decrypt(value.encode()))


def inspect(cfg, raw, directions):
    import cv2
    import numpy as np

    detector = cv2.FaceDetectorYN.create(
        cfg.face_detector, "", (320, 320), 0.85, 0.3, 5000
    )
    recognizer = cv2.FaceRecognizerSF.create(cfg.face_recognizer, "")
    path = None
    cap = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as file:
            path = file.name
            file.write(raw)
        cap = cv2.VideoCapture(path)
        fps = cap.get(cv2.CAP_PROP_FPS)
        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if (
            not math.isfinite(fps)
            or fps < 5
            or fps > 60
            or count < fps * 8
            or count > fps * 20
        ):
            return None
        samples = []
        for index in range(5):
            poses = []
            features = []
            for offset in (0.9, 1.3, 1.7, 2.0):
                cap.set(cv2.CAP_PROP_POS_MSEC, (index * 2.4 + offset) * 1000)
                ok, frame = cap.read()
                if not ok:
                    continue
                h, w = frame.shape[:2]
                detector.setInputSize((w, h))
                _, faces = detector.detect(frame)
                if faces is None or len(faces) != 1:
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
        for _, embedding in samples[1:]:
            score = float(
                np.dot(reference, embedding)
                / (np.linalg.norm(reference) * np.linalg.norm(embedding))
            )
            if not math.isfinite(score) or score < cfg.face_threshold:
                return None
        return reference.tolist()
    finally:
        if cap is not None:
            cap.release()
        if path:
            os.unlink(path)


def matches(a, b, threshold):
    if len(a) != len(b) or not a:
        return False
    norm = math.hypot(*a) * math.hypot(*b)
    score = sum(x * y for x, y in zip(a, b, strict=True)) / norm if norm else 0
    return math.isfinite(score) and score >= threshold
