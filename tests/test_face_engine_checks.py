"""Startup readiness, passive liveness checks and matching.

Synthetic pictures and stand-in models only: no model files or faces.
"""

import hashlib
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from cryptography.fernet import Fernet

from web21 import face_engine

from .test_face_capture import Detector, Recognizer, landmarks

MODELS = ("face_detector", "face_recognizer", "face_antispoof", "face_antispoof_wide")


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setattr(face_engine, "_ready", None)
    values = {
        "face_enabled": True,
        "face_threshold": 0.5,
        "face_encryption_key": Fernet.generate_key().decode(),
    }
    for name in MODELS:
        path = tmp_path / name
        path.write_bytes(name.encode())
        values[name] = str(path)
        values[name + "_sha256"] = hashlib.sha256(name.encode()).hexdigest()
    monkeypatch.setattr(cv2.FaceDetectorYN, "create", lambda *a: "detector")
    monkeypatch.setattr(cv2.FaceRecognizerSF, "create", lambda *a: "recognizer")
    monkeypatch.setattr(cv2.dnn, "readNetFromONNX", lambda path: path)
    return SimpleNamespace(**values)


def test_engine_starts_with_matching_models_and_encrypts(config):
    face_engine.initialize(config)

    assert face_engine.available(config)
    sealed = face_engine.encrypt(config, [0.25, -1.0])
    assert "0.25" not in sealed
    assert face_engine.decrypt(config, sealed) == [0.25, -1.0]


@pytest.mark.parametrize(
    "broken",
    [
        {"face_threshold": None},
        {"face_threshold": 1.5},
        {"face_encryption_key": "short"},
        {"face_antispoof_wide_sha256": "0" * 64},
        {"face_detector": "/nonexistent/model"},
    ],
)
def test_engine_stays_off_on_any_bad_setting(config, broken, caplog):
    face_engine.initialize(config)
    for name, value in broken.items():
        setattr(config, name, value)

    face_engine.initialize(config)

    assert not face_engine.available(config)
    assert "readiness failed" in caplog.text
    with pytest.raises(RuntimeError, match="unavailable"):
        face_engine.encrypt(config, [1.0])


def test_engine_stays_off_when_a_model_does_not_load(config, monkeypatch):
    monkeypatch.setattr(cv2.FaceRecognizerSF, "create", lambda *a: None)

    face_engine.initialize(config)

    assert not face_engine.available(config)


class Net:
    """Answers with fixed logits; class 1 means live."""

    def __init__(self, logits):
        self.logits = logits
        self.shapes = []

    def setInput(self, blob):
        self.shapes.append(blob.shape)

    def forward(self):
        return np.array([self.logits], dtype=np.float32)


BOX = (260.0, 160.0, 120.0, 160.0)


def noise(seed):
    return np.random.default_rng(seed).integers(0, 256, (480, 640, 3), dtype=np.uint8)


def smooth(seed):
    """Soft texture: no periodic spikes, and it differs between photos."""
    return cv2.GaussianBlur(noise(seed), (0, 0), 3)


def screen():
    """A fine regular grid, like a photographed display."""
    x = np.arange(640)
    stripes = (127 + 127 * np.sin(2 * np.pi * x / 3.5)).astype(np.uint8)
    return np.dstack([np.tile(stripes, (480, 1))] * 3)


def held_print():
    """A light rectangle around the face, like a phone held up to the camera."""
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    cv2.rectangle(frame, (200, 100), (440, 380), (255, 255, 255), -1)
    return frame


def live_nets():
    return [Net([0.0, 4.0, 0.0]), Net([0.0, 4.0, 0.0])]


def face_row():
    # A box, five landmarks inside it and a score, as the detector gives them.
    x, y, w, h = BOX
    marks = ((0.3, 0.4), (0.7, 0.4), (0.5, 0.6), (0.35, 0.8), (0.65, 0.8))
    points = [v for fx, fy in marks for v in (x + fx * w, y + fy * h)]
    return np.array([*BOX, *points, 0.9])


def check(frames, nets=None):
    face_engine._check_live(nets or live_nets(), [(f, face_row()) for f in frames])


def test_live_score_is_the_mean_probability_of_the_live_class():
    nets = [Net([0.0, 0.0, 0.0]), Net([-50.0, 50.0, -50.0])]

    score = face_engine._live_score(nets, smooth(1), BOX)

    assert score == pytest.approx((1 / 3 + 1) / 2)
    assert nets[0].shapes == [(1, 3, 80, 80)]


def test_a_moving_face_without_artifacts_passes():
    check([smooth(seed) for seed in range(5)])


