"""Signing out, confirming the same account and email codes, with linked accounts."""

import time
from datetime import timedelta

import pytest
from bson import ObjectId

from web21 import hardware, onboarding, sessions
from web21.main import app

from .test_api import client as client
from .test_api import demo as demo
from .test_login import signed
from .test_web_security import browser, mail, proxied, visitor


def email_sign_in(who, nickname):
    row = who.post("/api/email/start", json={"nickname": nickname}).json()
    body = {"id": row["id"], "code": row["demo_code"]}
    assert who.post("/api/email/verify", json=body).json() == {"status": "ready"}


@pytest.fixture
def linked(demo):
    """A browser with `peer` signed in beside the active `student`."""
    db = app.state.db
    db.user.insert_one(
        {
            "_id": ObjectId(),
            "is_verified": True,
            "nickname": "peer",
            "telegram_id": 456,
            "campus": {"short_name": "TAS"},
        }
    )
    email_sign_in(demo, "peer")
    email_sign_in(demo, "student")
    assert [a["nickname"] for a in demo.get("/api/me").json()["accounts"]]
    return demo


def account(nickname):
    return app.state.db.user.find_one({"nickname": nickname})


def stale():
    app.state.db.web_devices.update_many(
        {}, {"$set": {"face_reauth.at": sessions.now() - timedelta(minutes=6)}}
    )


def test_ending_all_sessions_signs_the_browser_out_of_linked_accounts(linked):
    db = app.state.db
    other = browser()
    email_sign_in(other, "student")
    peer_only = browser()
    email_sign_in(peer_only, "peer")
    answer = linked.post("/api/me/sessions/end")
    assert answer.json() == {"ok": True, "signed_out": True}
    assert "__Host-21id" not in linked.cookies
    assert linked.get("/api/me").status_code == 401
    assert other.get("/api/me").status_code == 401
    # Somebody else's own browser is not ours to sign out.
    assert peer_only.get("/api/me").json()["nickname"] == "peer"
    assert db.web_devices.count_documents({}) == 1


def test_sessions_are_kept_when_hydra_fails(linked, monkeypatch):
    import httpx

    broken = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(503)),
        base_url="https://hydra",
    )
    monkeypatch.setattr(app.state, "hydra", broken)
    assert linked.post("/api/me/sessions/end").status_code == 502
    assert len(linked.get("/api/me").json()["accounts"]) == 2


def test_revoking_this_device_signs_out_every_account(linked):
    me = linked.get("/api/me").json()
    current = next(d["id"] for d in me["devices"] if d["current"])
    assert linked.delete(f"/api/devices/{current}").json() == {"signed_out": True}
    assert linked.get("/api/me").status_code == 401
    assert app.state.db.web_devices.count_documents({}) == 0


def test_revoking_another_device_removes_only_this_account(linked):
    shared = browser()
    email_sign_in(shared, "peer")
    email_sign_in(shared, "student")
    device = next(
        d for d in linked.get("/api/me").json()["devices"] if not d["current"]
    )
    answer = linked.delete(f"/api/devices/{device['id']}")
    assert answer.json() == {"signed_out": False}
    assert linked.get("/api/me").json()["nickname"] == "student"
    assert [a["nickname"] for a in shared.get("/api/me").json()["accounts"]] == ["peer"]


def test_another_students_device_cannot_be_revoked(linked):
    stranger = browser()
    app.state.db.user.insert_one(
        {
            "_id": ObjectId(),
            "is_verified": True,
            "nickname": "stranger",
            "campus": {"short_name": "TAS"},
        }
    )
    email_sign_in(stranger, "stranger")
    device = stranger.get("/api/me").json()["devices"][0]["id"]
    linked.delete(f"/api/devices/{device}")
    assert stranger.get("/api/me").is_success


def test_logout_forgets_the_browser_and_works_twice(linked):
    assert linked.post("/api/logout").json() == {"signed_out": True}
    assert linked.get("/api/me").status_code == 401
    assert app.state.db.web_devices.count_documents({}) == 0
    assert linked.post("/api/logout").json() == {"signed_out": True}
    assert linked.post("/api/logout", headers={"X-21ID": ""}).status_code == 403


def test_reauthentication_keeps_every_account_and_the_active_one(linked):
    stale()
    # Linking Telegram takes a recent sign-in.
    app.state.db.user.update_one(
        {"nickname": "student"}, {"$unset": {"telegram_id": ""}}
    )
    refused = linked.post("/api/telegram-link")
    assert (refused.status_code, refused.json()["code"]) == (
        428,
        "recent_sign_in_required",
    )
    offered = linked.get("/api/me/reauth").json()
    assert offered == {"methods": ["email"], "valid_until": None}
    before = linked.cookies["__Host-21id"]
    row = linked.post("/api/me/reauth/email/start").json()
    done = linked.post(
        "/api/me/reauth/email/verify", json={"id": row["id"], "code": row["demo_code"]}
    )
    assert done.is_success and done.json()["valid_until"]
    assert linked.cookies["__Host-21id"] != before
    me = linked.get("/api/me").json()
    assert me["nickname"] == "student" and len(me["accounts"]) == 2
    assert linked.post("/api/telegram-link").is_success
    assert app.state.db.security_events.find_one({"action": "auth.reauth"})


