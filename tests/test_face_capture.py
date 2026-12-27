"""Head-turn tracking and sequential decoding of browser clips.

Synthetic landmarks and a scripted decoder only: no models, faces or video files.
"""

import sys
import types
from types import SimpleNamespace

import numpy as np
import pytest

from web21 import face_engine

DIRECTIONS = ["left", "right", "up", "down"]
CENTER = (320.0, 240.0)


def landmarks(nose_dx=0.0, nose_dy=0.0):
    """A YuNet row for an unmirrored frame; the nose is offset in pixels.

    The person's right eye is on the left of the image. Eyes are 80 px apart and
    70 px above the mouth.
    """
    cx, cy = CENTER
    return np.array(
        [
            *(cx - 100, cy - 100, 200, 200),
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
# Modest turns: 0.10 of the eye distance, 0.07 of the eye-to-mouth height.
TURNS = {
    "center": (0, 0),
    "left": (8, 0),
    "right": (-8, 0),
    "up": (0, -5),
    "down": (0, 5),
    # Too small to count.
    "slight_left": (5, 0),
}
MIRRORED = {**TURNS, "left": TURNS["right"], "right": TURNS["left"]}


def script(*turns, each=1.0):
    """Look straight, then each turn, passing through straight ahead again."""
    timeline = [("center", each)]
    for turn in turns:
        timeline += [(turn, each), ("center", 0.4)]
    return timeline


class Clip:
    """A WebM-like capture: timestamps only, no frame count, FPS or seeking."""

    def __init__(self, timeline, fps=24, start_ms=5000.0):
        self.frames = [
            list(TURNS).index(turn)
            for turn, seconds in timeline
            for _ in range(round(seconds * fps))
        ]
        self.fps = fps
        self.start_ms = start_ms
        self.index = -1

    def get(self, prop):
        if prop == "msec":
            return self.start_ms + self.index * 1000 / self.fps
        return {
            "fourcc": float(int.from_bytes(b"VP90", "little")),
            "width": 640.0,
            "height": 480.0,
        }.get(prop, -9.2e18)

    def set(self, *args):
        raise AssertionError("browser clips cannot be seeked")

    def grab(self):
        if self.index + 1 >= len(self.frames):
            return False
        self.index += 1
        return True

    def retrieve(self):
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        frame[0, 0, 0] = self.frames[self.index]
        return True, frame


class Detector:
    def __init__(self, poses):
        self.poses = poses

    def setInputSize(self, size):
        pass

    def detect(self, frame):
        name = list(TURNS)[int(frame[0, 0, 0])]
        return 1, np.array([landmarks(*self.poses[name])])


class Recognizer:
    def __init__(self, other_person_at=None):
        self.other = other_person_at

    def alignCrop(self, frame, face):
        return frame

    def feature(self, crop):
        stranger = self.other and int(crop[0, 0, 0]) == list(TURNS).index(self.other)
        return np.array([[0.0, 1.0] if stranger else [1.0, 0.0]], dtype=np.float32)


@pytest.fixture(autouse=True)
def fake_cv2(monkeypatch):
    module = types.ModuleType("cv2")
    module.CAP_PROP_POS_MSEC = "msec"
    module.CAP_PROP_FOURCC = "fourcc"
    module.CAP_PROP_FRAME_WIDTH = "width"
    module.CAP_PROP_FRAME_HEIGHT = "height"
    monkeypatch.setitem(sys.modules, "cv2", module)


def inspect(timeline, asked=DIRECTIONS, poses=TURNS, recognizer=None):
    return face_engine._inspect_frames(
        SimpleNamespace(face_threshold=0.5),
        Clip(timeline),
        Detector(poses),
        recognizer or Recognizer(),
        face_engine.WEBM_CODECS,
        asked,
    )


def rejected(*args, **kwargs):
    with pytest.raises(face_engine.CaptureError) as error:
        inspect(*args, **kwargs)
    return error.value


@pytest.mark.parametrize("poses", [TURNS, MIRRORED], ids=["plain", "mirrored"])
@pytest.mark.parametrize("asked", [DIRECTIONS, ["up", "right", "down", "left"]])
@pytest.mark.parametrize("each", [0.45, 3.0], ids=["quick", "slow"])
def test_modest_turns_pass_at_any_speed(poses, asked, each):
    assert inspect(script(*asked, each=each), asked, poses) == [1.0, 0.0]


@pytest.mark.parametrize(
    "turns, step, reached",
    [
        # Out of order: the second step never comes.
        (["left", "up", "down"], 2, 0),
        (["slight_left", "up", "down"], 1, 69),
    ],
)
def test_rejection_says_which_step_and_how_far(turns, step, reached):
    error = rejected(script(*turns))

    assert error.code == "movement_not_matched"
    assert error.detail["step"] == step
    assert error.detail["direction"] == DIRECTIONS[step - 1]
    assert error.detail["reached"] == pytest.approx(reached, abs=2)


def test_waving_the_head_in_every_direction_does_not_pass():
    sweep = ["left", "up", "right", "down"] * 3

    error = rejected(script(*sweep), ["down", "right", "up", "left"])

    assert error.code == "movement_not_matched"
    assert error.detail["wrong"] > face_engine.MAX_WRONG


def test_camera_orientation_cannot_change_between_turns():
    # "right" done as the same image movement that was accepted for "left".
    error = rejected(script("left", "left", "up", "down"))

    assert (error.code, error.detail["step"]) == ("movement_not_matched", 2)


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
    [{"roll": 30}, {"roll": -30}, {"yaw": 35}, {"pitch": -35}, {"roll": 22, "pitch": 30}],
)
def test_a_tilted_picture_of_a_face_is_not_a_turn(tilt):
    for asked in DIRECTIONS:
        track = face_engine.Track([asked])
        for points in [moved_picture()] * 3 + [moved_picture(**tilt)] * 4:
            track.feed(points)
        assert track.state["center"] and not track.done
        assert track.state["reached"] < 0.05


def test_every_turn_must_show_the_same_person():
    error = rejected(script(*DIRECTIONS), recognizer=Recognizer(other_person_at="up"))

    assert error.code == "not_verified"


def test_a_clip_that_is_cut_off_is_too_short():
    assert rejected([("center", 1.0)]).code == "video_too_short"
