from unittest.mock import Mock

import httpx
import pytest

from web21.main import app

from .test_api import client as client
from .test_login import signed


def configure(monkeypatch, grants=None):
    """Service account plus a fake Keycloak token endpoint."""

    def token(url, data, **_):
        if grants is not None:
            grants.append((url, data["grant_type"]))
        number = len(grants or [])
        return httpx.Response(
            200,
            json={"access_token": f"access{number}", "refresh_token": "refresh"},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr("web21.school.httpx.post", token)
    app.state.settings.s21api_base_url = "https://school.test/api"
    app.state.settings.s21api_auth_url = "https://auth.school.test"
    app.state.settings.s21api_auth_realm = "EduPowerKeycloak"
    app.state.settings.s21api_login = "service"
    app.state.settings.s21api_password = "password"
    app.state.school_session = None


def test_school_token_refreshes_after_401(client, monkeypatch):
    grants = []
    seen = []

    def upstream(request):
        seen.append(request.headers["authorization"])
        if len(seen) == 1:
            return httpx.Response(401)
        return httpx.Response(200, json={"login": "s", "level": 4, "expValue": 9})

    transport = httpx.Client(transport=httpx.MockTransport(upstream))
    monkeypatch.setattr("web21.school.httpx.stream", transport.stream)
    configure(monkeypatch, grants)
    app.state.redis = Mock()
    app.state.redis.set.return_value = True
    client.post("/api/login", json=signed(True))
    assert client.get("/api/school/me/profile").json() == {"login": "s"}
    assert [grant for _, grant in grants] == ["password", "refresh_token"]
    assert grants[0][0].endswith(
        "/auth/realms/EduPowerKeycloak/protocol/openid-connect/token"
    )
    assert seen == ["Bearer access1", "Bearer access2"]


def test_school_gateway_auth_and_allowlist(client, monkeypatch):
    seen = []

    def upstream(request):
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    transport = httpx.Client(transport=httpx.MockTransport(upstream))
    monkeypatch.setattr("web21.school.httpx.stream", transport.stream)
    configure(monkeypatch)
    app.state.redis = Mock()
    app.state.redis.set.return_value = True
    assert client.get("/api/school/campuses").status_code == 401
    assert not seen
    assert client.post("/api/login", json=signed(True)).is_success
    assert client.get("/api/school/me/points").json() == {"ok": True}
    assert seen[-1].url.path.endswith("/v1/participants/student/points")
    assert seen[-1].headers["authorization"] == "Bearer access0"
    assert client.get("/api/school/me/other/points").status_code == 422
    assert client.get("/api/school/me/projects").status_code == 422
    assert client.get("/api/school/me/experience-history").status_code == 422
    assert client.get("/api/school/me/courses?limit=101").status_code == 422
    assert client.get("/api/school/me/courses?offset=5&status=ACCEPTED").is_success
    assert dict(seen[-1].url.params) == {
        "limit": "10",
        "offset": "5",
        "status": "ACCEPTED",
    }
    assert client.get("/api/school/me/courses?status=IN_REVIEWS").status_code == 422
    assert client.get("/api/school/me/logtime?date=2026-12-15").is_success
    assert seen[-1].url.params["date"] == "2026-12-15"
    assert client.get("/api/school/waves").json() == {
        "source": "21id-verified-students",
        "campus": "TAS",
        "waves": ["Alpha"],
    }
    assert client.get("/api/school/campuses/not-a-uuid/coalitions").status_code == 422


def test_school_gateway_failure_is_generic(client, monkeypatch):
    configure(monkeypatch)
    app.state.redis = Mock()
    app.state.redis.set.return_value = True
    client.post("/api/login", json=signed(True))
    transport = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(401, text="secret upstream details")
        )
    )
    monkeypatch.setattr("web21.school.httpx.stream", transport.stream)
    response = client.get("/api/school/campuses")
    assert response.status_code == 502
    assert "secret" not in response.text


def test_privileged_reads_require_admin_and_opt_in(client, monkeypatch):
    seen = []
    transport = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: (seen.append(request), httpx.Response(200, json={}))[1]
        )
    )
    monkeypatch.setattr("web21.school.httpx.stream", transport.stream)
    configure(monkeypatch)
    app.state.redis = Mock()
    app.state.redis.set.return_value = True
    client.post("/api/login", json=signed(True))
    app.state.settings.school_privileged_reads = True
    assert client.get("/api/school/admin/coalitions/1/participants").status_code == 403
    app.state.settings.global_admin_ids = str(app.state.db.user.find_one()["_id"])
    app.state.settings.school_privileged_reads = False
    assert client.get("/api/school/admin/coalitions/1/participants").status_code == 403
    assert not seen
    app.state.settings.school_privileged_reads = True
    assert client.get("/api/school/admin/coalitions/1/participants?limit=5").is_success
    assert seen[-1].url.path.endswith("/v1/coalitions/1/participants")
    assert (
        app.state.db.admin_audit.find_one({"action": "school.read"})["target"]
        == "coalition-participants"
    )
    assert client.get("/api/school/admin/clusters/2/map?occupied=true").is_success
    assert seen[-1].url.params["occupied"] == "true"

    assert client.get("/api/school/admin/events").status_code == 422
    response = client.get(
        "/api/school/admin/events",
        params={
            "from": "2026-12-15T08:00:00+05:00",
            "to": "2026-12-15T10:00:00+05:00",
            "type": "TEST",
        },
    )
    assert response.is_success
    assert dict(seen[-1].url.params) == {
        "limit": "50",
        "offset": "0",
        "from": "2026-12-15T08:00:00+05:00",
        "to": "2026-12-15T10:00:00+05:00",
        "type": "TEST",
    }


def test_empty_body_is_no_data_not_an_outage(client, monkeypatch):
    transport = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200))
    )
    monkeypatch.setattr("web21.school.httpx.stream", transport.stream)
    configure(monkeypatch)
    app.state.redis = Mock()
    app.state.redis.set.return_value = True
    assert client.post("/api/login", json=signed(True)).is_success
    response = client.get("/api/school/me/coalition")
    assert (response.status_code, response.json()) == (200, None)
    tribes = client.get("/api/school/tribes").json()
    assert tribes["membership"] is None


@pytest.mark.parametrize("body", [b"", b"{}", b"[]"])
def test_empty_profile_is_an_outage_of_school21_not_ours(client, monkeypatch, body):
    transport = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=body))
    )
    monkeypatch.setattr("web21.school.httpx.stream", transport.stream)
    configure(monkeypatch)
    app.state.redis = Mock()
    app.state.redis.set.return_value = True
    assert client.post("/api/login", json=signed(True)).is_success
    response = client.get("/api/school/me/profile")
    assert response.status_code == 502
    assert response.json()["code"] == "school_profile_unavailable"
