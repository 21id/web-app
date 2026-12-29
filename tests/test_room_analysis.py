"""The door camera's look at one frame. Synthetic frames and stand-in models only."""

from types import SimpleNamespace

import numpy as np
import pytest

from web21 import face_engine, room_faces

from .test_face_capture import Recognizer, landmarks
from .test_face_engine_checks import live_nets

FRAME = np.zeros((480, 640, 3), dtype=np.uint8)


class Detector:
    def __init__(self, faces):
        self.faces = faces

    def setInputSize(self, size):
        pass

    def detect(self, frame):
        return 1, None if self.faces is None else np.array(self.faces)


@pytest.fixture
def analyze(monkeypatch):
    cfg = SimpleNamespace(face_enabled=True)

    def run(faces, frame=FRAME, horizontal=60, vertical=60, nets=None):
        monkeypatch.setattr(
            face_engine,
            "_ready",
            (
                cfg,
                Detector(faces),
                Recognizer(),
                None,
                live_nets() if nets is None else nets,
            ),
        )
        return room_faces._analyze(cfg, frame, horizontal, vertical)

    return run


def test_one_centered_face_gives_landmarks_and_feature(analyze):
    points, feature, (live, moire, framed, crop), digest = analyze([landmarks()])

    assert points == landmarks()[4:14].tolist()
    assert feature == [1.0, 0.0]
    assert live > face_engine.MIN_LIVE and not moire and not framed
    assert crop.shape == (64, 64) and len(digest) == 32
    assert not face_engine._decoder_slot.locked()


def small():
    face = landmarks()
    face[2] = 20
    return face


@pytest.mark.parametrize(
    "faces",
    [
        None,
        [landmarks(), landmarks()],
        [np.full(15, np.nan, dtype=np.float32)],
        [small()],
        [np.array([*landmarks()[:4], *[0] * 11], dtype=np.float32)],
    ],
    ids=["nobody", "two", "broken", "far", "no_pose"],
)
def test_anything_but_one_usable_face_is_ignored(analyze, faces):
    assert analyze(faces) is None
    assert not face_engine._decoder_slot.locked()


@pytest.mark.parametrize(
    "frame",
    [
        np.zeros((480, 640), dtype=np.uint8),
        np.zeros((2000, 2000, 3), dtype=np.uint8),
    ],
    ids=["grey", "oversized"],
)
def test_unexpected_frames_never_reach_the_detector(analyze, frame):
    assert analyze([landmarks()], frame) is None


def test_off_center_faces_wait(analyze):
    moved = landmarks()
    moved[0] += 200

    assert analyze([moved], horizontal=20) is None


def test_busy_detector_is_reported(analyze):
    assert face_engine._decoder_slot.acquire(blocking=False)
    try:
        with pytest.raises(RuntimeError, match="busy"):
            analyze([landmarks()])
    finally:
        face_engine._decoder_slot.release()


def test_without_the_anti_spoof_models_nothing_is_analyzed(analyze):
    with pytest.raises(ValueError):
        analyze([landmarks()], nets=[])
    assert not face_engine._decoder_slot.locked()


def test_without_a_ready_engine_the_door_denies(monkeypatch):
    cfg = SimpleNamespace(
        face_enabled=True, face_threshold=0.5, face_room_standalone=True
    )
    monkeypatch.setattr(face_engine, "_ready", None)
    monkeypatch.setattr(room_faces, "_roster", lambda *a: {"ann": ("1", [1.0, 0.0])})
    room_faces.reset()

    answer = room_faces.identify(cfg, None, "cam", FRAME, ["ann"], 60, 60, "auto")

    assert answer == {"status": "denied"}


def test_unreadable_references_are_left_out(monkeypatch):
    db = SimpleNamespace(
        user=SimpleNamespace(find=lambda q: [{"_id": 1, "nickname": "ann"}]),
        web_profiles=SimpleNamespace(
            find=lambda q: [{"_id": 1, "face_reference": "garbage"}]
        ),
    )

    def broken(settings, value):
        raise ValueError("bad token")

    monkeypatch.setattr(face_engine, "decrypt", broken)

    assert room_faces._roster(None, db, ["ann"]) == {}


@pytest.mark.parametrize("a, b", [([1.0], [1.0, 0.0]), ([0.0], [1.0])])
def test_malformed_references_never_match(a, b):
    assert room_faces._cosine(a, b) == -1.0
