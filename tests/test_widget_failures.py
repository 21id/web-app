"""Widgets: provider failures, refused decisions and the call to the app host."""

from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from redis.exceptions import RedisError

from web21 import widgets
from web21.main import app

from .test_api import client as client
from .test_mini_apps import world as world
from .test_widgets import manifest
from .test_widgets import w as w

HOST = SimpleNamespace(
    settings=SimpleNamespace(
        mini_host_url="http://host.test/", host_internal_token="h" * 32
    )
)


def answering(monkeypatch, response):
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(widgets.httpx, "post", post)
    return calls


def test_the_host_is_called_with_its_token_and_returns_the_data(monkeypatch):
    calls = answering(monkeypatch, httpx.Response(200, json={"data": {"n": 1}}))

    assert widgets.ask_host(HOST, "app", {"key": "k"}) == {"n": 1}

    url, sent = calls[0]
    assert url == "http://host.test/internal/apps/app/widget"
    assert sent["headers"] == {"Authorization": "Bearer " + "h" * 32}
    assert sent["json"] == {"key": "k"}


@pytest.mark.parametrize(
    "response, status",
    [
        (httpx.ConnectError("down"), 502),
        (httpx.Response(200, text="not json"), 502),
        (httpx.Response(200, json={"other": 1}), 502),
        (httpx.Response(500, json=[]), 502),
        (httpx.Response(500, json={"error": {"code": "boom"}}), 502),
        (httpx.Response(500, json={"error": {"code": "widget_backend_timeout"}}), 504),
    ],
)
def test_every_host_failure_is_a_gateway_error(monkeypatch, response, status):
    answering(monkeypatch, response)

    with pytest.raises(HTTPException) as error:
        widgets.ask_host(HOST, "app", {})

    assert error.value.status_code == status


def test_without_a_configured_host_nothing_is_called(monkeypatch):
    calls = answering(monkeypatch, httpx.Response(200, json={"data": 1}))
    state = SimpleNamespace(
        settings=SimpleNamespace(mini_host_url="", host_internal_token="h" * 32)
    )

    with pytest.raises(HTTPException):
        widgets.ask_host(state, "app", {})

    assert not calls


def test_registration_for_an_unknown_app_stores_nothing(w):
    response = w.deploy(str(uuid4()), 1, manifest())

    assert response.status_code == 404
    assert not w.db.web_widgets.count_documents({})


def test_submission_is_refused_for_stale_unknown_or_inactive(w):
    key = w.app(owner=w.world.me)
    w.deploy(key, 1, manifest())
    url = f"/api/apps/{key}/widgets"
    revision = w.row(key)["hash"][:32]
    unknown = w.client.post(url + "/nope/submit", json={"revision": revision})
    assert unknown.json()["code"] == "widget_not_found"
    stale = w.client.post(url + "/peers/submit", json={"revision": "0" * 32})
    assert stale.status_code == 409
    w.db.web_apps.update_one({"_id": key}, {"$set": {"status": "suspended"}})
    assert w.submit(key).json()["code"] == "app_inactive"
    assert w.row(key)["status"] == "draft"


def test_administrators_give_a_reason_to_reject_or_hide_and_can_restore(w):
    key, widget = w.live()
    url = f"/api/admin/widgets/{widget}/decision"
    assert w.client.post(url, json={"decision": "hide"}).status_code == 422
    assert not w.row(key).get("hidden")
    assert w.decide(key, "show").status_code == 409
    hidden = w.client.post(url, json={"decision": "hide", "reason": "spam text"})
    assert hidden.status_code == 204
    assert w.public().json()["items"] == []
    listed = w.client.get("/api/admin/widgets?status=approved").json()
    assert listed["total"] == 1
    assert listed["items"][0]["actions"] == ["show"]
    assert listed["items"][0]["live_frame_url"].endswith("/peers")
    assert w.client.post(url, json={"decision": "show"}).status_code == 204
    assert [i["id"] for i in w.public().json()["items"]] == [widget]
    actions = {r["action"] for r in w.db.admin_audit.find()}
    assert {"widget.approve", "widget.hide", "widget.show"} <= actions
    missing = f"/api/admin/widgets/{uuid4()}/decision"
    assert w.client.post(missing, json={"decision": "hide"}).status_code == 404


def test_the_marketplace_survives_an_unreachable_permission_catalog(w, monkeypatch):
    w.live()
    monkeypatch.setattr(widgets, "_catalogs", {})

    def down(state, lang):
        raise HTTPException(503, "down")

    monkeypatch.setattr(widgets.developers, "catalog", down)
    item = w.public().json()["items"][0]
    assert [s["id"] for s in item["scopes"]] == ["openid", "contacts:read"]


def test_data_is_refused_when_limits_cannot_be_checked(w, monkeypatch):
    key, widget = w.live()
    w.world.consent(key, "contacts:read")

    def down(*args, **kwargs):
        raise RedisError("down")

    monkeypatch.setattr(app.state.redis, "set", down)
    response = w.client.post(f"/api/widgets/{widget}/data", json={})

    assert response.status_code == 503
    assert not w.calls
