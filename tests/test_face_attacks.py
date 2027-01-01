"""Presentation attacks that the camera check must reject, on synthetic input.

Real-model measurements, including the attacks that still pass, come from
``python -m scripts.face_eval``.
"""

import numpy as np
import pytest

from web21 import face_engine

from .test_face_capture import Detector, landmarks, rejected, script
from .test_face_capture import engine as engine
from .test_face_engine_checks import face_row

# The passive checks as they are before the ``engine`` fixture stubs them out.
check_live = face_engine._check_live

BOX = [220.0, 140.0, 200.0, 200.0]


def test_a_still_photo_never_turns(engine):
    error = rejected(engine(), ["center"] * 10, ["left"])

    assert error.code == "movement_not_matched"
    assert error.detail["step"] == 1


def test_a_second_face_of_similar_size_ends_the_check(engine):
    cfg = engine(detector=Detector(extra=[landmarks(height=180)]))

    assert rejected(cfg, script("left"), ["left"]).code == "multiple_faces"


def noise(seed):
    return np.random.default_rng(seed).integers(80, 180, (480, 640, 3), np.uint8)


def smooth(seed):
    """A soft, slightly different picture each time, like a webcam face."""
    import cv2

    return cv2.GaussianBlur(noise(seed), (0, 0), 6)


def verdict(monkeypatch, images, live=1.0):
    monkeypatch.setattr(face_engine, "_model_scores", lambda *args: [live, live])
    try:
        check_live([], [(image, face_row()) for image in images])
    except face_engine.CaptureError as error:
        return error.code
    return "pass"


def test_ordinary_photos_pass_the_passive_checks(monkeypatch):
    assert verdict(monkeypatch, [smooth(i) for i in range(5)]) == "pass"


def test_the_model_calling_it_a_print_or_screen_fails(monkeypatch):
    assert verdict(monkeypatch, [smooth(i) for i in range(5)], live=0.2) == "not_live"


def test_the_same_picture_over_and_over_fails(monkeypatch):
    assert verdict(monkeypatch, [smooth(1)] * 5) == "not_live"


def test_a_screen_pixel_grid_fails(monkeypatch):
    yy, xx = np.mgrid[0:480, 0:640]
    grid = 1 + 0.3 * np.sin(2 * np.pi * (xx + 0.3 * yy) / 4)
    images = [
        (smooth(i) * grid[..., None]).clip(0, 255).astype(np.uint8) for i in range(5)
    ]

    assert verdict(monkeypatch, images) == "not_live"


def test_a_phone_or_print_outline_around_the_face_fails(monkeypatch):
    import cv2

    images = []
    for i in range(5):
        image = smooth(i)
        cv2.rectangle(image, (180, 90), (460, 390), (0, 0, 0), 10)
        images.append(image)

    assert verdict(monkeypatch, images) == "not_live"


@pytest.mark.parametrize("asked", ["left", "right"])
def test_a_recording_of_the_other_turn_fails(engine, asked):
    other = {"left": "right", "right": "left"}[asked]

    assert rejected(engine(), script(other), [asked]).code == "movement_not_matched"
