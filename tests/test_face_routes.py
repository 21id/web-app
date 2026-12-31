"""Face sign-in routes: enumeration, failure budget, replay, retry and revocation."""

import asyncio
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from web21 import face, face_engine
from web21.main import app
from web21.sessions import now

from .test_api import _enrolled_face, client, demo  # noqa: F401
from .test_login import signed


def browser():
    return TestClient(app, base_url="https://test", headers={"X-21ID": "1"})


def start(visitor, nickname="student", enroll=False):
    return visitor.post(
        "/api/face/start",
        json={"nickname": nickname, "consent": True, "enroll": enroll},
    )


def finish(visitor, challenge, payload):
    return visitor.post(
        "/api/face/finish",
        data={"id": challenge},
        files={"frames": ("a.jpg", payload, "image/jpeg")},
    )


@pytest.fixture
def enrolled(demo, monkeypatch):  # noqa: F811
    _enrolled_face(demo, monkeypatch)
    asyncio.run(face.indexes(app.state.db))
    return demo


def mismatch(monkeypatch):
    monkeypatch.setattr(face_engine, "inspect", lambda *args: [0.0, 1.0])


@pytest.mark.parametrize("nickname", ["nobody", "plain"])
def test_unenrolled_nickname_answers_like_a_mismatch(enrolled, monkeypatch, nickname):
    app.state.db.user.insert_one({"nickname": "plain", "is_verified": True})
    mismatch(monkeypatch)
    answers = []
    for name in ("student", nickname):
        visitor = browser()
        challenge = start(visitor, name)
        assert challenge.status_code == 200
        response = finish(visitor, challenge.json()["id"], name.encode())
        body = response.json()
        assert set(challenge.json()) == {"id", "directions", "expires_at"}
        answers.append((response.status_code, body["code"], sorted(body)))
        # Each nickname gets its own budget, so neither answer is influenced.
    assert answers[0] == answers[1]
    assert answers[0][:2] == (403, "not_verified")


def test_failed_capture_can_be_retried_and_replay_is_refused(enrolled):
    visitor = browser()
    challenge = start(visitor).json()["id"]
    reused = finish(visitor, challenge, b"enroll").json()
    assert reused["code"] == "capture_reused"
    assert reused["retry"]["id"] == challenge
    assert finish(visitor, challenge, b"fresh").json() == {"status": "ready"}


class Redis:
    """Budgets count; the short per-request cooldowns never block here."""

    def __init__(self):
        self.values = {}

    def set(self, key, value, nx=False, ex=None):
        return True

    def get(self, key):
        return self.values.get(key)

    def eval(self, script, keys, key, window):
        self.values[key] = self.values.get(key, 0) + 1
        return self.values[key]


def test_spent_budget_blocks_face_sign_in_only(enrolled, monkeypatch):
    mismatch(monkeypatch)
    # Budgets are live outside the synthetic demo.
    app.state.synthetic_demo = False  # `demo` removes it on teardown
    monkeypatch.setattr(app.state, "redis", Redis(), raising=False)
    visitor = browser()
    challenge = start(visitor).json()["id"]
    for attempt in range(face.CAPTURE_ATTEMPTS):
        body = finish(visitor, challenge, b"a%d" % attempt).json()
    assert "retry" not in body
    challenge = start(visitor).json()["id"]
    for attempt in range(2):
        finish(visitor, challenge, b"b%d" % attempt)
    blocked = start(visitor)
    assert blocked.status_code == 429
    assert blocked.json()["code"] == "too_many_failures"
    earlier = signed(True, stamp=int(time.time()) - 5)
    assert visitor.post("/api/login", json=earlier).is_success


def test_enrollment_retry_needs_no_new_proof_until_it_succeeds(demo, monkeypatch):  # noqa: F811
    demo.post("/api/login", json=signed(True))
    monkeypatch.setattr(face_engine, "available", lambda cfg: True)
    monkeypatch.setattr(face_engine, "encrypt", lambda cfg, value: "encrypted")
    app.state.settings.face_encryption_key = "test-key"

    def dark(*args):
        raise face_engine.CaptureError("no_face")

    monkeypatch.setattr(face_engine, "inspect", dark)
    challenge = start(demo, enroll=True).json()["id"]
    assert finish(demo, challenge, b"dark").json()["code"] == "no_face"
    monkeypatch.setattr(face_engine, "inspect", lambda *args: [1.0, 0.0])
    assert finish(demo, challenge, b"light").json() == {"status": "ready"}
    profile = app.state.db.web_profiles.find_one()
    # This page did not show the terminal switch.
    assert profile["face_consent_version"] == face.CONSENT_WITHOUT_TERMINALS
    assert start(demo, enroll=True).json()["code"] == "reauth_required"


