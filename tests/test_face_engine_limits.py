"""Deterministic safety limits for the local face engine.

Uses synthetic bytes, a stub cv2 module and in-memory config only: no models,
no real faces, no native decoding and no network.
"""

import math
import sys
import types
from threading import Lock
from types import SimpleNamespace

import pytest

from web21 import face_engine


class _ClosedCapture:
    """Stand-in for cv2.VideoCapture that never opens and records release."""

    instances = []

    def __init__(self):
        self.released = False
        self.open_result = False
        self.open_error = None
        _ClosedCapture.instances.append(self)

    def open(self, *args):
        if self.open_error is not None:
            raise self.open_error
        return self.open_result

    def release(self):
        self.released = True


@pytest.fixture
def fake_cv2(monkeypatch):
    _ClosedCapture.instances = []
    module = types.ModuleType("cv2")
    module.CAP_FFMPEG = 1900
    module.CAP_PROP_N_THREADS = 1
    module.VideoCapture = _ClosedCapture
    monkeypatch.setitem(sys.modules, "cv2", module)
    return module


@pytest.fixture
def engine_cfg():
    return SimpleNamespace(face_enabled=True)


@pytest.fixture
def ready_engine(monkeypatch, tmp_path, engine_cfg):
    monkeypatch.setattr(
        face_engine, "_ready", (engine_cfg, str(tmp_path), None, None, None)
    )
    return engine_cfg


WEBM_MAGIC = b"\x1a\x45\xdf\xa3" + b"\x00" * 16


def test_disabled_config_never_touches_capture_or_models(monkeypatch):
    cfg = SimpleNamespace(face_enabled=False)

    def fail(*args, **kwargs):
        raise AssertionError("disabled Face ID must not load anything")

    monkeypatch.setattr(face_engine, "_capture_dir", fail)
    monkeypatch.setattr(face_engine, "_ready", None)

    face_engine.initialize(cfg)

    assert face_engine._ready is None
    assert face_engine.available(cfg) is False
    with pytest.raises(RuntimeError, match="unavailable"):
        face_engine.inspect(cfg, WEBM_MAGIC, [])


def test_engine_bound_to_other_config_is_unavailable(ready_engine):
    other = SimpleNamespace(face_enabled=True)

    assert face_engine.available(ready_engine) is True
    assert face_engine.available(other) is False
    with pytest.raises(RuntimeError, match="unavailable"):
        face_engine._engine(other)


def _rejection(cfg, raw):
    with pytest.raises(face_engine.CaptureError) as error:
        face_engine.inspect(cfg, raw, [])
    return error.value.code


@pytest.mark.parametrize(
    "width, height",
    [
        (0, 720),
        (720, 0),
        (-1, 720),
        (720, -1),
        (math.nan, 720),
        (720, math.nan),
        (math.inf, 720),
        (720, -math.inf),
        (face_engine.MAX_EDGE + 1, 1),
        (1, face_engine.MAX_EDGE + 1),
        (1280, 1280),
    ],
)
def test_nonfinite_or_out_of_range_metadata_is_rejected(width, height):
    assert face_engine._size_allowed(width, height) is False


def test_maximum_declared_size_is_accepted_at_the_boundary():
    assert face_engine._size_allowed(face_engine.MAX_EDGE, 720) is True


@pytest.mark.parametrize(
    "raw",
    [
        None,
        b"",
        b"\x00" * 64,
        b"not-a-container-at-all",
        b"\x00\x00\x00\x18" + b"\x00" * 4 + b"xxxx" + b"\x00" * 8,
    ],
)
def test_unrecognised_or_empty_media_is_rejected_before_decoding(
    fake_cv2, ready_engine, raw
):
    assert _rejection(ready_engine, raw) == "video_invalid"
    assert _ClosedCapture.instances == []


def test_oversized_media_is_rejected_before_decoding(fake_cv2, ready_engine):
    raw = WEBM_MAGIC + b"\x00" * face_engine.MAX_CAPTURE_BYTES

    assert _rejection(ready_engine, raw) == "video_invalid"
    assert _ClosedCapture.instances == []


def test_decoder_slot_saturation_fails_fast_and_keeps_holder_lock(
    monkeypatch, fake_cv2, ready_engine
):
    slot = Lock()
    monkeypatch.setattr(face_engine, "_decoder_slot", slot)
    assert slot.acquire(blocking=False)
    try:
        with pytest.raises(RuntimeError, match="busy"):
            face_engine.inspect(ready_engine, WEBM_MAGIC, [])
        # The rejected call must not release a lock it never acquired.
        assert slot.locked() is True
        assert _ClosedCapture.instances == []
    finally:
        slot.release()


def test_decoder_slot_released_after_closed_capture(
    monkeypatch, fake_cv2, ready_engine
):
    slot = Lock()
    monkeypatch.setattr(face_engine, "_decoder_slot", slot)

    assert _rejection(ready_engine, WEBM_MAGIC) == "video_unreadable"

    assert slot.locked() is False
    assert len(_ClosedCapture.instances) == 1
    assert _ClosedCapture.instances[0].released is True


def test_decoder_slot_and_capture_cleaned_up_when_open_raises(
    monkeypatch, fake_cv2, ready_engine
):
    slot = Lock()
    monkeypatch.setattr(face_engine, "_decoder_slot", slot)
    original_init = _ClosedCapture.__init__

    def raising_init(self):
        original_init(self)
        self.open_error = RuntimeError("synthetic native failure")

    monkeypatch.setattr(_ClosedCapture, "__init__", raising_init)

    with pytest.raises(RuntimeError, match="synthetic native failure"):
        face_engine.inspect(ready_engine, WEBM_MAGIC, [])

    assert slot.locked() is False
    assert _ClosedCapture.instances[0].released is True
