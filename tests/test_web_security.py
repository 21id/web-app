"""Sessions, sign-in budgets, client addresses and the security audit trail."""

import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from web21 import onboarding, security_events, sessions
from web21.client_ip import client_ip
from web21.main import app

from .proofs import set_proof
from .test_api import client  # noqa: F401  (fixture)
from .test_directory import MemoryRedis
from .test_login import signed


class CountingRedis(MemoryRedis):
    def get(self, key):
        value = self.values.get(key)
        return value[0] if value and value[1] > self.clock else None

    def eval(self, script, keys, key, window):
        value, expires = self.values.get(key, (0, self.clock))
        if expires <= self.clock:
            value, expires = 0, self.clock + window
        self.values[key] = (value + 1, expires)
        return value + 1


def browser(agent="Mozilla/5.0 (Windows NT 10.0) Firefox/140.0"):
    return TestClient(
        app, base_url="https://test", headers={"X-21ID": "1", "User-Agent": agent}
    )


def email_or_login(nickname):
    """Another browser, signed in as another student of the demo."""
    who = browser()
    row = who.post("/api/email/start", json={"nickname": nickname}).json()
    body = {"id": row["id"], "code": row["demo_code"]}
    assert who.post("/api/email/verify", json=body).is_success
    return who


def request(peer, forwarded=""):
    return SimpleNamespace(
        client=SimpleNamespace(host=peer),
        headers={"x-forwarded-for": forwarded} if forwarded else {},
    )


def test_client_ip_separates_visitors_and_ignores_spoofing():
    assert client_ip(request("172.18.0.3", "203.0.113.5")) == "203.0.113.5"
    assert client_ip(request("172.18.0.3", "198.51.100.7")) == "198.51.100.7"
    # A visitor-supplied first hop is never preferred over what our proxy saw.
    assert client_ip(request("10.0.0.2", "1.2.3.4, 203.0.113.5")) == "203.0.113.5"
    assert client_ip(request("203.0.113.9", "1.2.3.4")) == "203.0.113.9"
    assert client_ip(request("10.0.0.2", "garbage")) == "10.0.0.2"


def test_sign_in_is_recorded_without_secrets_or_notice(client):  # noqa: F811
    db = app.state.db
    first = browser()
    assert first.post("/api/login", json=signed(True)).is_success
    cookie = first.cookies["__Host-21id"]
    event = db.security_events.find_one({"action": "auth.signin"})
    assert event["subject_id"] == db.user.find_one()["_id"]
    assert event["ip"] and event["device_id"]
    assert event["meta"] == {"new_device": True}
    assert cookie not in str(event)
    assert signed(True)["init_data"][-64:] not in str(event)
    # The cookie, not the browser name, makes a browser known.
    again = signed(True, stamp=int(time.time()) - 5)
    assert first.post("/api/login", json=again).is_success
    same_name = browser()
    later = signed(True, stamp=int(time.time()) - 10)
    assert same_name.post("/api/login", json=later).is_success
    events = db.security_events.find({"action": "auth.signin"})
    assert [e["meta"]["new_device"] for e in events] == [True, False, True]
    assert db.web_delivery_outbox.count_documents({}) == 0
    assert first.cookies["__Host-21device"] not in str(
        list(db.web_known_browsers.find())
    )


def test_the_bot_mini_app_sign_in_sends_no_notice(client):  # noqa: F811
    db = app.state.db
    telegram = browser()
    assert telegram.post("/api/login", json=signed(True)).is_success
    assert db.web_delivery_outbox.count_documents({}) == 0
    # Still recorded as a sign-in from a new device, and the device stays known.
    assert db.security_events.find_one({"action": "auth.signin"})["meta"] == {
        "new_device": True
    }
    later = signed(True, stamp=int(time.time()) - 10)
    assert telegram.post("/api/login", json=later).is_success
    assert db.web_delivery_outbox.count_documents({}) == 0


def test_event_meta_drops_private_values(client):  # noqa: F811
    db = app.state.db
    security_events.write(
        db,
        action="test.event",
        meta={
            "access_token": "t",
            "otp_code": "123456",
            "phone": "+998",
            "message_text": "hi",
            "face_embedding": [1.0],
            "nested": {"secret": "x"},
            "error_code": "expired",
            "new_device": True,
        },
    )
    assert db.security_events.find_one({"action": "test.event"})["meta"] == {
        "error_code": "expired",
        "new_device": True,
    }


def test_destructive_actions_need_a_recent_sign_in(client, monkeypatch):  # noqa: F811
    user = {"_id": app.state.db.user.find_one()["_id"]}
    uid = str(user["_id"])
    device = {"_id": "d", "confirmed_at": {uid: sessions.now()}}
    request = SimpleNamespace(
        method="GET", scope={}, app=SimpleNamespace(state=app.state)
    )
    monkeypatch.setattr(sessions, "current", lambda r: (device, {}, user))
    assert sessions.require_recent(request) == user
    device["confirmed_at"][uid] -= timedelta(minutes=6)
    for stale in (device, {"_id": "d"}):
        monkeypatch.setattr(sessions, "current", lambda r, d=stale: (d, {}, user))
        with pytest.raises(HTTPException) as error:
            sessions.require_recent(request)
        assert error.value.status_code == 428
        assert error.value.detail["code"] == "recent_sign_in_required"


