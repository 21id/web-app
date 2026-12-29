"""Portal sign-in through the hosted pages: what the callback accepts."""

import base64
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from web21 import signin
from web21.main import app

from .test_api import client  # noqa: F401  (fixture)

ISSUER = "https://auth.test"


@pytest.fixture
def portal(client, monkeypatch):  # noqa: F811
    settings = app.state.settings
    settings.hydra_public = ISSUER
    settings.hydra_internal = "http://hydra"
    settings.portal_origin = "https://test"
    settings.portal_client_id = "21id-portal"
    claims = {}

    def token(url, **kwargs):
        body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
        return httpx.Response(
            200, json={"id_token": f"h.{body}.s"}, request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(signin.httpx, "post", token)

    def finish(state=None, **extra):
        start = client.get("/api/signin/start", follow_redirects=False)
        query = parse_qs(urlsplit(start.headers["location"]).query)
        claims.update(
            iss=ISSUER,
            aud=["21id-portal"],
            nonce=query["nonce"][0],
            exp=time.time() + 60,
            sub=extra.pop("sub", None) or str(app.state.db.user.find_one()["_id"]),
            **extra,
        )
        return client.get(
            "/api/signin/callback",
            params={"code": "c", "state": state or query["state"][0]},
            follow_redirects=False,
        ).headers["location"]

    return client, finish


def test_emailed_code_opens_a_session(portal):
    client, finish = portal  # noqa: F811
    assert finish(amr=["otp_email"]) == "/"
    assert client.get("/api/me").status_code == 200


@pytest.mark.parametrize(
    "extra",
    [
        {"amr": ["otp_email"], "state": "x" * 43},
        {"amr": ["qr", "passkey"]},
        {"amr": ["qr", "passkey"], "credential": "passkey:revoked"},
        {"amr": ["something"]},
    ],
)
def test_refused_sign_in_leaves_no_session(portal, extra):
    client, finish = portal  # noqa: F811
    assert finish(**extra) == "/?signin=failed"
    assert client.get("/api/me").status_code == 401


def devices():
    return list(app.state.db.web_devices.find())


@pytest.fixture
def signed_in(portal):
    client, finish = portal  # noqa: F811
    assert finish(amr=["otp_email"]) == "/"
    return client, finish


def back(client, **params):  # noqa: F811
    response = client.get("/api/signin/callback", params=params, follow_redirects=False)
    assert response.status_code == 302, response.text
    return response.headers["location"]


def accounts(code):
    return "/settings/accounts?signin=" + code


def test_a_ninth_account_is_refused_on_the_accounts_page(signed_in):
    client, finish = signed_in  # noqa: F811
    db = app.state.db
    first = db.user.find_one()
    # Seven more, and none of them is the student who signs in next.
    others = {f"{n:024x}": "email" for n in range(1, 8)}
    db.web_devices.update_one(
        {}, {"$set": {f"members.{k}": v for k, v in others.items()}}
    )
    newcomer = {**first, "_id": type(first["_id"])(), "telegram_id": 987654}
    db.user.insert_one(
        {k: v for k, v in newcomer.items() if k != "nickname"}
        | {"nickname": "newcomer"}
    )
    before = devices()
    assert finish(amr=["otp_email"], sub=str(newcomer["_id"])) == accounts(
        "account_limit"
    )
    assert devices() == before
    assert client.get("/api/me").json()["id"] == str(first["_id"])
    # An account that is already linked can still sign in again.
    assert finish(amr=["otp_email"], sub=str(first["_id"])) == "/"


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (httpx.ConnectError("down"), "unavailable"),
        (httpx.ReadTimeout("slow"), "unavailable"),
        (503, "unavailable"),
        # The code was used already or is too old.
        (400, "expired"),
        ({"id_token": "no-dots"}, "failed"),
        ({"id_token": "a.!!.c"}, "failed"),
        ({}, "failed"),
        ([], "failed"),
    ],
)
def test_a_failed_exchange_never_shows_raw_json(signed_in, monkeypatch, answer, code):
    client, _ = signed_in  # noqa: F811

    def token(url, **kwargs):
        if isinstance(answer, Exception):
            raise answer
        request = httpx.Request("POST", url)
        if isinstance(answer, int):
            return httpx.Response(answer, json={}, request=request)
        return httpx.Response(200, json=answer, request=request)

    monkeypatch.setattr(signin.httpx, "post", token)
    start = client.get("/api/signin/start", follow_redirects=False)
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    before = devices()
    assert back(client, code="c", state=state) == accounts(code)
    assert devices() == before
    # Without a session there is no accounts page to go back to.
    client.cookies.delete("__Host-21id")
    assert back(client, code="c", state=state) == "/?signin=failed"


def test_other_ways_back_keep_the_session(signed_in):
    client, finish = signed_in  # noqa: F811
    before = devices()
    # The cookie of this attempt is gone after a success.
    assert back(client, code="c", state="x" * 43) == accounts("expired")
    client.get("/api/signin/start", follow_redirects=False)
    for state in ("x" * 43, "", "\u0443"):
        assert back(client, code="c", state=state) == accounts("expired")
    assert back(client, error="access_denied") == accounts("cancelled")
    assert back(client, error="server_error", state="x") == accounts("failed")
    for extra in ({"sub": "not-an-id"}, {"sub": "0" * 24}, {"amr": ["something"]}):
        assert finish(**{"amr": ["otp_email"], **extra}) == accounts("failed")
    assert devices() == before
    assert client.get("/api/me").status_code == 200


def test_cancelling_without_a_session_starts_over(portal):
    client, _ = portal  # noqa: F811
    assert back(client, error="access_denied") == "/api/signin/start"


def test_a_changed_device_is_not_a_raw_error(signed_in, monkeypatch):
    client, finish = signed_in  # noqa: F811
    real = signin.session
    monkeypatch.setattr(
        signin, "session", lambda request: {**real(request), "secret": "older"}
    )
    assert finish(amr=["otp_email"]) == accounts("failed")