def test_revocation_ends_face_sessions(enrolled):
    visitor = browser()
    challenge = start(visitor).json()["id"]
    assert finish(visitor, challenge, b"login").is_success
    db = app.state.db
    subject = str(db.user.find_one()["_id"])
    assert db.web_devices.find_one({f"members.{subject}": {"$regex": "^face:"}})

    assert enrolled.delete("/api/face").is_success

    assert not db.web_devices.find_one({f"members.{subject}": {"$regex": "^face"}})
    assert visitor.get("/api/me").status_code == 401


def live_budgets(monkeypatch):
    redis = Redis()
    app.state.synthetic_demo = False  # `demo` removes it on teardown
    monkeypatch.setattr(app.state, "redis", redis, raising=False)
    return redis


def test_abandoned_starts_spend_a_budget(enrolled, monkeypatch):
    live_budgets(monkeypatch)
    visitor = browser()
    for _ in range(face.START_BUDGETS[0][2]):
        challenge = start(visitor)
        assert challenge.json()["directions"][0] in face.DIRECTIONS
        assert len(challenge.json()["directions"]) == 1
    assert start(visitor).json()["code"] == "too_many_failures"
    # Another nickname from the same address is not held back.
    assert start(visitor, "nobody").status_code == 200


def test_invalid_uploads_from_a_stranger_do_not_block_the_student(
    enrolled, monkeypatch
):
    redis = live_budgets(monkeypatch)
    key, _, allowed = face.MISMATCH_BUDGET
    mismatch_key = "budget:web:" + key.format(nickname="student", ip="")

    def junk(*args):
        raise face_engine.CaptureError("capture_invalid")

    with monkeypatch.context() as patch:
        patch.setattr(face_engine, "inspect", junk)
        for address in range(allowed):
            stranger = TestClient(
                app,
                base_url="https://test",
                headers={"X-21ID": "1"},
                client=(f"203.0.113.{address + 1}", 1000),
            )
            challenge = start(stranger).json()["id"]
            finish(stranger, challenge, b"junk%d" % address)

    assert mismatch_key not in redis.values
    visitor = browser()
    challenge = start(visitor).json()["id"]
    assert finish(visitor, challenge, b"mine").json() == {"status": "ready"}


def test_match_signs_in_without_school_email(enrolled, monkeypatch):
    # No SMTP is configured and this is not the synthetic demo.
    app.state.synthetic_demo = False  # `demo` removes it on teardown
    monkeypatch.setattr(app.state, "redis", Redis(), raising=False)
    visitor = browser()
    challenge = start(visitor)
    assert challenge.status_code == 200
    response = finish(visitor, challenge.json()["id"], b"login")
    assert response.json() == {"status": "ready"}
    assert visitor.get("/api/me").status_code == 200


def test_optional_email_code_holds_the_session_back(enrolled):
    app.state.settings.face_email_code = True
    visitor = browser()
    challenge = start(visitor).json()["id"]
    result = finish(visitor, challenge, b"login").json()
    assert result["status"] == "second_factor"
    assert visitor.get("/api/me").status_code == 401
    assert visitor.post(
        "/api/face/verify", json={"id": challenge, "code": result["demo_code"]}
    ).is_success
    assert visitor.get("/api/me").status_code == 200


def test_capture_digests_expire(enrolled):
    index = app.state.db.web_face_captures.index_information()["at_1"]
    assert index["expireAfterSeconds"] == face.CAPTURE_RETENTION.total_seconds()
    stamp = app.state.db.web_face_captures.find_one()["at"]
    assert now() - stamp < timedelta(minutes=1)


def test_one_ipv6_network_shares_a_budget(monkeypatch):
    monkeypatch.setattr(face, "client_ip", lambda request: request.address)

    def keys(address):
        request = SimpleNamespace(address=address, cookies={})
        return face._budgets(request, "student", face.START_BUDGETS)

    assert keys("2001:db8:1:2::1") == keys("2001:db8:1:2:ffff::9")
    assert keys("2001:db8:1:2::1") != keys("2001:db8:1:3::1")


def frame(visitor, challenge):
    return visitor.post(
        "/api/face/frame",
        data={"id": challenge},
        files={"image": ("f.jpg", b"jpeg", "image/jpeg")},
    )


