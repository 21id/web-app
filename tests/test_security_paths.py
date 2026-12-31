from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi import HTTPException

from web21 import apps, hardware, school


@pytest.mark.parametrize(
    "client_id", ["", "../x", "a/b", "a?b", "a%2fb", "a b", "x" * 129, None]
)
def test_client_path_rejects_unsafe(client_id):
    with pytest.raises(ValueError):
        apps.client_path(client_id)


def test_client_path_valid():
    assert apps.client_path("abc_DEF-1") == "/admin/clients/abc_DEF-1"


@pytest.mark.parametrize(
    "path",
    ["", "/", "/a/../b", "/a//b", "/a/b?x=1", "/a/%2e", "/a/b c", "/" + "x" * 65],
)
def test_school_unsafe_paths_blocked(monkeypatch, path):
    stream = Mock()
    monkeypatch.setattr(school.httpx, "stream", stream)
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                settings=SimpleNamespace(s21api_login="l", s21api_password="p")
            )
        )
    )
    with pytest.raises(HTTPException) as e:
        school.call(request, path, actor="u")
    assert e.value.status_code == 400
    stream.assert_not_called()


def test_school_valid_path_requested(monkeypatch):
    seen = []

    def upstream(req):
        seen.append(req)
        return httpx.Response(200, json={"ok": 1})

    client = httpx.Client(transport=httpx.MockTransport(upstream))
    monkeypatch.setattr(school.httpx, "stream", client.stream)
    monkeypatch.setattr(school, "limited", lambda *a, **k: None)
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                settings=SimpleNamespace(
                    s21api_base_url="https://school.test/api",
                    s21api_login="l",
                    s21api_password="p",
                ),
                school_session=("t", "r"),
            )
        )
    )
    assert school.call(request, "/v1/campuses", actor="u") == {"ok": 1}
    assert seen[0].url.path.endswith("/v1/campuses")


@pytest.mark.parametrize(
    "path", ["", "../admin", "passkey/../x", "unknown", "/auth/hardware/card/poll"]
)
def test_hardware_unknown_paths_blocked(monkeypatch, path):
    post = Mock()
    monkeypatch.setattr(hardware.httpx, "post", post)
    state = SimpleNamespace(
        settings=SimpleNamespace(
            hardware_portal_token="x" * 32, auth_internal="http://a"
        )
    )
    with pytest.raises(HTTPException) as e:
        hardware.call(state, path)
    assert e.value.status_code == 404
    post.assert_not_called()


def test_hardware_known_route_preserved(monkeypatch):
    post = Mock(
        return_value=httpx.Response(
            200, json={"ok": True}, request=httpx.Request("POST", "http://a")
        )
    )
    monkeypatch.setattr(hardware.httpx, "post", post)
    state = SimpleNamespace(
        settings=SimpleNamespace(
            hardware_portal_token="x" * 32, auth_internal="http://a"
        )
    )
    assert hardware.call(state, "card/poll", a=1) == {"ok": True}
    assert post.call_args.args[0] == "http://a/auth/hardware/card/poll"
