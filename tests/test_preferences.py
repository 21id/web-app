"""Defaults and refusals: terminals that recognise a face, and messages from apps."""

from unittest.mock import Mock
from uuid import uuid4

import mongomock
import pytest
from bson import ObjectId

from web21 import app_notifications, face, face_engine
from web21.main import app
from web21.migrate_preferences import apply, plan
from web21.sessions import now

from .test_api import catalog as catalog
from .test_api import client as client
from .test_api import demo as demo
from .test_face_routes import Redis, finish
from .test_login import signed
from .test_platform import messaging as messaging
from .test_platform import world as world

IDENT = "i" * 40


@pytest.fixture
def camera(demo, monkeypatch):
    """A signed-in student whose captures always succeed."""
    monkeypatch.setattr(face_engine, "available", lambda cfg: True)
    monkeypatch.setattr(face_engine, "inspect", lambda *args: [1.0, 0.0])
    monkeypatch.setattr(face_engine, "encrypt", lambda cfg, value: "encrypted")
    monkeypatch.setattr(face_engine, "decrypt", lambda cfg, value: [1.0, 0.0])
    app.state.settings.face_enabled = True
    app.state.settings.face_threshold = 0.9
    app.state.settings.face_encryption_key = "test-key"
    return demo


def enroll(c, **body):
    db = app.state.db
    if not db.web_devices.find_one():
        assert c.post("/api/login", json=signed(True)).is_success
    # A recent sign-in is needed for every capture.
    proof = {"subject": db.user.find_one()["_id"], "at": now()}
    db.web_devices.update_one({}, {"$set": {"face_reauth": proof}})
    started = c.post(
        "/api/face/start",
        json={"nickname": "student", "consent": True, "enroll": True, **body},
    )
    assert started.status_code == 200, started.text
    photo = str(uuid4()).encode()
    assert finish(c, started.json()["id"], photo).json() == {"status": "ready"}
    return app.state.db.web_profiles.find_one()


def room(c):
    return c.get("/api/face/room").json()


def test_first_enrolment_turns_terminals_on(camera):
    profile = enroll(camera, room=True)
    assert profile["face_room_choice"] == "on"
    assert profile["face_room_at"] == profile["face_room_choice_at"]
    assert profile["face_consent_version"] == face.CONSENT_VERSION == 3
    assert room(camera) == {"enabled": True, "enrolled": True, "choice": "on"}


def test_the_switch_can_be_off_during_setup(camera):
    profile = enroll(camera, room=False)
    assert profile["face_room_choice"] == "off" and "face_room_at" not in profile


def test_a_page_without_the_switch_neither_asks_nor_records_the_new_text(camera):
    """The page from before the release may still be open while it is deployed."""
    profile = enroll(camera)
    assert not {"face_room_at", "face_room_choice"} & set(profile)
    assert profile["face_consent_version"] == 2
    assert room(camera) == {"enabled": False, "enrolled": True, "choice": None}
    camera.put("/api/face/room")
    app.state.db.web_profiles.update_one({}, {"$set": {"face_consent_version": 3}})
    profile = enroll(camera)
    # An earlier, newer consent is not lost by a replaced reference.
    assert profile["face_consent_version"] == 3 and "face_room_at" in profile


def test_a_new_reference_never_changes_the_switch(camera):
    enroll(camera, room=True)
    assert camera.delete("/api/face/room").is_success
    for wanted in (True, False):
        profile = enroll(camera, room=wanted)
        assert profile["face_room_choice"] == "off" and "face_room_at" not in profile
    assert camera.put("/api/face/room").is_success
    before = app.state.db.web_profiles.find_one()["face_room_at"]
    assert enroll(camera, room=False)["face_room_at"] == before


def test_an_unknown_old_choice_stays_off(camera):
    enroll(camera, room=True)
    app.state.db.web_profiles.update_one(
        {},
        {
            "$unset": {
                "face_room_at": "",
                "face_room_choice": "",
                "face_room_choice_at": "",
            }
        },
    )
    assert room(camera) == {"enabled": False, "enrolled": True, "choice": None}
    profile = enroll(camera)
    assert "face_room_at" not in profile and "face_room_choice" not in profile


def test_an_off_survives_removing_face_id(camera):
    enroll(camera, room=True)
    camera.delete("/api/face/room")
    assert camera.delete("/api/face").is_success
    assert room(camera) == {"enabled": False, "enrolled": False, "choice": "off"}
    # A page that does not send the switch must not turn it on again.
    assert "face_room_at" not in enroll(camera)
    camera.delete("/api/face")
    assert enroll(camera, room=True)["face_room_choice"] == "on"


def test_an_off_chosen_before_any_setup_is_kept(camera):
    camera.post("/api/login", json=signed(True))
    assert camera.delete("/api/face/room").is_success
    assert "face_room_at" not in enroll(camera)


@pytest.mark.parametrize("version,found", [(1, False), (2, True), (3, True)])
def test_the_new_consent_text_keeps_older_references_valid(camera, version, found):
    enroll(camera)
    app.state.db.web_profiles.update_one(
        {}, {"$set": {"face_consent_version": version}}
    )
    result = face._search(app.state, [1.0, 0.0], [])
    assert bool(result) is found


