"""School 21 gateway: provider failures and refused requests. Synthetic only."""

from unittest.mock import Mock

import httpx
import pytest

from web21.main import app

from .test_api import client as client
from .test_login import signed
from .test_school import configure


@pytest.fixture
def school(client, monkeypatch):
    seen = []
    answer = {"response": httpx.Response(200, json={"ok": True})}

    def upstream(request):
        seen.append(request)
        return answer["response"]

    transport = httpx.Client(transport=httpx.MockTransport(upstream))
    monkeypatch.setattr("web21.school.httpx.stream", transport.stream)
    configure(monkeypatch)
    app.state.redis = Mock()
    app.state.redis.set.return_value = True
    app.state.school_login_after = 0
    assert client.post("/api/login", json=signed(True)).is_success
    return client, seen, answer


@pytest.mark.parametrize(
    "response, status",
    [
        (httpx.Response(404), 404),
        (httpx.Response(500), 502),
        (httpx.Response(200, content=b"not json"), 502),
        (httpx.Response(200, content=b"1" * 2_000_001), 502),
        (httpx.Response(302, headers={"Location": "https://evil.test"}), 502),
    ],
)
def test_upstream_answers_are_translated(school, response, status):
    client, seen, answer = school
    answer["response"] = response

    assert client.get("/api/school/campuses").status_code == status
    assert all(r.url.host == "school.test" for r in seen)


def test_failed_sign_in_pauses_further_attempts(school, monkeypatch):
    client, seen, answer = school
    attempts = []

    def refuse(url, data, **_):
        attempts.append(data["grant_type"])
        return httpx.Response(401, request=httpx.Request("POST", url))

    monkeypatch.setattr("web21.school.httpx.post", refuse)

    assert client.get("/api/school/campuses").status_code == 502
    assert client.get("/api/school/campuses").status_code == 502

    assert attempts == ["password"]
    assert not seen


def test_without_an_account_nothing_is_asked(school):
    client, seen, _ = school
    app.state.settings.s21api_password = ""

    assert client.get("/api/school/campuses").status_code == 503
    assert not seen


@pytest.mark.parametrize(
    "path, upstream",
    [
        ("campuses/{id}/coalitions", "/v1/campuses/{id}/coalitions"),
        ("campuses/{id}/clusters", "/v1/campuses/{id}/clusters"),
        ("sales", "/v1/sales"),
        ("catalog/courses/7", "/v1/courses/7"),
        ("me/courses/7", "/v1/participants/student/courses/7"),
    ],
)
def test_each_read_goes_to_its_own_address(school, path, upstream):
    client, seen, _ = school
    key = "11111111-1111-1111-1111-111111111111"

    assert client.get("/api/school/" + path.format(id=key)).is_success

    assert seen[-1].url.path == "/api" + upstream.format(id=key)


@pytest.mark.parametrize(
    "path",
    ["catalog/courses/0", "me/courses/0", "me/profile?date=2026-01-01"],
)
def test_bad_identifiers_never_leave(school, path):
    client, seen, _ = school

    assert client.get("/api/school/" + path).status_code == 422
    assert not seen


@pytest.mark.parametrize(
    "path",
    [
        "admin/graph",
        "admin/campuses/11111111-1111-1111-1111-111111111111/participants",
        "admin/clusters/0/map",
        "admin/coalitions/0/participants",
    ],
)
def test_privileged_reads_are_closed_to_students(school, path):
    client, seen, _ = school
    app.state.settings.school_privileged_reads = True

    assert client.get("/api/school/" + path).status_code in (403, 422)
    assert not seen


def test_privileged_graph_and_participants(school):
    client, seen, _ = school
    app.state.settings.school_privileged_reads = True
    app.state.settings.global_admin_ids = str(app.state.db.user.find_one()["_id"])
    key = "11111111-1111-1111-1111-111111111111"

    assert client.get("/api/school/admin/graph").is_success
    assert client.get(f"/api/school/admin/campuses/{key}/participants").is_success
    for path in ("clusters/0/map", "coalitions/0/participants"):
        assert client.get("/api/school/admin/" + path).status_code == 422

    assert [r.url.path for r in seen] == [
        "/api/v1/graph",
        f"/api/v1/campuses/{key}/participants",
    ]
    assert app.state.db.admin_audit.count_documents({"action": "school.read"}) == 2
