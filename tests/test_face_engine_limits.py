"""Deterministic safety limits for the local face engine.

Uses synthetic images and in-memory config only: no models, faces or network.
"""

import io
from threading import Lock
from types import SimpleNamespace

import pytest
from PIL import Image

from web21 import face_engine


@pytest.fixture
def engine_cfg():
    return SimpleNamespace(face_enabled=True)


@pytest.fixture
def ready_engine(monkeypatch, engine_cfg):
    monkeypatch.setattr(
        face_engine, "_ready", (engine_cfg, None, None, None, [])
    )
    return engine_cfg


def jpeg(width=64, height=48, kind="JPEG"):
    out = io.BytesIO()
    Image.new("RGB", (width, height)).save(out, kind)
    return out.getvalue()


def test_disabled_config_never_touches_models(monkeypatch):
    cfg = SimpleNamespace(face_enabled=False)
    monkeypatch.setattr(face_engine, "_ready", None)

    face_engine.initialize(cfg)

    assert face_engine.available(cfg) is False
    with pytest.raises(RuntimeError, match="unavailable"):
        face_engine.inspect(cfg, [jpeg()] * face_engine.MIN_FRAMES, [])


def test_engine_bound_to_other_config_is_unavailable(ready_engine):
    other = SimpleNamespace(face_enabled=True)

    assert face_engine.available(ready_engine) is True
    assert face_engine.available(other) is False
    with pytest.raises(RuntimeError, match="unavailable"):
        face_engine._engine(other)


@pytest.mark.parametrize(
    "raw",
    [
        None,
        b"",
        b"not-a-picture",
        jpeg(kind="PNG"),
        jpeg(face_engine.MAX_FRAME_EDGE + 1, 8),
        b"\xff\xd8" + b"\x00" * face_engine.MAX_FRAME_BYTES,
    ],
)
def test_unrecognised_or_oversized_photos_are_rejected_before_detection(
    ready_engine, raw
):
    with pytest.raises(face_engine.CaptureError) as error:
        face_engine.inspect(ready_engine, [raw] * face_engine.MIN_FRAMES, [])

    assert error.value.code == "capture_invalid"


def test_detector_slot_saturation_fails_fast_and_keeps_holder_lock(
    monkeypatch, ready_engine
):
    slot = Lock()
    monkeypatch.setattr(face_engine, "_decoder_slot", slot)
    assert slot.acquire(blocking=False)
    try:
        with pytest.raises(RuntimeError, match="busy"):
            face_engine.inspect(ready_engine, [jpeg()] * face_engine.MIN_FRAMES, [])
        # The rejected call must not release a lock it never acquired.
        assert slot.locked() is True
    finally:
        slot.release()


def test_detector_slot_released_when_detection_raises(monkeypatch, ready_engine):
    slot = Lock()
    monkeypatch.setattr(face_engine, "_decoder_slot", slot)

    def broken(*args):
        raise RuntimeError("synthetic native failure")

    monkeypatch.setattr(face_engine, "_faces", broken)

    with pytest.raises(RuntimeError, match="synthetic native failure"):
        face_engine.inspect(ready_engine, [jpeg()] * face_engine.MIN_FRAMES, [])

    assert slot.locked() is False