@pytest.mark.parametrize(
    "frames, nets",
    [
        ([smooth(s) for s in range(5)], [Net([4.0, 0.0, 0.0])] * 2),
        ([screen() + np.uint8(s) for s in range(5)], None),
        ([held_print()] * 5, None),
        ([smooth(1)] * 5, None),
    ],
    ids=["model_says_spoof", "screen_grid", "framed_print", "still_picture"],
)
def test_spoofs_are_not_live(frames, nets):
    with pytest.raises(face_engine.CaptureError) as error:
        check(frames, nets)

    assert error.value.code == "not_live"


def test_each_detector_of_pictures_sees_what_it_is_for():
    assert face_engine._moire(screen(), BOX) > face_engine.MAX_MOIRE
    assert face_engine._moire(smooth(1), BOX) < face_engine.MAX_MOIRE
    assert face_engine._framed(held_print(), BOX)
    assert not face_engine._framed(np.zeros((480, 640, 3), np.uint8), BOX)
    assert face_engine._moved([]) == 0.0


class Staged(Detector):
    """Answers each frame with the next prepared list of faces."""

    def __init__(self, *answers):
        super().__init__()
        self.answers = list(answers)

    def detect(self, frame):
        faces = self.answers.pop(0)
        return 1, np.array(faces) if faces else None


def jpeg(width=640, height=480):
    return cv2.imencode(".jpg", smooth(3)[:height, :width])[1].tobytes()


@pytest.fixture
def ready(monkeypatch):
    cfg = SimpleNamespace(face_enabled=True)

    def start(detector):
        monkeypatch.setattr(
            face_engine,
            "_ready",
            (cfg, detector, Recognizer(), None, live_nets()),
        )
        return cfg

    return start


@pytest.mark.parametrize(
    "faces, problem",
    [
        ([], "none"),
        ([landmarks(), landmarks()], "many"),
        ([np.full(15, np.nan, dtype=np.float32)], "none"),
        ([np.zeros(15, dtype=np.float32)], "small"),
    ],
)
def test_guidance_names_the_problem_and_restarts_centering(ready, faces, problem):
    cfg = ready(Staged([landmarks()], faces))
    state, result = face_engine.observe(cfg, jpeg(), ["left"], None)
    assert result["face"] == "ok" and len(state["recent"]) == 1

    state, result = face_engine.observe(cfg, jpeg(), ["left"], state)

    assert result["face"] == problem and not result["centered"]
    assert state["recent"] == [] and "debug" not in result


def test_guidance_follows_a_turn_and_explains_it_when_asked(ready):
    straight, turned = [landmarks()], [landmarks(8)]
    cfg = ready(Staged(*[straight] * 3, *[turned] * 2))
    state = None
    for _ in range(3):
        state, result = face_engine.observe(cfg, jpeg(), ["left"], state)
    assert result["centered"] and not result["done"]
    for _ in range(2):
        state, result = face_engine.observe(cfg, jpeg(), ["left"], state, debug=True)

    assert result["done"] and not result["failed"] and result["step"] == 1
    debug = result["debug"]
    assert debug["size"] == [640, 480]
    assert debug["box"] == [220, 140, 200, 200]
    assert debug["offsets"]["left"] == pytest.approx(0.1, abs=0.005)
    assert set(debug["checks"]) == {
        "live",
        "min_live",
        "moire",
        "max_moire",
        "framed",
    }


def test_guidance_reports_busy_without_waiting(ready):
    cfg = ready(Staged())
    assert face_engine._decoder_slot.acquire(blocking=False)
    try:
        _, result = face_engine.observe(cfg, jpeg(), ["left"], None, debug=True)
        assert face_engine._decoder_slot.locked()
    finally:
        face_engine._decoder_slot.release()

    assert result["face"] == "busy"
    assert result["debug"]["box"] in (False, None)
    assert result["debug"]["checks"] is None


@pytest.mark.parametrize(
    "references, expected",
    [
        ([], None),
        ([("ann", [1.0, 0.0])], "ann"),
        ([("ann", [0.0, 1.0])], None),
        # Two look alike: refuse rather than guess.
        ([("ann", [1.0, 0.0]), ("bob", [1.0, 0.01])], None),
        ([("ann", [1.0, 0.0]), ("bob", [0.0, 1.0])], "ann"),
    ],
)
def test_only_a_clear_best_match_counts(references, expected):
    assert face_engine.best_match(references, [1.0, 0.0], 0.9, 0.05) == expected


@pytest.mark.parametrize(
    "a, b",
    [([1.0], [1.0, 0.0]), ([], []), ([0.0], [1.0]), ([float("inf")], [1.0])],
)
def test_malformed_embeddings_never_match(a, b):
    assert face_engine.similarity(a, b) == -1.0
    assert not face_engine.matches(a, b, 0.0)