def test_reauthentication_code_works_once_and_only_for_its_purpose(linked):
    row = linked.post("/api/me/reauth/email/start").json()
    body = {"id": row["id"], "code": row["demo_code"]}
    # It is not a sign-in code.
    assert linked.post("/api/email/verify", json=body).status_code == 400
    assert linked.post("/api/me/reauth/email/verify", json=body).is_success
    replay = linked.post("/api/me/reauth/email/verify", json=body)
    assert replay.status_code == 400
    # And a sign-in code does not confirm an account.
    start = linked.post("/api/email/start", json={"nickname": "student"}).json()
    crossed = {"id": start["id"], "code": start["demo_code"]}
    assert linked.post("/api/me/reauth/email/verify", json=crossed).status_code == 400


def test_a_code_of_another_account_or_browser_confirms_nothing(linked):
    row = linked.post("/api/me/reauth/email/start").json()
    body = {"id": row["id"], "code": row["demo_code"]}
    other = browser()
    email_sign_in(other, "student")
    assert other.post("/api/me/reauth/email/verify", json=body).status_code == 400
    # The student switched accounts after asking for the code.
    assert linked.post(f"/api/accounts/{account('peer')['_id']}/main").is_success
    stale()
    wrong = linked.post("/api/me/reauth/email/verify", json=body)
    assert (wrong.status_code, wrong.json()["code"]) == (403, "reauth_wrong_account")
    assert linked.get("/api/me/reauth").json()["valid_until"] is None


def test_telegram_confirms_only_the_active_account(linked):
    stale()
    assert linked.get("/api/me/reauth").json()["methods"] == ["email", "telegram"]
    # Launch data is single-use and short-lived, so it is not a new proof.
    assert (
        linked.post("/api/me/reauth/telegram", json=signed(mini=True)).status_code
        == 422
    )
    assert linked.post(f"/api/accounts/{account('peer')['_id']}/main").is_success
    wrong = linked.post("/api/me/reauth/telegram", json=signed())
    assert (wrong.status_code, wrong.json()["code"]) == (403, "reauth_wrong_account")
    assert len(linked.get("/api/me").json()["accounts"]) == 2
    assert linked.post(f"/api/accounts/{account('student')['_id']}/main").is_success
    fresh = signed(stamp=int(time.time()) - 5)
    assert linked.post("/api/me/reauth/telegram", json=fresh).is_success
    replay = linked.post("/api/me/reauth/telegram", json=fresh)
    assert replay.status_code == 401


def test_a_passkey_confirms_only_the_active_account(linked, monkeypatch):
    stale()
    db = app.state.db
    owner = {"id": str(account("peer")["_id"])}
    db.auth_passkeys.insert_one(
        {"_id": "k", "subject": str(account("student")["_id"]), "revoked_at": None}
    )
    assert "passkey" in linked.get("/api/me/reauth").json()["methods"]

    def call(state, path, **fields):
        if path == "passkey/login/options":
            return {"ceremony": "c" * 43, "publicKey": {}}
        if path == "passkey/login/verify":
            return {"proof": "p", "subject": owner["id"]}
        assert path == "proof/consume"
        return {"method": "passkey", "id": "k", "subject": owner["id"]}

    monkeypatch.setattr(hardware, "call", call)
    body = {"ceremony": "c" * 43, "credential": {}}
    assert linked.post("/api/me/reauth/passkey/verify", json=body).status_code == 410
    options = linked.post("/api/me/reauth/passkey/options")
    assert set(options.json()) == {"ceremony", "publicKey"}
    wrong = linked.post("/api/me/reauth/passkey/verify", json=body)
    assert (wrong.status_code, wrong.json()["code"]) == (403, "reauth_wrong_account")
    owner["id"] = str(account("student")["_id"])
    linked.post("/api/me/reauth/passkey/options")
    assert linked.post("/api/me/reauth/passkey/verify", json=body).is_success
    me = linked.get("/api/me").json()
    assert me["nickname"] == "student" and len(me["accounts"]) == 2


def test_wrong_email_codes_say_how_many_tries_are_left(demo):
    start = demo.post("/api/email/start", json={"nickname": "nobody"}).json()
    wrong = f"{(int(start['demo_code']) + 1) % 1000000:06d}"
    left = []
    for _ in range(5):
        answer = demo.post("/api/email/verify", json={"id": start["id"], "code": wrong})
        assert (answer.status_code, answer.json()["code"]) == (
            400,
            "email_code_invalid",
        )
        left.append(answer.json()["attempts_left"])
    assert left == [4, 3, 2, 1, 0]
    spent = demo.post(
        "/api/email/verify", json={"id": start["id"], "code": start["demo_code"]}
    )
    assert (spent.status_code, spent.json()["code"]) == (410, "email_code_expired")


