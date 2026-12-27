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
            sub=str(app.state.db.user.find_one()["_id"]),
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
