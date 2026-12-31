import time

import pytest

from web21.cards import configure
from web21.main import app

from .test_api import client as client
from .test_login import signed


class Session:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def with_transaction(self, callback):
        return callback(None)


def done(response):
    return {step["id"]: step["done"] for step in response.json()["steps"]}


def test_onboarding_requires_sign_in(client):
    assert client.get("/api/onboarding").status_code == 401
    assert client.post("/api/onboarding/complete").status_code == 401


def test_unconfigured_wave_is_reported_not_raised(client, monkeypatch):
    db = app.state.db
    monkeypatch.setattr(db.client, "start_session", Session)
    assert client.post("/api/login", json=signed(True)).is_success
    assert client.get("/api/onboarding").json()["card_error"] == "card_not_configured"
    response = client.post("/api/onboarding/complete")
    assert response.status_code == 200
    assert response.json()["card_error"] == "card_not_configured"
    db.user.update_one({}, {"$unset": {"campus": "", "wave_name": ""}})
    assert client.get("/api/onboarding").json()["card_error"] == "card_not_configured"


def test_card_is_issued_once_without_a_photo(client, monkeypatch):
    db = app.state.db
    monkeypatch.setattr(db.client, "start_session", Session)
    configure(db, "TAS", "TAS", "Alpha", 2)
    assert client.post("/api/login", json=signed(True)).is_success
    first = client.post("/api/onboarding/complete")
    assert first.json()["card_error"] is None
    assert done(first) == {
        "photo": False,
        "contacts": False,
        "card": True,
    }
    card = db.web_cards.find_one()
    assert client.post("/api/onboarding/complete").json() == first.json()
    assert list(db.web_cards.find()) == [card]


STAMPS = []


def sign_in(client):
    # Every sign-in needs its own Telegram proof. Counting back from the clock alone
    # repeats one as soon as a second passes between two of them.
    STAMPS.append(min([int(time.time()), *(s - 1 for s in STAMPS[-1:])]))
    stamp = STAMPS[-1]
    assert client.post("/api/login", json=signed(True, stamp=stamp)).is_success
    return client.get("/api/me").json()


def test_only_a_first_sign_in_opens_the_welcome(client):
    db = app.state.db
    assert sign_in(client)["onboarding"] is True
    # Saving things, or signing in again, leaves it open.
    assert client.patch(
        "/api/me",
        json={
            "name": "Alex",
            "surname": "Test",
            "phone_number": "+998123456789",
            "isic": "123",
        },
    ).is_success
    assert sign_in(client)["onboarding"] is True
    for _ in range(2):
        assert client.post("/api/onboarding/finish").status_code == 204
    assert client.get("/api/me").json()["onboarding"] is False
    assert not list(db.web_cards.find())
    client.cookies.clear()
    assert sign_in(client)["onboarding"] is False


@pytest.mark.parametrize("trace", ["card", "device", "event"])
def test_somebody_who_used_the_portal_is_not_welcomed(client, trace):
    db = app.state.db
    uid = db.user.find_one()["_id"]
    if trace == "card":
        db.web_cards.insert_one({"_id": uid})
    elif trace == "device":
        db.web_devices.insert_one({"_id": "old", "members": {str(uid): "email"}})
    else:
        event = {"action": "auth.signin", "outcome": "ok", "service": "web"}
        db.security_events.insert_one({"_id": "old", "subject_id": uid, **event})
    assert sign_in(client)["onboarding"] is False
    assert not db.web_welcomes.find_one({"_id": uid})


def test_finishing_needs_a_session(client):
    assert client.post("/api/onboarding/finish").status_code == 401


def test_me_counts_the_working_passkeys(client):
    db = app.state.db
    subject = str(db.user.find_one()["_id"])
    for key, revoked in (("a", None), ("b", None), ("c", "2026-01-01")):
        db.auth_passkeys.insert_one(
            {"_id": key, "subject": subject, "revoked_at": revoked}
        )
    db.auth_passkeys.insert_one({"_id": "d", "subject": "other", "revoked_at": None})
    # Without hardware nobody can sign in with them.
    assert sign_in(client)["passkeys"] == 0
    app.state.settings.hardware_portal_token = "synthetic"
    assert client.get("/api/me").json()["passkeys"] == 2
