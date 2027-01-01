"""A face at a 21ID screen takes a tap in Telegram, and is never a fresh sign-in."""

from datetime import timedelta

import pytest
from fastapi import Response

from web21 import face, face_engine, onboarding, sessions
from web21.main import app

from .proofs import set_proof
from .test_api import client  # noqa: F401
from .test_lasting_signin import browser_request
from .test_login import signed
from .test_terminals import world  # noqa: F401


@pytest.fixture
def screen(world, monkeypatch):  # noqa: F811
    _, screen = world.ready()
    app.state.settings.face_enabled = True
    world.camera = world.client.post(f"/api/admin/terminals/{screen.id}/cameras").json()
    world.db.web_profiles.update_one(
        {"_id": world.me}, {"$set": {"face_reference": "x"}}, upsert=True
    )
    monkeypatch.setattr(face, "available", lambda settings: True)
    monkeypatch.setattr(
        face, "_prompt_reached", lambda *args: (None, {"face": "ok", "failed": False})
    )
    monkeypatch.setattr(face, "_claim_frames", lambda *args: [])
    monkeypatch.setattr(face, "_search", lambda *args, **kwargs: {"_id": world.me})
    monkeypatch.setattr(face_engine, "inspect", lambda *args, **kwargs: [1.0, 0.0])
    world.outcome = "pending"
    world.asked = []

    def send(state, user, action, holder, method="push", *, ip="", device=""):
        row = {"_id": "a" * 32, "subject": user["_id"], "action": action}
        state.db.web_confirmations.insert_one({**row, "holder": holder})
        world.asked.append((action, holder, device))
        return {"id": row["_id"], "number": 42}

    monkeypatch.setattr(face.approvals, "available", lambda *args: True)
    monkeypatch.setattr(face.approvals, "send", send)
    monkeypatch.setattr(face.approvals, "check", lambda *args: world.outcome)
    return screen


def show_face(world, screen):  # noqa: F811
    screen.view()
    screen.view("21id.signin.face")
    headers = {
        "Authorization": f"Bearer {world.camera['token']}",
        "Content-Type": "image/jpeg",
    }
    for n in range(6):
        answer = screen.http.post(
            "/api/terminal/frame", headers=headers, content=b"\xff\xd8" + bytes([n])
        ).json()
    return answer


def test_a_face_alone_gives_no_session_until_telegram_approves(world, screen):  # noqa: F811
    assert show_face(world, screen) == {"status": "done"}
    waiting = screen.view()
    assert waiting["session"] is None and "42" in str(waiting["view"])
    action, holder, device = world.asked[0]
    assert (action, holder) == ("face_signin", "screen:" + screen.id)
    assert device.startswith("21ID screen: ")
    world.outcome = "approved"
    assert screen.view()["session"]["nickname"] == "student"


def test_a_refused_approval_gives_no_session(world, screen):  # noqa: F811
    show_face(world, screen)
    world.outcome = "failed"
    assert screen.view()["session"] is None
    world.outcome = "approved"
    assert screen.view()["session"] is None


def test_an_approval_asked_at_another_screen_is_refused(world, screen):  # noqa: F811
    show_face(world, screen)
    world.outcome = "approved"
    other = {"_id": "another-screen"}
    assert face.terminal_approval(app.state, other, "a" * 32) == ("expired", None)


def test_the_setting_lets_a_face_alone_sign_in_and_takes_it_back(world, screen):  # noqa: F811
    for allowed in (True, False):
        set_proof(world.db)
        answer = world.client.put(
            "/api/admin/security", json={"screen_face_alone": allowed}
        )
        assert answer.status_code == 204, answer.text
        screen.view("21id.signout")
        show_face(world, screen)
        assert bool(screen.view()["session"]) is allowed


def test_only_an_administrator_with_a_fresh_proof_changes_the_setting(world, screen):  # noqa: F811
    body = {"screen_face_alone": True}
    set_proof(world.db, timedelta(minutes=6), trusted=True)
    refused = world.client.put("/api/admin/security", json=body)
    assert (refused.status_code, refused.json()["action"]) == (428, "special_access")
    app.state.settings.global_admin_ids = ""
    set_proof(world.db)
    assert world.client.put("/api/admin/security", json=body).status_code == 403
    assert not face.screen_face_alone(world.db)


@pytest.mark.parametrize("credential", ["face:1", "id_card:1"])
def test_a_weak_sign_in_is_no_fresh_sign_in_for_apps_or_the_cli(
    client,  # noqa: F811
    monkeypatch,
    credential,
):
    db = app.state.db
    user = db.user.find_one()
    uid = str(user["_id"])
    sessions.attach(browser_request(), Response(), user, credential, None)
    row = db.web_devices.find_one()
    assert uid not in row.get("signed_at", {})
    db.web_devices.delete_many({})
    assert client.post("/api/login", json=signed(True)).is_success
    db.web_devices.update_one(
        {}, {"$set": {f"members.{uid}": "passkey:1"}, "$unset": {"signed_at": ""}}
    )
    monkeypatch.setattr(onboarding, "login_info", lambda *args: None)
    monkeypatch.setattr(sessions, "active_member", lambda *args: True)
    client.cookies.set("__Host-21id_portal", "p")
    assert client.post("/api/handoff", json={"challenge": "c"}).is_success
    assert "auth_time" not in db.web_handoffs.find_one({"challenge": "c"})