def test_idle_session_is_signed_out(client):  # noqa: F811
    client.post("/api/login", json=signed(True))
    assert client.get("/api/me").is_success
    app.state.db.web_devices.update_one(
        {}, {"$set": {"last_seen": sessions.now() - sessions.IDLE}}
    )
    assert client.get("/api/me").status_code == 401


def test_kill_switch_ends_face_sessions(client):  # noqa: F811
    db = app.state.db
    client.post("/api/login", json=signed(True))
    subject = db.user.find_one()["_id"]
    db.web_profiles.insert_one(
        {"_id": subject, "face_reference": "encrypted", "face_generation": 1}
    )
    db.web_devices.update_one({}, {"$set": {f"members.{subject}": "face:1"}})
    app.state.settings.face_enabled = True
    assert client.get("/api/me").json()["devices"]
    app.state.settings.face_enabled = False
    assert client.get("/api/me").status_code == 401
    assert db.web_devices.count_documents({}) == 0


def test_end_all_sessions(client):  # noqa: F811
    client.post("/api/login", json=signed(True))
    other = browser()
    other.post("/api/login", json=signed(True))
    assert client.post("/api/me/sessions/end").json() == {
        "ok": True,
        "signed_out": True,
    }
    assert client.get("/api/me").status_code == 401
    assert other.get("/api/me").status_code == 401
    assert app.state.db.security_events.find_one({"action": "auth.sessions.end_all"})


def test_history_is_own_and_hides_other_peoples_address(client):  # noqa: F811
    db = app.state.db
    client.post("/api/login", json=signed(True))
    subject = db.user.find_one()["_id"]
    db.security_events.insert_many(
        [
            {
                "_id": "by-admin",
                "at": sessions.now(),
                "action": "admin.student.sync",
                "actor_id": "someone-else",
                "subject_id": subject,
                "ip": "203.0.113.1",
            },
            {"_id": "foreign", "at": sessions.now(), "action": "auth.signin"},
        ]
    )
    items = client.get("/api/me/security-events").json()["items"]
    assert {i["action"] for i in items} == {"admin.student.sync", "auth.signin"}
    assert next(i for i in items if i["id"] == "by-admin")["ip"] is None
    assert "foreign" not in {i["id"] for i in items}
    assert client.get("/api/me/security-events?after=x").status_code == 422


def mail(client, monkeypatch):  # noqa: F811
    cfg = app.state.settings
    cfg.smtp_host = cfg.smtp_sender = cfg.smtp_login = cfg.smtp_password = "test"
    cfg.otp_key = "a" * 32
    redis = CountingRedis()
    monkeypatch.setattr(app.state, "redis", redis, raising=False)
    monkeypatch.setattr(app.state, "otp_secret", cfg.otp_key.encode(), raising=False)
    monkeypatch.setattr(app.state, "synthetic_demo", False, raising=False)
    sent = []
    monkeypatch.setattr(onboarding, "send_email", lambda *a: sent.append(a[2]))
    return redis, sent


def visitor(address):
    other = browser()
    other.headers["X-Forwarded-For"] = address
    return other


def proxied(monkeypatch):
    # TestClient's peer is not an address; treat every request as coming via a proxy.
    monkeypatch.setattr(
        onboarding, "client_ip", lambda r: r.headers.get("x-forwarded-for", "")
    )


def test_stranger_cannot_lock_the_owner_out_of_email(client, monkeypatch):  # noqa: F811
    redis, sent = mail(client, monkeypatch)
    proxied(monkeypatch)
    stranger, owner = visitor("203.0.113.1"), visitor("198.51.100.2")

    def start(who):
        redis.clock += 61
        return who.post("/api/email/start", json={"nickname": "student"})

    for _ in range(onboarding.SENDS_PER_SOURCE):
        row = start(stranger).json()
        for _ in range(5):
            code = f"{(int(sent[-1]) + 1) % 1000000:06d}"
            stranger.post("/api/email/verify", json={**row, "code": code})
    assert start(stranger).status_code == 429
    row = start(owner).json()
    done = owner.post("/api/email/verify", json={**row, "code": sent[-1]})
    assert done.json() == {"status": "ready"}


def test_unknown_ids_do_not_spend_the_shared_address(client, monkeypatch):  # noqa: F811
    redis, sent = mail(client, monkeypatch)
    proxied(monkeypatch)
    who = visitor("203.0.113.1")
    bogus = {"id": "0" * 36, "code": "000000"}
    for _ in range(onboarding.FAILURES_PER_SOURCE + 1):
        redis.clock += 2
        assert who.post("/api/email/verify", json=bogus).status_code == 400
    assert who.post("/api/email/verify", json=bogus).status_code == 429
    assert who.post("/api/email/start", json={"nickname": "student"}).is_success


