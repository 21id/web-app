"""Per-app hosting limits, the marked-app rule, shared caches and the facts two services
must agree on."""

import re
from pathlib import Path

import httpx
import pytest

from web21 import developers, school
from web21.apps import Application
from web21.main import app

from .test_api import client as client
from .test_mini_apps import RUNTIME, admin
from .test_mini_apps import world as world

AUTH = Path(__file__).parents[2] / "auth-api" / "app" / "application" / "claims.py"


def test_only_a_marked_app_learns_who_administers(world):
    admin(world)
    key = world.app("profile", "s21:campus")
    world.db.user.update_one({"_id": world.me}, {"$set": {"parallel": "Core"}})
    world.consent(key, "profile")
    session = world.session(key)
    answer = world.call(key, "21id", "me", session)
    assert answer.status_code == 200, answer.text
    me = answer.json()
    assert "global_admin" not in me
    # The same field sign-in claims carry for this permission.
    assert me["parallel"] == "Core"
    saved = world.client.put(
        f"/api/admin/apps/{key}/hosting",
        json={"db_mb": 150, "reserved": True, "global_admin": True},
    )
    assert saved.status_code == 200, saved.text
    assert world.call(key, "21id", "me", session).json()["global_admin"]
    listed = world.client.get("/api/internal/mini/apps", headers=RUNTIME).json()
    assert listed["items"][0]["limits"] == {
        "db_mb": 150,
        "containers": None,
        "reserved": True,
    }


def test_limits_are_for_administrators(world):
    key = world.app()
    url = f"/api/admin/apps/{key}/hosting"
    assert world.client.put(url, json={"db_mb": 150}).status_code == 403
    admin(world)
    assert world.client.put(url, json={"db_mb": 4096}).status_code == 422


def test_the_owner_hears_once_that_the_database_is_nearly_full(world):
    key = world.app()

    def report(used):
        return world.client.post(
            "/api/internal/mini/quota",
            json={"app_id": key, "used_bytes": used, "limit_bytes": 50 << 20},
            headers=RUNTIME,
        ).status_code

    assert report(30 << 20) == 204
    assert not world.db.web_delivery_outbox.count_documents({})
    assert report(45 << 20) == 204 and report(50 << 20) == 204
    [message] = world.db.web_delivery_outbox.find()
    assert (message["kind"], message["subject"]) == ("app_quota", world.developer)
    assert (message["percent"], message["limit_mb"]) == (90, 50)


def test_versions_of_device_releases_are_kept_for_the_host(world):
    key = world.app()
    for number in range(1, 7):
        world.db.device_releases.insert_one(
            {
                "app_id": key,
                "number": number,
                "status": "approved",
                "hosting_version": number + 10,
            }
        )
    world.db.terminals.insert_one({"_id": "hall", "app_configs": {key: {"release": 1}}})
    listed = world.client.get("/api/internal/mini/apps", headers=RUNTIME).json()
    # The assigned one and the three newest to roll back to.
    assert listed["items"][0]["pinned_deployments"] == [11, 14, 15, 16]


@pytest.mark.parametrize("domain", ["app.21id.uz", "21id.uz", "x.y.21id.uz"])
def test_our_addresses_cannot_be_registered(domain):
    with pytest.raises(ValueError, match="reserved"):
        Application.model_validate(
            {
                "name": "Fake",
                "description": "Fake",
                "domain": domain,
                "url": f"https://{domain}/",
                "redirect_uri": f"https://{domain}/cb",
                "privacy_url": "https://example.com/p",
                "tos_url": "https://example.com/t",
                "scopes": ["openid"],
                "scope_reasons": {},
            }
        )


def test_the_permission_catalog_outlives_auth_api(client, monkeypatch):
    calls = []

    def get(url, **_):
        calls.append(url)
        if len(calls) > 1:
            raise httpx.ConnectError("down")
        return httpx.Response(
            200, json=[{"id": "openid"}], request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(app.state, "scope_catalogs", {}, raising=False)
    app.state.settings.auth_internal = "http://auth"
    assert list(developers.catalog(app.state)) == ["openid"]
    assert list(developers.catalog(app.state)) == ["openid"] and len(calls) == 1
    monkeypatch.setattr(developers, "CATALOG_SECONDS", 0)
    assert list(developers.catalog(app.state)) == ["openid"] and len(calls) == 2


def test_campuses_and_the_project_graph_are_read_once_an_hour(client, monkeypatch):
    calls = []
    app.state.settings.s21api_login = app.state.settings.s21api_password = "x"
    app.state.settings.s21api_base_url = "https://school.example/services"
    monkeypatch.setattr(app.state, "school_shared", {}, raising=False)
    monkeypatch.setattr(school, "session_token", lambda state, expired=None: "token")
    monkeypatch.setattr(
        school, "_fetch", lambda url, params, token: calls.append(url) or {"n": 1}
    )
    for path in ("/v1/campuses", "/v1/campuses", "/v1/graph", "/v1/graph"):
        assert school.fetch(app.state, path) == {"n": 1}
    assert len(calls) == 2
    school.fetch(app.state, "/v1/participants/student")
    school.fetch(app.state, "/v1/participants/student")
    assert len(calls) == 4


@pytest.mark.skipif(not AUTH.exists(), reason="auth-api is not checked out")
def test_web_app_and_auth_api_agree_on_permissions_and_the_test_student():
    source = AUTH.read_text()
    granted = set(re.findall(r'_builtin\("([^"]+)",[^)]*admin_granted=True', source))
    assert developers.SPECIAL_SCOPES <= granted
    # `account_type` travels with `profile`, which every app has, as mini-apps carry it.
    profile = re.search(r'_builtin\(\s*"profile",(.*?)locked=True', source, re.S)
    assert profile and '"account_type"' in profile.group(1)
    sandbox = re.search(r"_SANDBOX_VALUES[^{]*\{(.*?)\n\}", source, re.S).group(1)
    assert '"login": "teststudent"' in sandbox
