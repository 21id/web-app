from unittest.mock import Mock

import httpx
import pytest

from web21.main import app

from .test_api import client as api_client
from .test_login import signed


@pytest.fixture
def client():
    return api_client.__wrapped__()


def test_school_gateway_auth_and_allowlist(client, monkeypatch):
    seen = []

    def upstream(request):
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    transport = httpx.Client(transport=httpx.MockTransport(upstream))
    monkeypatch.setattr("web21.school.httpx.stream", transport.stream)
    app.state.settings.school_api_token = "server-secret"
    app.state.redis = Mock()
    app.state.redis.set.return_value = True
    assert client.get("/api/school/campuses").status_code == 401
    assert not seen
    assert client.post("/api/login", json=signed()).is_success
    assert client.get("/api/school/me/points").json() == {"ok": True}
    assert seen[-1].url.path.endswith("/v1/participants/student/points")
    assert seen[-1].headers["authorization"] == "Bearer server-secret"
    assert client.get("/api/school/me/other/points").status_code == 422
    assert client.get("/api/school/me/projects?limit=101").status_code == 422
    assert client.get("/api/school/me/projects?offset=5&status=IN_REVIEWS").is_success
    assert dict(seen[-1].url.params) == {
        "limit": "10",
        "offset": "5",
        "status": "IN_REVIEWS",
    }
    assert client.get("/api/school/me/courses?status=IN_REVIEWS").status_code == 422
    assert client.get("/api/school/me/experience-history?limit=0").is_success
    assert seen[-1].url.params["limit"] == "0"
    assert client.get("/api/school/me/logtime?date=2026-12-15").is_success
    assert seen[-1].url.params["date"] == "2026-12-15"
    assert client.get("/api/school/waves").json() == {
        "source": "21id-verified-students",
        "campus": "TAS",
        "waves": ["Alpha"],
    }
    assert client.get("/api/school/campuses/not-a-uuid/coalitions").status_code == 422


def test_school_gateway_failure_is_generic(client, monkeypatch):
    app.state.settings.school_api_token = "server-secret"
    app.state.redis = Mock()
    app.state.redis.set.return_value = True
    client.post("/api/login", json=signed())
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
    app.state.settings.school_api_token = "server-secret"
    app.state.redis = Mock()
    app.state.redis.set.return_value = True
    client.post("/api/login", json=signed())
    app.state.settings.school_privileged_reads = True
    assert client.get("/api/school/admin/projects/1/participants").status_code == 403
    app.state.settings.global_admin_ids = str(app.state.db.user.find_one()["_id"])
    app.state.settings.school_privileged_reads = False
    assert client.get("/api/school/admin/projects/1/participants").status_code == 403
    assert not seen
    app.state.settings.school_privileged_reads = True
    assert client.get("/api/school/admin/projects/1/participants?limit=5").is_success
    assert seen[-1].url.path.endswith("/v1/projects/1/participants")
    assert (
        app.state.db.admin_audit.find_one({"action": "school.read"})["target"]
        == "project-participants"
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