def test_shared_address_failures_do_not_reject_a_correct_code(client, monkeypatch):  # noqa: F811
    redis, sent = mail(client, monkeypatch)
    proxied(monkeypatch)
    who, attacker = visitor("203.0.113.1"), visitor("203.0.113.1")

    def start(client, nickname):
        redis.clock += 61
        return client.post("/api/email/start", json={"nickname": nickname})

    row = start(who, "student").json()
    code = sent[-1]
    for _ in range(onboarding.FAILURES_PER_SOURCE // 5):
        other = start(attacker, "peer").json()
        for _ in range(5):
            wrong = f"{(int(sent[-1]) + 1) % 1000000:06d}"
            attacker.post("/api/email/verify", json={**other, "code": wrong})
    assert start(attacker, "peer").status_code == 429
    done = who.post("/api/email/verify", json={**row, "code": code})
    assert done.json() == {"status": "ready"}


def test_budget_expires(client, monkeypatch):  # noqa: F811
    redis, _ = mail(client, monkeypatch)
    onboarding.spend_budget(app.state, "k", window=10)
    with pytest.raises(HTTPException):
        onboarding.check_budget(app.state, "k", 1)
    redis.clock += 11
    onboarding.check_budget(app.state, "k", 1)


def test_telegram_link_needs_a_recent_sign_in_and_warns_by_email(client, monkeypatch):  # noqa: F811
    mail(client, monkeypatch)
    warned = []
    monkeypatch.setattr(onboarding, "deliver", lambda *a: warned.append(a[1]))
    db = app.state.db
    client.post("/api/login", json=signed(True))
    db.user.update_one({}, {"$unset": {"telegram_id": ""}})
    db.web_devices.update_one(
        {}, {"$set": {f"members.{db.user.find_one()['_id']}": "email"}}
    )
    set_proof(db, timedelta(minutes=6))
    stale = client.post("/api/telegram-link")
    assert (stale.status_code, stale.json()["code"]) == (428, "recent_sign_in_required")
    assert not warned and not db.web_links.count_documents({})
    set_proof(db)
    assert client.post("/api/telegram-link").is_success
    assert warned == ["student"]


def test_failed_end_all_keeps_the_session(client, monkeypatch):  # noqa: F811
    client.post("/api/login", json=signed(True))
    broken = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(503)),
        base_url="https://hydra",
    )
    monkeypatch.setattr(app.state, "hydra", broken)
    failed = client.post("/api/me/sessions/end")
    assert (failed.status_code, failed.json()["code"]) == (502, "sessions_not_ended")
    assert app.state.db.web_devices.count_documents({}) == 1
    event = {"action": "auth.sessions.end_all", "outcome": "failed"}
    assert app.state.db.security_events.find_one(event)


def test_proxy_config_closes_bridges_and_needs_no_eval():
    conf = (Path(__file__).parents[1] / "nginx.conf").read_text()
    assert "unsafe-eval" not in conf
    assert "same-origin-allow-popups" in conf
    assert "location ^~ /auth/hardware/ {\n        return 404;" in conf
    assert "location ^~ /auth/hardware/reader/ {\n        proxy_pass" in conf


def test_qr_tells_used_from_expired(client):  # noqa: F811
    from hashlib import sha256

    db = app.state.db
    client.post("/api/login", json=signed(True))
    token = "q" * 43
    db.auth_qr.insert_one(
        {
            "scan": sha256(token.encode()).hexdigest(),
            "state": "approved",
            "expires_at": sessions.now() + timedelta(minutes=1),
        }
    )
    used = client.post("/api/qr/preview", json={"token": token})
    assert (used.status_code, used.json()["code"]) == (409, "qr_used")
    db.auth_qr.delete_many({})
    gone = client.post("/api/qr/preview", json={"token": token})
    assert (gone.status_code, gone.json()["code"]) == (410, "qr_expired")


def test_handoff_carries_the_real_sign_in_time(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(onboarding, "login_info", lambda *args: None)
    db = app.state.db
    client.post("/api/login", json=signed(True))
    uid = db.user.find_one()["_id"]
    old = sessions.now() - timedelta(days=2)
    db.web_devices.update_one({}, {"$set": {f"signed_at.{uid}": old}})
    signed_in = db.web_devices.find_one()["signed_at"][str(uid)]
    assert client.post("/api/handoff", json={"challenge": "one"}).is_success
    assert db.web_handoffs.find_one({"challenge": "one"})["auth_time"] == signed_in
    # A proof of another account's sign-in says nothing about this one.
    db.web_devices.update_one({}, {"$unset": {"signed_at": ""}})
    assert client.post("/api/handoff", json={"challenge": "two"}).is_success
    assert "auth_time" not in db.web_handoffs.find_one({"challenge": "two"})
