"""Head-turn geometry and sequential decoding of browser clips.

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

    The person's right eye is on the left of the image.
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
TURNS = {"left": (20, 0), "right": (-20, 0), "up": (0, -12), "down": (0, 12)}


@pytest.mark.parametrize("asked", DIRECTIONS)
@pytest.mark.parametrize("performed", DIRECTIONS)
def test_only_the_requested_direction_counts(asked, performed):
    center = face_engine.pose(landmarks())
    moved = face_engine.pose(landmarks(*TURNS[performed]))

    assert face_engine.turned(asked, center, moved) is (asked == performed)


class Clip:
    """A WebM-like capture: timestamps only, no frame count, FPS or seeking."""

    def __init__(self, turns, seconds, fps=24, start_ms=5000.0):
        self.turns = turns
        self.total = int(seconds * fps)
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
        if self.index + 1 >= self.total:
            return False
        self.index += 1
        return True

    def retrieve(self):
        segment = int(self.index / self.fps / face_engine.SEGMENT_SECONDS)
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        frame[0, 0, 0] = segment
        return True, frame


class Detector:
    def __init__(self, turns):
        self.turns = turns

    def setInputSize(self, size):
        pass

    def detect(self, frame):
        segment = int(frame[0, 0, 0])
        turn = TURNS[self.turns[segment - 1]] if segment else (0, 0)
        return 1, np.array([landmarks(*turn)])


class Recognizer:
    def alignCrop(self, frame, face):
        return frame

    def feature(self, crop):
        return np.array([[1.0, 0.0]], dtype=np.float32)


@pytest.fixture(autouse=True)
def fake_cv2(monkeypatch):
    module = types.ModuleType("cv2")
    module.CAP_PROP_POS_MSEC = "msec"
    module.CAP_PROP_FOURCC = "fourcc"
    module.CAP_PROP_FRAME_WIDTH = "width"
    module.CAP_PROP_FRAME_HEIGHT = "height"
    monkeypatch.setitem(sys.modules, "cv2", module)


def inspect(performed, asked, seconds=12.0):
    return face_engine._inspect_frames(
        SimpleNamespace(face_threshold=0.5),
        Clip(performed, seconds),
        Detector(performed),
        Recognizer(),
        face_engine.WEBM_CODECS,
        asked,
    )


def test_clip_without_duration_metadata_is_decoded_by_timestamp():
    assert inspect(DIRECTIONS, DIRECTIONS) == [1.0, 0.0]


@pytest.mark.parametrize(
    "performed, seconds, code",
    [
        (["right", "left", "up", "down"], 12.0, "movement_not_matched"),
        (DIRECTIONS, 7.0, "video_too_short"),
    ],
)
def test_rejections_name_the_reason(performed, seconds, code):
    with pytest.raises(face_engine.CaptureError) as error:
        inspect(performed, DIRECTIONS, seconds)

    assert error.value.code == code
