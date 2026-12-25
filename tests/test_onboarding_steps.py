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
    assert client.post("/api/login", json=signed()).is_success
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
    assert client.post("/api/login", json=signed()).is_success
    first = client.post("/api/onboarding/complete")
    assert first.json()["card_error"] is None
    assert done(first) == {
        "photo": False,
        "contacts": False,
        "card": True,
        "bot_notice": False,
    }
    card = db.web_cards.find_one()
    assert client.post("/api/onboarding/complete").json() == first.json()
    assert list(db.web_cards.find()) == [card]