def test_live_frames_need_the_browser_challenge_and_are_bounded(enrolled, monkeypatch):
    seen = []

    def observe(cfg, raw, directions, state, debug):
        seen.append(state)
        return {"step": len(seen)}, {"step": len(seen)}

    monkeypatch.setattr(face_engine, "observe", observe)
    monkeypatch.setattr(face, "LIVE_FRAMES", 2)
    visitor = browser()
    challenge = start(visitor).json()["id"]

    assert frame(browser(), challenge).status_code == 410
    assert [frame(visitor, challenge).json() for _ in range(2)] == [
        {"step": 1},
        {"step": 2},
    ]
    assert frame(visitor, challenge).status_code == 410
    # Progress is carried from one frame to the next.
    assert seen == [None, {"step": 1}]


def search(visitor):
    return visitor.post("/api/face/start", json={"consent": True, "enroll": False})


def confirm(visitor, challenge, accept=True):
    return visitor.post("/api/face/confirm", json={"id": challenge, "accept": accept})


def test_search_asks_is_this_you_and_tells_the_student(enrolled):
    visitor = browser()
    challenge = search(visitor).json()
    assert len(challenge["directions"]) == 1

    found = finish(visitor, challenge["id"], b"search").json()

    assert found == {"status": "confirm", "id": challenge["id"], "nickname": "student"}
    assert visitor.get("/api/me").status_code == 401
    db = app.state.db
    subject = db.user.find_one()["_id"]
    notice = db.web_delivery_outbox.find_one({"kind": "signin_notice"})
    assert notice["subject"] == subject
    assert db.security_events.find_one(
        {"action": "face.identify", "outcome": "ok", "subject_id": subject}
    )
    # Only the browser that showed the face can answer.
    assert confirm(browser(), challenge["id"]).status_code == 410
    assert confirm(visitor, challenge["id"]).json() == {"status": "ready"}
    assert visitor.get("/api/me").status_code == 200
    assert confirm(visitor, challenge["id"]).status_code == 410


def test_not_me_signs_nobody_in(enrolled):
    visitor = browser()
    challenge = search(visitor).json()["id"]
    finish(visitor, challenge, b"search")

    assert confirm(visitor, challenge, accept=False).json() == {"status": "rejected"}

    assert confirm(visitor, challenge).status_code == 410
    assert visitor.get("/api/me").status_code == 401


@pytest.mark.parametrize(
    "prepare",
    [
        lambda db: None,
        # Enrolled before the consent text covered searching.
        lambda db: db.web_profiles.update_one(
            {}, {"$set": {"face_consent_version": 1}}
        ),
    ],
    ids=["stranger", "old consent"],
)
def test_a_failed_search_says_nothing_about_anyone(enrolled, monkeypatch, prepare):
    prepare(app.state.db)
    if app.state.db.web_profiles.find_one()["face_consent_version"] != 1:
        mismatch(monkeypatch)
    visitor = browser()

    response = finish(visitor, search(visitor).json()["id"], b"search")

    assert response.status_code == 403
    assert response.json()["code"] == "not_recognised"
    assert "student" not in response.text
    assert set(response.json()) == {"code", "message", "detail", "retry"}
    assert not app.state.db.web_delivery_outbox.find_one({"kind": "signin_notice"})


def test_search_is_limited_per_browser(enrolled, monkeypatch):
    live_budgets(monkeypatch)
    mismatch(monkeypatch)
    visitor = browser()
    challenge = search(visitor).json()["id"]
    for attempt in range(face.CAPTURE_ATTEMPTS):
        finish(visitor, challenge, b"c%d" % attempt)
    challenge = search(visitor).json()["id"]
    finish(visitor, challenge, b"d")

    assert search(visitor).json()["code"] == "too_many_failures"
    # Another browser at the same address still has tries.
    assert search(browser()).status_code == 200


def test_the_search_threshold_rises_with_the_number_enrolled():
    levels = [face.search_threshold(0.45, n) for n in (1, 100, 1800, 10_000)]

    assert levels[0] == 0.45
    assert levels == sorted(levels) and levels[2] >= 0.5


def test_a_close_second_is_not_a_match():
    near = [("a", [1.0, 0.0]), ("b", [0.999, 0.045])]

    assert face_engine.best_match(near, [1.0, 0.0], 0.5, 0.05) is None
    assert face_engine.best_match(near[:1], [1.0, 0.0], 0.5, 0.05) == "a"


def test_one_photo_of_someone_else_stops_the_search(enrolled, monkeypatch):
    def mixed(cfg, frames, directions, each):
        each.extend([[1.0, 0.0], [0.0, 1.0]])
        return [1.0, 0.0]

    monkeypatch.setattr(face_engine, "inspect", mixed)
    visitor = browser()

    response = finish(visitor, search(visitor).json()["id"], b"mixed")

    assert response.json()["code"] == "not_recognised"