def test_a_busy_address_does_not_lock_the_nickname(client, monkeypatch):
    redis, sent = mail(client, monkeypatch)
    proxied(monkeypatch)
    who = visitor("203.0.113.1")
    assert who.post("/api/email/start", json={"nickname": "peer"}).is_success
    busy = who.post("/api/email/start", json={"nickname": "student"})
    assert busy.status_code == 429
    assert (busy.json()["code"], busy.json()["retry_after"]) == ("rate_limited", 3)
    redis.clock += 4
    assert who.post("/api/email/start", json={"nickname": "student"}).is_success


def test_a_campus_address_serves_many_students(client, monkeypatch):
    mail(client, monkeypatch)
    proxied(monkeypatch)
    settings = app.state.settings
    settings.campus_networks = "198.51.100.0/24"
    settings.campus_ip_multiplier = 3
    names = ("alpha", "bravo", "carol")
    campus, home = visitor("198.51.100.4"), visitor("203.0.113.1")
    for name in names:
        assert campus.post("/api/email/start", json={"nickname": name}).is_success
    assert (
        campus.post("/api/email/start", json={"nickname": "delta"}).status_code == 429
    )
    # One student is limited as strictly as anywhere else.
    assert (
        campus.post("/api/email/start", json={"nickname": "alpha"}).status_code == 429
    )
    assert home.post("/api/email/start", json={"nickname": "echo"}).is_success
    assert home.post("/api/email/start", json={"nickname": "golf"}).status_code == 429
    assert onboarding.SENDS_PER_SOURCE == 10


def test_the_portal_is_not_one_of_its_own_connected_apps(linked):
    db = app.state.db
    app.state.settings.portal_client_id = "21id-portal"
    subject = str(account("student")["_id"])
    for client_id in ("21id-portal", "calendar"):
        db.audit.insert_one(
            {
                "event": "consent.granted",
                "user_id": subject,
                "client_id": client_id,
                "client_name": client_id,
                "scopes": ["openid"],
                "at": sessions.now(),
            }
        )
    listed = linked.get("/api/me").json()["signed_in"]
    assert [row["client_id"] for row in listed] == ["calendar"]


def test_only_a_terminal_may_ask_about_a_named_student(demo):
    client = demo
    db = app.state.db
    device = "t" * 40
    app.state.settings.room_identity_token = device
    db.web_profiles.insert_one(
        {
            "_id": account("student")["_id"],
            "face_reference": "encrypted",
            "face_room_at": sessions.now(),
        }
    )
    url = "/api/room-identity/resolve"
    body = {"nickname": "student", "purpose": "face"}
    # A terminal is no browser: it sends its token and no portal header.
    terminal = browser()
    del terminal.headers["X-21ID"]
    allowed = terminal.post(
        url, json=body, headers={"Authorization": f"Bearer {device}"}
    )
    assert allowed.json()["nickname"] == "student"
    # A signed-in student, a wrong token and no token are all refused.
    client.post("/api/login", json=signed(True))
    assert client.post(url, json=body).status_code == 401
    for headers in ({}, {"Authorization": "Bearer " + "x" * 40}):
        assert terminal.post(url, json=body, headers=headers).status_code == 401
    # Nothing else on the path was opened.
    for method in ("PUT", "PATCH", "DELETE"):
        closed = terminal.request(
            method, url, json=body, headers={"Authorization": f"Bearer {device}"}
        )
        assert closed.status_code == 403
    assert terminal.post(url + "/x", json=body).status_code == 403


def test_only_the_owner_sees_whether_the_public_profile_is_on(client):
    db = app.state.db
    assert client.get("/api/me").status_code == 401
    client.post("/api/login", json=signed(True))
    off = client.get("/api/me").json()["public_profile"]
    assert off == {"enabled": False, "url": None}
    db.web_public_profiles.insert_one(
        {"_id": account("student")["_id"], "enabled": True}
    )
    on = client.get("/api/me").json()["public_profile"]
    assert on["enabled"] and on["url"].endswith("/student")
    # Another account reads its own state, not this one.
    db.user.insert_one(
        {
            "_id": ObjectId(),
            "is_verified": True,
            "nickname": "peer",
            "telegram_id": 456,
            "campus": {"short_name": "TAS"},
        }
    )
    db.web_devices.update_one({}, {"$set": {f"members.{account('peer')['_id']}": 456}})
    client.post(f"/api/accounts/{account('peer')['_id']}/main")
    assert client.get("/api/me").json()["public_profile"]["enabled"] is False
