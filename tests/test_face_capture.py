"""The small-turn check over a burst of photos.

Synthetic landmarks and stand-in models only: no model files or faces.
"""

from types import SimpleNamespace

import numpy as np
import pytest

from web21 import face_engine

DIRECTIONS = ["left", "right"]
CENTER = (320.0, 240.0)


def landmarks(nose_dx=0.0, nose_dy=0.0, height=200.0):
    """A YuNet row for an unmirrored frame; the nose is offset in pixels.

    The person's right eye is on the left of the image. Eyes are 80 px apart and
    70 px above the mouth.
    """
    cx, cy = CENTER
    return np.array(
        [
            *(cx - 100, cy - 100, 200, height),
            *(cx - 40, cy - 30),
            *(cx + 40, cy - 30),
            *(cx + nose_dx, cy + nose_dy),
            *(cx - 25, cy + 40),
            *(cx + 25, cy + 40),
            0.99,
        ],
        dtype=np.float32,
    )


# Turning to one's OWN left moves the nose to the right of an unmirrored image.
# Small turns: 0.08 of the eye distance.
TURNS = {
    "center": (0, 0),
    "left": (6.4, 0),
    "right": (-6.4, 0),
    "nod": (0, 6),
    # Too small to count.
    "slight_left": (3.2, 0),
}


def script(*turns):
    """Four photos straight ahead, then three of each turn."""
    return ["center"] * 4 + [name for turn in turns for name in [turn] * 3]


class Detector:
    def __init__(self, extra=None):
        self.extra = extra or []

    def setInputSize(self, size):
        pass

    def detect(self, frame):
        name = list(TURNS)[int(frame[0, 0, 0])]
        return 1, np.array([landmarks(*TURNS[name]), *self.extra])


class Recognizer:
    def __init__(self, other_person_at=None):
        self.other = other_person_at

    def alignCrop(self, frame, face):
        return frame

    def feature(self, crop):
        stranger = self.other and int(crop[0, 0, 0]) == list(TURNS).index(self.other)
        return np.array([[0.0, 1.0] if stranger else [1.0, 0.0]], dtype=np.float32)


def frames(names):
    """``inspect`` input: each "photo" carries the name of its pose."""
    return [name.encode() for name in names]


@pytest.fixture
def engine(monkeypatch):
    """Ready engine with stand-in models; the passive checks are tested apart."""
    cfg = SimpleNamespace(face_enabled=True)

    def ready(recognizer=None, detector=None):
        monkeypatch.setattr(
            face_engine,
            "_ready",
            (cfg, detector or Detector(), recognizer or Recognizer(), None, []),
        )
        return cfg

    def decode(raw):
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        frame[0, 0, 0] = list(TURNS).index(raw.decode())
        return frame

    monkeypatch.setattr(face_engine, "_live_frame", decode)
    monkeypatch.setattr(face_engine, "_check_live", lambda nets, seen: None)
    return ready


def rejected(cfg, names, asked=DIRECTIONS):
    with pytest.raises(face_engine.CaptureError) as error:
        face_engine.inspect(cfg, frames(names), asked)
    return error.value


@pytest.mark.parametrize("asked", [["left"], ["right"], ["right", "left"]])
def test_small_turns_pass(engine, asked):
    cfg = engine()

    assert face_engine.inspect(cfg, frames(script(*asked)), asked) == [1.0, 0.0]


@pytest.mark.parametrize(
    "turn, reached", [("right", 0), ("slight_left", 67), ("nod", 0)]
)
def test_rejection_says_how_far_the_turn_got(engine, turn, reached):
    error = rejected(engine(), script(turn), ["left"])

    assert error.code == "movement_not_matched"
    assert error.detail["step"] == 1
    assert error.detail["reached"] == pytest.approx(reached, abs=2)


def test_turning_away_from_the_asked_side_counts_as_wrong(engine):
    sweep = ["right", "center"] * 3

    error = rejected(
        engine(), ["center"] * 4 + [n for t in sweep for n in [t] * 2], ["left"]
    )

    assert error.code == "movement_not_matched"
    assert error.detail["wrong"] > face_engine.MAX_WRONG


def moved_picture(roll=0.0, yaw=0.0, pitch=0.0):
    """Landmarks of the straight-ahead face printed on paper and turned in space."""
    points = landmarks()[4:14].reshape(5, 2) - CENTER
    r, y, p = np.radians([roll, yaw, pitch])
    x = points[:, 0] * np.cos(r) - points[:, 1] * np.sin(r)
    z_y = points[:, 0] * np.sin(r) + points[:, 1] * np.cos(r)
    # Seen by a camera 300 px away, about arm's length at this face size.
    depth = 300 + x * np.sin(y) + z_y * np.sin(p)
    flat = np.stack([x * np.cos(y), z_y * np.cos(p)], axis=1) * (300 / depth)[:, None]
    return (flat + CENTER).ravel().tolist()


@pytest.mark.parametrize(
    "tilt",
    [
        {"roll": 30},
        {"roll": -30},
        {"yaw": 35},
        {"pitch": -35},
        {"roll": 22, "pitch": 30},
    ],
)
def test_a_tilted_picture_of_a_face_is_not_a_turn(tilt):
    for asked in DIRECTIONS:
        track = face_engine.Track([asked])
        for points in [moved_picture()] * 3 + [moved_picture(**tilt)] * 4:
            track.feed(points)
        assert track.state["center"] and not track.done
        assert track.state["reached"] < 0.05


def test_every_photo_must_show_the_same_person(engine):
    cfg = engine(recognizer=Recognizer(other_person_at="right"))

    assert rejected(cfg, script(*DIRECTIONS)).code == "not_verified"


def test_even_a_small_second_face_ends_the_check(engine):
    cfg = engine(detector=Detector(extra=[landmarks(height=90)]))

    assert rejected(cfg, script("left"), ["left"]).code == "multiple_faces"


class OnePhotoDetector(Detector):
    """A problem in a single photo of an otherwise good burst."""

    def __init__(self, faces):
        super().__init__()
        self.faces, self.seen = faces, 0

    def detect(self, frame):
        self.seen += 1
        if self.seen == 2:
            return 1, np.array(self.faces) if self.faces else None
        return super().detect(frame)


@pytest.mark.parametrize(
    "faces, code",
    [([], "no_face"), ([landmarks(), landmarks()], "multiple_faces")],
)
def test_every_single_photo_needs_exactly_one_face(engine, faces, code):
    cfg = engine(detector=OnePhotoDetector(faces))

    assert rejected(cfg, script("left"), ["left"]).code == code


@pytest.mark.parametrize("count", [0, 4, face_engine.MAX_FRAMES + 1])
def test_the_burst_is_bounded(engine, count):
    assert rejected(engine(), ["center"] * count).code == "capture_invalid"
