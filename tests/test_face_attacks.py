"""Presentation attacks that the camera check must reject, on synthetic landmarks.

Real-model measurements, including the attacks that still pass, come from
``python -m scripts.face_eval``.
"""

import numpy as np
import pytest

from tests.test_face_capture import (  # noqa: F401  (fake_cv2 is a fixture)
    DIRECTIONS,
    TURNS,
    Detector,
    fake_cv2,
    landmarks,
    rejected,
    script,
)


def test_a_still_photo_never_turns():
    error = rejected([("center", 8.0)])

    assert error.code == "movement_not_matched"
    assert error.detail["step"] == 1


@pytest.mark.parametrize("second_from", [0, 2], ids=["throughout", "mid-session"])
def test_a_second_face_in_the_picture_ends_the_check(monkeypatch, second_from):
    def detect(self, frame):
        name = list(TURNS)[int(frame[0, 0, 0])]
        face = landmarks(*self.poses[name])
        joined = second_from == 0 or name == DIRECTIONS[second_from]
        return 1, np.array([face, face] if joined else [face])

    monkeypatch.setattr(Detector, "detect", detect)

    assert rejected(script(*DIRECTIONS)).code == "multiple_faces"