def test_an_oversized_capture_is_refused_not_a_server_error(camera):
    c = camera
    c.post("/api/login", json=signed(True))
    for path, field, limit in (
        ("/api/face/frame", "image", face._MAX_FRAME_BYTES),
        ("/api/face/finish", "frames", face._MAX_REQUEST_BYTES),
    ):
        answer = c.post(
            path,
            data={"id": str(uuid4())},
            files={field: ("a.jpg", b"x" * (limit + 1), "image/jpeg")},
        )
        assert (answer.status_code, answer.json()["code"]) == (422, "video_invalid")


@pytest.fixture
def terminal(client, monkeypatch):
    app.state.settings.room_identity_token = IDENT
    monkeypatch.setattr(app.state, "redis", Redis(), raising=False)
    db = app.state.db
    uid = db.user.find_one()["_id"]
    db.web_profiles.insert_one(
        {"_id": uid, "face_reference": "x", "face_room_at": now()}
    )

    def ask(nickname="student", token=IDENT, **body):
        return client.post(
            "/api/room-identity/resolve",
            json={"nickname": nickname, "purpose": "face", **body},
            headers={"Authorization": "Bearer " + token},
        )

    return ask, db, uid


def test_a_terminal_learns_why_one_named_student_is_not_recognised(terminal):
    ask, db, uid = terminal
    assert ask("Student").json() == {"subject": str(uid), "nickname": "student"}

    def refused(nickname="student", **body):
        answer = ask(nickname, **body)
        return answer.status_code, answer.json()["code"]

    assert refused("nobody") == (404, "student_not_found")
    db.web_profiles.update_one({}, {"$unset": {"face_room_at": ""}})
    assert refused() == (409, "face_recognition_refused")
    db.web_profiles.update_one({}, {"$unset": {"face_reference": ""}})
    assert refused() == (409, "face_not_enrolled")
    db.web_apps.insert_one({"_id": "rooms", "client_id": "rooms-client"})
    db.user_blocks.insert_one(
        {"user_id": uid, "blocked_kind": "app", "blocked_id": "rooms"}
    )
    assert refused(app_id="rooms") == (403, "student_blocked")
    assert refused(app_id="rooms-client") == (403, "student_blocked")
    assert refused(app_id="other") == (409, "face_not_enrolled")
    db.user.update_one({}, {"$set": {"is_verified": False}})
    assert refused() == (404, "student_not_found")


def test_the_named_check_needs_the_service_token_and_is_limited(terminal):
    ask, *_ = terminal
    assert ask(token="x" * 40).status_code == 401
    answers = [ask() for _ in range(11)]
    assert [a.status_code for a in answers] == [200] * 10 + [429]
    assert answers[-1].json()["code"] == "rate_limited"
    assert answers[-1].json()["retry_after"] == 60


@pytest.fixture
def live(messaging, monkeypatch):
    """The message fixtures with real budgets."""
    app.state.synthetic_demo = False  # `world` removes it on teardown
    monkeypatch.setattr(app.state, "redis", Redis(), raising=False)
    return messaging


OFF = [
    {"app_messages": False},
    {"app_invites_opt_in": False},
    {"app_messages": False, "app_invites_opt_in": True},
]


@pytest.mark.parametrize("preference", OFF)
def test_a_refusal_is_told_and_leaves_no_trace_of_the_name(live, preference):
    world, _, send = live
    world.student("peer", **preference)
    key = uuid4()
    answer = send("peer", key)
    assert (answer.status_code, answer.json()["code"]) == (409, "recipient_refused")
    for name in ("delegated_messages", "delegated_quotas", "web_delivery_outbox"):
        assert world.db[name].count_documents({}) == 0
    assert "peer" not in str(list(world.db.security_events.find()))
    # The same request works once the student allows messages again.
    world.db.user.update_one({"nickname": "peer"}, {"$set": {"app_messages": True}})
    assert send("peer", key).status_code == 202


@pytest.mark.parametrize("preference", [{}, {"app_messages": True}])
def test_messages_are_on_by_default(live, preference):
    world, _, send = live
    world.student("peer", **preference)
    assert send("peer").status_code == 202
    assert world.db.web_delivery_outbox.count_documents({}) == 1


def test_blocked_and_unknown_students_stay_hidden(live):
    world, consumer, send = live
    blocker = world.student("peer")
    world.db.user_blocks.insert_one(
        {"user_id": blocker, "blocked_kind": "app", "blocked_id": consumer["_id"]}
    )
    answers = [send("peer"), send("nobody")]
    assert [a.status_code for a in answers] == [202, 202]
    assert [a.json()["status"] for a in answers] == ["accepted", "accepted"]


