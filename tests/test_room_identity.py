import sys
from datetime import timedelta
from types import ModuleType
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from web21 import room_identity
from web21.main import app
from web21.sessions import now

from .test_api import client as client  # noqa: F401

IDENT = "i" * 40
BOT = "b" * 40


@pytest.fixture
def svc(client):  # noqa: F811
    settings = app.state.settings
    settings.room_identity_token = IDENT
    settings.room_bot_token = BOT
    app.state.redis = Mock()
    app.state.redis.set.return_value = True
    # Service callers do not send the browser header.
    return TestClient(app, base_url="https://test")


def jpeg(text=None, size=240):
    if text:
        img = cv2.QRCodeEncoder.create().encode(text)
        img = cv2.resize(img, None, fx=4, fy=4, interpolation=cv2.INTER_NEAREST)
        img = cv2.copyMakeBorder(img, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255)
    else:
        img = np.random.default_rng(1).integers(0, 255, (size, size), dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return buf.tobytes()


def post(svc, data, token=IDENT, candidates="student", mode="auto", **extra):
    headers = {
        "Authorization": "Bearer " + token,
        "Content-Type": "image/jpeg",
        "X-Camera-Id": "cam-1",
        "X-Horizontal": "60",
        "X-Vertical": "60",
        "X-Mode": mode,
        "X-Candidates": candidates,
    } | extra
    return svc.post("/api/room-identity/frame", content=data, headers=headers)


def issue(svc, telegram_id=123):
    return svc.post(
        "/api/room-identity/issue",
        json={"telegram_id": telegram_id},
        headers={"Authorization": "Bearer " + BOT},
    )


def user(db):
    return db.user.find_one({"nickname": "student"})


def test_frame_and_resolve_require_the_identity_bearer(svc):
    data = jpeg()
    assert post(svc, data, token="x" * 40).status_code == 401
    assert post(svc, data, token=BOT).status_code == 401
    assert svc.post("/api/room-identity/frame", content=data).status_code == 401
    assert svc.get("/api/room-identity/resolve?nickname=student").status_code == 401
    app.state.settings.room_identity_token = ""
    assert post(svc, data, token="").status_code == 503


def test_qr_code_is_single_use_and_matches_resolved_subject(svc):
    code = issue(svc).json()
    assert code["expires_in"] == 60 and code["code"].startswith("21room:")
    stored = list(app.state.db.web_room_codes.find())
    assert len(stored) == 1 and code["code"][7:] not in str(stored)
    resolved = svc.get(
        "/api/room-identity/resolve?nickname=Student",
        headers={"Authorization": "Bearer " + IDENT},
    ).json()
    assert resolved == {
        "subject": str(user(app.state.db)["_id"]),
        "nickname": "student",
    }
    frame = jpeg(code["code"])
    ok = post(svc, frame).json()
    assert ok == {"status": "approved", **resolved}
    assert post(svc, frame).json() == {"status": "denied"}
    assert app.state.db.web_room_codes.count_documents({}) == 0


def test_qr_outside_roster_or_expired_is_denied_and_burned(svc):
    code = issue(svc).json()["code"]
    assert post(svc, jpeg(code), candidates="other").json() == {"status": "denied"}
    assert app.state.db.web_room_codes.count_documents({}) == 0
    code = issue(svc).json()["code"]
    app.state.db.web_room_codes.update_many(
        {}, {"$set": {"expires_at": now() - timedelta(seconds=1)}}
    )
    assert post(svc, jpeg(code)).json() == {"status": "denied"}


def test_unverified_user_never_gets_code_or_approval(svc):
    app.state.db.user.update_one(
        {"nickname": "student"}, {"$set": {"is_verified": False}}
    )
    assert issue(svc).status_code == 404
    assert (
        svc.get(
            "/api/room-identity/resolve?nickname=student",
            headers={"Authorization": "Bearer " + IDENT},
        ).status_code
        == 404
    )


def test_issue_uses_separate_bot_token_and_one_live_code(svc):
    bad = svc.post(
        "/api/room-identity/issue",
        json={"telegram_id": 123},
        headers={"Authorization": "Bearer " + IDENT},
    )
    assert bad.status_code == 401
    assert issue(svc, 999).status_code == 404
    issue(svc)
    issue(svc)
    assert app.state.db.web_room_codes.count_documents({}) == 1
    assert (
        svc.post(
            "/api/room-identity/issue",
            json={"telegram_id": "123"},
            headers={"Authorization": "Bearer " + BOT},
        ).status_code
        == 422
    )


@pytest.mark.parametrize(
    ("kwargs", "status"),
    [
        ({"mode": "never"}, 422),
        ({"candidates": "bad name"}, 422),
        ({"candidates": b"st\xfcdent"}, 422),
        ({"X-Horizontal": "9"}, 422),
        ({"X-Camera-Id": "a b"}, 422),
        ({"Content-Type": "text/plain"}, 415),
    ],
)
def test_frame_input_is_validated(svc, kwargs, status):
    extra = {k: v for k, v in kwargs.items() if k.startswith(("X-", "Content"))}
    opts = {k: v for k, v in kwargs.items() if k in ("mode", "candidates")}
    assert post(svc, jpeg(), **opts, **extra).status_code == status


def test_frame_size_and_dimensions_are_bounded(svc):
    assert (
        post(svc, b"\xff\xd8" + b"0" * (room_identity.MAX_FRAME_BYTES)).status_code
        == 413
    )
    assert post(svc, b"not a jpeg").status_code == 422
    ok, buf = cv2.imencode(
        ".jpg",
        np.zeros((room_identity.MAX_SIDE + 8, room_identity.MAX_SIDE + 8), np.uint8),
    )
    assert ok
    huge = buf.tobytes()
    assert len(huge) <= room_identity.MAX_FRAME_BYTES
    assert post(svc, huge).status_code == 422


def test_busy_when_decoder_slots_are_taken(svc, monkeypatch):
    monkeypatch.setattr(app.state.settings, "face_room_standalone", True, raising=False)
    assert room_identity._slots.acquire(blocking=False)
    assert room_identity._slots.acquire(blocking=False)
    try:
        assert post(svc, jpeg()).status_code == 503
    finally:
        room_identity._slots.release()
        room_identity._slots.release()
    assert post(svc, jpeg()).json() == {"status": "idle"}


def fake_faces(monkeypatch, result):
    calls = []
    module = ModuleType("web21.room_faces")

    def identify(
        settings, db, camera_id, frame, candidates, horizontal, vertical, mode
    ):
        calls.append(
            (camera_id, frame.shape[2], candidates, horizontal, vertical, mode)
        )
        return result

    module.identify = identify
    monkeypatch.setitem(sys.modules, "web21.room_faces", module)
    return calls


def test_faces_in_auto_and_button_and_result_is_revalidated(svc, monkeypatch):
    subject = str(user(app.state.db)["_id"])
    calls = fake_faces(
        monkeypatch, {"status": "approved", "subject": subject, "nickname": "student"}
    )
    assert post(svc, jpeg(), mode="auto").json()["status"] == "approved"
    assert calls[-1][5] == "auto"
    calls.clear()
    assert post(svc, jpeg(), mode="auto", candidates="").json() == {"status": "idle"}
    assert not calls
    assert post(svc, jpeg(), mode="button", candidates="student,peer").json() == {
        "status": "approved",
        "subject": subject,
        "nickname": "student",
    }
    assert calls == [("cam-1", 3, ["student", "peer"], 60, 60, "button")]


@pytest.mark.parametrize(
    "result",
    [
        {"status": "approved", "subject": "not-the-user", "nickname": "student"},
        {"status": "approved", "subject": "x", "nickname": "outsider"},
        {"status": "approved"},
        {"status": "bogus"},
        "approved",
    ],
)
def test_untrusted_face_results_fail_closed(svc, monkeypatch, result):
    fake_faces(monkeypatch, result)
    body = post(svc, jpeg(), mode="button").json()
    assert body["status"] in ("denied", "idle") and "subject" not in body


def test_face_left_right_pass_through(svc, monkeypatch):
    fake_faces(monkeypatch, {"status": "left", "subject": "leak"})
    assert post(svc, jpeg(), mode="button").json() == {"status": "left"}


@pytest.mark.parametrize(
    "scale,border,quality",
    [(2, 20, 90), (3, 40, 70), (4, 30, 95), (6, 60, 60), (8, 16, 85)],
)
def test_qr_text_decodes_varied_real_jpegs(scale, border, quality):
    for n in range(12):
        text = "21room:" + ("aB3_-" * 9)[: 22 + n * 2] + str(n)
        img = cv2.QRCodeEncoder.create().encode(text)
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
        img = cv2.copyMakeBorder(
            img, border, border, border, border, cv2.BORDER_CONSTANT, value=255
        )
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
        assert ok
        frame = room_identity.decode(buf.tobytes())
        assert frame is not None
        assert room_identity._qr_text(frame) == text
