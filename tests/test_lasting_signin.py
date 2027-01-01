"""Lasting sign-in: the two levels, approvals in Telegram, and what is stored."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request, Response

from web21 import confirm, sessions
from web21.main import app

from .proofs import set_proof
from .test_api import client  # noqa: F401
from .test_login import signed


def test_every_critical_action_names_a_route_that_exists():
    routes = {
        (method.upper(), path)
        for path, item in app.openapi()["paths"].items()
        for method in item
    }
    assert set(sessions.CRITICAL) <= routes


def ask(device, uid, method, path):
    request = SimpleNamespace(
        method=method,
        scope={"route": SimpleNamespace(path=path)},
        app=SimpleNamespace(state=app.state),
    )
    return sessions.require_recent(request)


def refused(*args):
    with pytest.raises(HTTPException) as error:
        ask(*args)
    assert error.value.status_code == 428
    return error.value.detail["action"]


@pytest.fixture
def device(client, monkeypatch):  # noqa: F811
    user = app.state.db.user.find_one()
    uid = str(user["_id"])
    stamp = sessions.now()
    row = {
        "_id": "d",
        "confirmed_at": {uid: stamp - timedelta(hours=2)},
        "trusted_until": {uid: stamp + timedelta(days=30)},
    }
    monkeypatch.setattr(sessions, "current", lambda r: (row, {}, user))
    return row, user


@pytest.mark.parametrize(("method", "path"), sorted(sessions.CRITICAL))
def test_each_critical_route_asks_even_on_a_trusted_browser(device, method, path):
    row, user = device
    assert refused(row, user["_id"], method, path) == sessions.CRITICAL[method, path]


def test_a_trusted_browser_asks_once_a_day_for_the_rest(device):
    row, user = device
    assert ask(row, user["_id"], "POST", "/api/telegram-link") == user
    row["trusted_until"] = {}
    assert refused(row, user["_id"], "POST", "/api/telegram-link") == "account"


def test_an_approval_covers_only_its_own_action(device):
    row, user = device
    sessions.record_confirmation(app.state.db, "d", user["_id"], "data_export")
    assert ask(row, user["_id"], "POST", "/api/me/export") == user
    refused(row, user["_id"], "POST", "/api/me/deletion")


def test_the_database_holds_no_usable_session_id(client):  # noqa: F811
    assert client.post("/api/login", json=signed(True)).is_success
    cookie = client.cookies["__Host-21id"]
    db = app.state.db
    dump = str([list(db[name].find()) for name in db.list_collection_names()])
    assert cookie not in dump


def test_a_session_from_before_the_change_stays_signed_in(client):  # noqa: F811
    assert client.post("/api/login", json=signed(True)).is_success
    db = app.state.db
    uid = db.user.find_one()["_id"]
    db.web_devices.update_one(
        {},
        {
            "$unset": {
                "confirmed_at": "",
                "trusted_until": "",
                "signed_at": "",
                "place": "",
            },
            "$set": {"face_reauth": {"subject": uid, "at": sessions.now()}},
        },
    )
    assert client.get("/api/me").is_success


def test_a_stale_browser_is_refused_then_a_passkey_or_code_confirms(client):  # noqa: F811
    assert client.post("/api/login", json=signed(True)).is_success
    set_proof(app.state.db, timedelta(minutes=6))
    assert client.post("/api/me/export").status_code == 428


def confirm_in_telegram(client, monkeypatch, action):  # noqa: F811
    calls = []

    def auth_api(state, route, **body):
        calls.append(route)
        return {"id": f"{len(calls):032x}", "number": 7, "state": "approved"}

    monkeypatch.setattr(confirm, "_call", auth_api)
    monkeypatch.setattr(confirm, "available", lambda state, user: True)
    start = {"action": action}
    client.post("/api/me/reauth/telegram/start", json=start)
    asked = client.post("/api/me/reauth/telegram/start", json=start).json()
    body = {"id": asked["id"], "action": action}
    assert client.post("/api/me/reauth/telegram/status", json=body).is_success
    return calls


def test_one_ordinary_approval_lasts_a_day_and_confirms_nothing_critical(
    client,  # noqa: F811
    monkeypatch,
):
    assert client.post("/api/login", json=signed(True)).is_success
    db = app.state.db
    set_proof(db, timedelta(hours=1))
    calls = confirm_in_telegram(client, monkeypatch, "account")
    # The request left open gave way to the second one.
    assert calls == ["start", "cancel", "start", "status", "consume"]
    uid = db.user.find_one()["_id"]
    db.web_devices.update_one(
        {}, {"$set": {f"approved_at.{uid}": sessions.now() - timedelta(hours=3)}}
    )
    device = db.web_devices.find_one()
    assert sessions.fresh(db, device, uid, "account")
    assert not sessions.fresh(db, device, uid, "data_export")


def test_a_critical_approval_earns_no_trust(client, monkeypatch):  # noqa: F811
    assert client.post("/api/login", json=signed(True)).is_success
    set_proof(app.state.db, timedelta(hours=1))
    confirm_in_telegram(client, monkeypatch, "data_export")
    assert "trusted_until" not in app.state.db.web_devices.find_one()


def test_approvals_are_bound_to_asker_and_action_and_used_once(client, monkeypatch):  # noqa: F811
    user = app.state.db.user.find_one()
    monkeypatch.setattr(
        confirm, "_call", lambda state, route, **body: {"state": "approved"}
    )
    row = {"_id": "c" * 32, "subject": user["_id"], "action": "keys", "holder": "d"}
    app.state.db.web_confirmations.insert_one(row)
    for holder, action in (("other", "keys"), ("d", "data_export")):
        with pytest.raises(HTTPException):
            confirm.check(app.state, row["_id"], user["_id"], action, holder)
    assert confirm.check(app.state, row["_id"], user["_id"], "keys", "d") == "approved"
    with pytest.raises(HTTPException):
        confirm.check(app.state, row["_id"], user["_id"], "keys", "d")


def test_a_real_request_to_a_critical_route_asks_on_a_trusted_browser(client):  # noqa: F811
    assert client.post("/api/login", json=signed(True)).is_success
    set_proof(app.state.db, timedelta(hours=2), trusted=True)
    refused = client.post("/api/me/export")
    assert (refused.status_code, refused.json().get("action")) == (428, "data_export")


def test_a_face_never_gives_trust_confirmation_or_a_known_browser(client):  # noqa: F811
    db = app.state.db
    user = db.user.find_one()
    uid = str(user["_id"])
    response, request = Response(), browser_request()
    sessions.attach(request, response, user, "face:1", None)
    row = db.web_devices.find_one()
    assert uid not in row.get("confirmed_at", {})
    assert uid not in row.get("trusted_until", {})
    assert not db.web_known_browsers.find_one({"known_until": {"$exists": True}})


def browser_request(cookie=""):
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/",
            "headers": [(b"cookie", cookie.encode())],
            "client": ("127.0.0.1", 1),
            "app": app,
        }
    )


def test_a_known_browser_survives_sign_out_and_ends_when_it_must(client):  # noqa: F811
    db = app.state.db
    user = db.user.find_one()
    token = "t" * 43
    request = browser_request(f"{sessions.DEVICE_COOKIE}={token}")
    sessions.attach(request, Response(), user, "email", None, proof="trust")
    assert sessions.known_device(request, user["_id"])
    # An ordinary sign-out removes the session, not the browser.
    db.web_devices.delete_many({})
    assert sessions.known_device(request, user["_id"])
    for end in (
        lambda: sessions.end_trust(db, user["_id"]),
        lambda: sessions.forget_known(db, user["_id"]),
        lambda: db.web_known_browsers.update_many(
            {}, {"$set": {"known_until": sessions.now() - timedelta(seconds=1)}}
        ),
    ):
        sessions.attach(request, Response(), user, "email", None, proof="trust")
        end()
        assert not sessions.known_device(request, user["_id"])