def test_an_app_cannot_list_who_refuses(live, monkeypatch):
    world, _, send = live
    monkeypatch.setattr(app_notifications, "REFUSED_LIMIT", 2)
    world.student("off", app_messages=False)
    world.student("on")
    accepted = uuid4()
    assert send("on", accepted).status_code == 202
    assert [send("off").status_code for _ in range(2)] == [409, 409]
    # From here every answer is the same, whoever is named.
    for name in ("off", "on", "nobody"):
        answer = send(name)
        assert (answer.status_code, answer.json()["code"]) == (429, "rate_limited")
        assert answer.json()["retry_after"] == 3600
    assert send("on", accepted).status_code == 202  # a replay is not a new message


def test_a_sent_message_is_replayed_after_the_student_refuses(live):
    world, _, send = live
    world.student("peer")
    key = uuid4()
    first = send("peer", key)
    world.db.user.update_one({"nickname": "peer"}, {"$set": {"app_messages": False}})
    assert send("peer", key).json() == first.json()


def test_owner_notices_use_the_same_refusal(live, monkeypatch):
    world, consumer, _ = live
    world.student("peer", app_messages=False)
    world.db.web_app_notice_templates.update_many({}, {"$set": {"owner": world.sender}})
    monkeypatch.setattr(
        app_notifications,
        "bearer",
        lambda state, request: {**consumer, "owner": world.sender},
    )
    template = world.db.web_app_notice_templates.find_one()["_id"]

    def notice(key):
        return world.client.post(
            "/api/app-notifications/send",
            json={
                "template_id": template,
                "recipient": "peer",
                "values": {"time": "noon"},
                "idempotency_key": str(key),
            },
        )

    refused = notice(uuid4())
    assert (refused.status_code, refused.json()["code"]) == (409, "recipient_refused")
    assert world.db.web_app_notice_requests.count_documents({}) == 0
    world.db.user.update_one({"nickname": "peer"}, {"$unset": {"app_messages": ""}})
    key = uuid4()
    assert notice(key).json() == {"status": "accepted"}
    assert world.db.web_delivery_outbox.count_documents({"kind": "app_notice"}) == 1
    world.db.user.update_one({"nickname": "peer"}, {"$set": {"app_messages": False}})
    assert notice(key).json() == {"status": "accepted"}


def test_the_preference_endpoint_reads_the_older_off(client, monkeypatch):
    monkeypatch.setattr(app.state, "redis", Mock(), raising=False)
    client.post("/api/login", json=signed(True))
    path = "/api/app-notifications/preference"
    db = app.state.db
    assert client.get(path).json() == {"app_messages": True}
    db.user.update_one({}, {"$set": {"app_invites_opt_in": False}})
    assert client.get(path).json() == {"app_messages": False}
    assert client.patch(path, json={"app_messages": True}).json() == {
        "app_messages": True
    }
    assert client.get(path).json() == {"app_messages": True}
    # The previous release reads the older field: it must know a new "off" at once.
    db.user.update_one({}, {"$set": {"app_invites_opt_in": True}})
    client.patch(path, json={"app_messages": False})
    assert db.user.find_one()["app_invites_opt_in"] is False
    client.patch(path, json={"app_messages": True})
    assert db.user.find_one()["app_invites_opt_in"] is False
    for bad in ({"app_messages": "yes"}, {"app_invites_opt_in": True}, {}):
        assert client.patch(path, json=bad).status_code == 422


def test_preference_migration_records_only_real_choices():
    db = mongomock.MongoClient(tz_aware=True).test
    at = now()
    people = {name: ObjectId() for name in ("off", "on", "never", "newer")}
    db.user.insert_many(
        [
            {"_id": people["off"], "app_invites_opt_in": False},
            {"_id": people["on"], "app_invites_opt_in": True},
            {"_id": people["never"]},
            {"_id": people["newer"], "app_invites_opt_in": False, "app_messages": True},
        ]
    )
    db.web_profiles.insert_many(
        [
            {"_id": people["on"], "face_reference": "x", "face_room_at": at},
            {"_id": people["never"], "face_reference": "x"},
            {"_id": people["off"], "face_reference": "x", "face_room_choice": "off"},
        ]
    )
    expected = {"messages_off": 1, "terminals_on": 1, "terminals_unknown_stay_off": 1}
    before = list(db.user.find()) + list(db.web_profiles.find())
    assert plan(db) == expected
    assert list(db.user.find()) + list(db.web_profiles.find()) == before
    assert apply(db) == {"messages_off": 1, "terminals_on": 1}
    messages = {u["_id"]: u.get("app_messages") for u in db.user.find()}
    assert messages == {
        people["off"]: False,
        people["on"]: None,
        people["never"]: None,
        people["newer"]: True,
    }
    assert db.user.find_one({"_id": people["off"]})["app_invites_opt_in"] is False
    profile = db.web_profiles.find_one({"_id": people["on"]})
    assert (profile["face_room_choice"], profile["face_room_choice_at"]) == (
        "on",
        profile["face_room_at"],
    )
    unknown = db.web_profiles.find_one({"_id": people["never"]})
    assert not {"face_room_at", "face_room_choice"} & set(unknown)
    assert apply(db) == {"messages_off": 0, "terminals_on": 0}
    assert plan(db) == {**expected, "messages_off": 0, "terminals_on": 0}
