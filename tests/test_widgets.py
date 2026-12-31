"""Widgets: review, versions, data, dashboard and marketplace. Synthetic only."""

import json
from copy import deepcopy
from datetime import timedelta

import pytest

from web21 import mini_launch, widget_state, widgets
from web21.main import app
from web21.sessions import now

from .test_api import client as client
from .test_mini_apps import RUNTIME
from .test_mini_apps import world as world
from .test_web_security import browser, email_or_login


def manifest(**extra):
    return {
        "key": "peers",
        "title": {"en": "Peers", "ru": "Пиры"},
        "description": {"en": "Who is here"},
        "entry": "peers.html",
        "sizes": ["small", "wide"],
        "refresh_seconds": 300,
        "scopes": ["openid", "contacts:read"],
        "data": "/api/widgets/peers",
        "open": "/peers",
        "demo": {"online": 3},
        "hash": "a" * 64,
        **extra,
    }


class Widgets:
    def __init__(self, world, monkeypatch):
        self.world, self.client, self.db = world, world.client, world.db
        self.calls = []
        self.answer = {"online": 5}
        self.db.web_widgets.create_index([("app_id", 1), ("key", 1)], unique=True)
        monkeypatch.setattr(widgets, "ask_host", self.host)

    def host(self, state, app_id, body):
        self.calls.append((app_id, body))
        if isinstance(self.answer, Exception):
            raise self.answer
        return deepcopy(self.answer)

    def app(self, *scopes, **extra):
        return self.world.app(*(scopes or ("contacts:read",)), **extra)

    def deploy(self, key, deployment, *items):
        response = self.client.post(
            "/api/internal/mini/widgets",
            json={"app_id": key, "deployment": deployment, "widgets": list(items)},
            headers=RUNTIME,
        )
        return response

    def row(self, key, name="peers"):
        return self.db.web_widgets.find_one({"app_id": key, "key": name})

    def admin(self):
        app.state.settings.global_admin_ids = str(self.world.me)

    def submit(self, key, name="peers"):
        return self.client.post(
            f"/api/apps/{key}/widgets/{name}/submit",
            json={"revision": self.row(key, name)["hash"][:32]},
        )

    def decide(self, key, decision, name="peers", **extra):
        row = self.row(key, name)
        body = {"decision": decision, "revision": row["hash"][:32], **extra}
        return self.client.post(f"/api/admin/widgets/{row['_id']}/decision", json=body)

    def live(self, *scopes, deployment=1, item=None, **extra):
        """An approved widget of a listed app."""
        key = self.app(*scopes, **{"owner": self.world.me, **extra})
        assert self.deploy(key, deployment, item or manifest()).status_code == 204
        self.admin()
        assert self.submit(key).is_success
        assert self.decide(key, "approve").status_code == 204
        return key, self.row(key)["_id"]

    def data(self, widget, refresh=False, fresh=True):
        if fresh:
            self.world.redis.values.clear()
        return self.client.post(
            f"/api/widgets/{widget}/data", json={"refresh": refresh}
        )

    def public(self, lang="en"):
        return self.client.get(f"/api/public/widgets?lang={lang}")


@pytest.fixture
def w(world, monkeypatch):
    app.state.settings.docs_origin = "https://docs.21id.uz"
    # Codes on screen, so other students can sign in.
    monkeypatch.setattr(app.state, "synthetic_demo", True, raising=False)
    monkeypatch.setattr(app.state, "otp_secret", b"x" * 32, raising=False)
    return Widgets(world, monkeypatch)


# Review and versions


def test_only_the_host_registers_and_only_good_manifests(w):
    key = w.app()
    body = {"app_id": key, "deployment": 1, "widgets": [manifest()]}
    url = "/api/internal/mini/widgets"
    assert w.client.post(url, json=body).status_code == 401
    for bad in (
        manifest(entry="../x.html"),
        manifest(data="/admin"),
        manifest(data="//evil.test/api/x"),
        manifest(open="//evil.test"),
        manifest(refresh_seconds=5),
        manifest(sizes=[]),
        manifest(demo=None),
        manifest(title={"ru": "Пиры"}),
        manifest(extra=1),
    ):
        assert w.deploy(key, 1, bad).status_code == 422, bad
    assert w.deploy(key, 1, manifest(), manifest()).status_code == 422
    assert w.db.web_widgets.count_documents({}) == 0
    assert w.deploy(key, 1, manifest()).status_code == 204
    assert w.row(key)["status"] == "draft"


def test_nobody_sees_a_widget_before_it_is_approved(w):
    key = w.app(owner=w.world.me)
    w.deploy(key, 1, manifest())
    assert w.public().json()["items"] == []
    assert w.data(w.row(key)["_id"]).status_code == 404
    w.submit(key)
    assert w.public().json()["items"] == []
    assert w.data(w.row(key)["_id"]).status_code == 404
    # A student who is no administrator cannot decide.
    assert w.decide(key, "approve").status_code == 403
    w.admin()
    listed = w.client.get("/api/admin/widgets?status=pending").json()["items"]
    assert [i["app"]["id"] for i in listed] == [key]
    assert w.decide(key, "approve").status_code == 204
    assert [i["key"] for i in w.public().json()["items"]] == ["peers"]


def test_students_keep_the_approved_version_during_a_review(w):
    key, widget = w.live()
    newer = manifest(hash="b" * 64, demo={"online": 9}, data="/api/widgets/new")
    w.deploy(key, 2, newer)
    shown = w.public().json()["items"][0]
    assert shown["demo"] == {"online": 3}
    assert shown["frame_url"].endswith("/_21id/widget/1/peers")
    w.world.consent(key, "contacts:read")
    assert w.data(widget).is_success
    assert w.calls[-1][1]["path"] == "/api/widgets/peers"
    w.submit(key)
    # The version under review and the one students see both stay on the host.
    assert widget_state.pins(w.db)[key] == [1, 2]
    assert widget_state.served(w.db)[key] == [1]
    w.decide(key, "reject", reason="shows real names")
    assert w.public().json()["items"][0]["demo"] == {"online": 3}
    mine = w.client.get(f"/api/apps/{key}/widgets").json()["items"][0]
    assert (mine["status"], mine["review_reason"]) == ("rejected", "shows real names")
    assert w.submit(key).is_success
    assert w.decide(key, "approve").status_code == 204
    assert w.public().json()["items"][0]["frame_url"].endswith("/2/peers")
    assert widget_state.pins(w.db)[key] == [2]


def test_an_unchanged_widget_needs_no_new_review(w):
    key, _ = w.live()
    w.deploy(key, 5, manifest())
    row = w.row(key)
    assert row["status"] == "approved" and row["live"]["deployment"] == 5
    # A late answer of an older deploy changes nothing.
    w.deploy(key, 4, manifest(hash="c" * 64))
    assert w.row(key)["live"]["deployment"] == 5
    assert w.row(key)["status"] == "approved"


def test_a_decision_names_what_was_seen(w):
    key = w.app(owner=w.world.me)
    w.deploy(key, 1, manifest())
    w.submit(key)
    w.admin()
    seen = w.row(key)
    w.deploy(key, 2, manifest(hash="b" * 64))
    url = f"/api/admin/widgets/{seen['_id']}/decision"
    body = {"decision": "approve", "revision": seen["hash"][:32]}
    assert w.client.post(url, json=body).status_code == 409
    # The new content waits for its owner to submit it.
    assert w.decide(key, "approve").status_code == 409
    assert w.row(key)["status"] == "draft"


def test_a_widget_cannot_ask_for_more_than_its_app(w):
    key = w.app("contacts:read", owner=w.world.me)
    w.deploy(key, 1, manifest(scopes=["openid", "school:read"]))
    refused = w.submit(key)
    assert (refused.status_code, refused.json()["code"]) == (
        422,
        "widget_scope_not_approved",
    )


def test_a_removed_widget_disappears_and_returns_without_review(w):
    key, widget = w.live()
    w.deploy(key, 2)
    assert w.public().json()["items"] == []
    assert w.data(widget).status_code == 404
    w.deploy(key, 3, manifest())
    assert [i["id"] for i in w.public().json()["items"]] == [widget]


def test_only_the_owner_side_manages_widgets(w):
    key = w.app()
    w.deploy(key, 1, manifest())
    assert w.client.get(f"/api/apps/{key}/widgets").status_code == 404
    assert w.submit(key).status_code == 404


def test_suspending_or_hiding_an_app_hides_its_widgets_at_once(w):
    key, widget = w.live()
    w.world.consent(key, "contacts:read")
    assert w.data(widget).is_success
    layout = {"revision": 0, "items": [{"kind": "app", "ref": widget, "size": "small"}]}
    assert w.client.put("/api/me/dashboard", json=layout).is_success
    for change, back in (
        ({"status": "suspended"}, {"status": "approved"}),
        ({"mini.hidden": True}, {"mini.hidden": False}),
    ):
        w.db.web_apps.update_one({"_id": key}, {"$set": change})
        assert w.public().json()["items"] == []
        # Not even the stored answer.
        assert w.data(widget).status_code == 404
        assert widget_state.served(w.db) == {}
        assert widget_state.pins(w.db)[key] == [1]
        item = w.client.get("/api/me/dashboard").json()["items"][0]
        assert item["unavailable"] is True and "widget" not in item
        w.db.web_apps.update_one({"_id": key}, {"$set": back})
        assert w.data(widget).is_success
    assert w.decide(key, "hide", reason="broken data").status_code == 204
    assert w.data(widget).status_code == 404
    assert w.decide(key, "show").status_code == 204
    assert w.data(widget).is_success


# Data


def test_data_needs_consent_and_carries_only_the_widgets_scopes(w):
    key, widget = w.live("contacts:read", "school:read")
    asked = w.data(widget)
    assert (asked.status_code, asked.json()["code"]) == (409, "consent_required")
    assert {s["id"] for s in asked.json()["scopes"]} == {"contacts:read", "school:read"}
    assert not w.calls
    w.world.consent(key, "contacts:read", "school:read")
    seen = {}

    def host(state, app_id, body):
        token = body["authorization"].removeprefix("Bearer ")
        for api, method in (
            ("21id", "me"),
            ("21id", "contacts"),
            ("school21", "profile"),
        ):
            answer = w.world.call(app_id, api, method, session=token, fresh=False)
            seen[method] = answer.status_code
        return {"ok": True}

    w.world.db.user.update_one({}, {"$set": {"nickname": "student"}})
    widgets.ask_host = host
    assert w.data(widget).json()["data"] == {"ok": True}
    # The app may read School 21, this widget may not.
    assert seen == {"me": 200, "contacts": 200, "profile": 403}
    # The session ends with the call.
    assert w.db.mini_sessions.count_documents({}) == 0


def test_a_declined_permission_is_not_taken(w):
    key, widget = w.live("contacts:read")
    w.client.post(
        f"/api/mini-apps/{key}/consent", json={"scopes": [], "asked": ["contacts:read"]}
    )
    assert w.data(widget).json()["code"] == "consent_required"
    assert not w.calls


def test_answers_are_stored_per_student_and_refreshed_at_most_once_a_minute(w):
    key, widget = w.live()
    w.world.consent(key, "contacts:read")
    first = w.data(widget).json()
    assert first["data"] == {"online": 5} and first["next_at"]
    w.answer = {"online": 6}
    assert w.data(widget).json() == first
    early = w.data(widget, refresh=True)
    assert (early.status_code, early.json()["code"]) == (429, "widget_refresh_too_soon")
    assert 0 < early.json()["retry_after"] <= 60
    assert len(w.calls) == 1
    w.db.web_widget_data.update_one({}, {"$set": {"at": now() - timedelta(seconds=61)}})
    assert w.data(widget).json()["data"] == {"online": 5}
    assert w.data(widget, refresh=True).json()["data"] == {"online": 6}
    w.db.web_widget_data.update_one(
        {}, {"$set": {"at": now() - timedelta(seconds=301)}}
    )
    w.answer = {"online": 7}
    assert w.data(widget).json()["data"] == {"online": 7}
    # Another student never gets this answer.
    peer = email_or_login("peer")
    assert peer.post(f"/api/widgets/{widget}/data", json={}).status_code == 409


def test_a_failing_server_keeps_the_last_answer_for_a_day(w):
    key, widget = w.live()
    w.world.consent(key, "contacts:read")
    good = w.data(widget).json()
    w.answer = widgets.failed()
    w.db.web_widget_data.update_one({}, {"$set": {"at": now() - timedelta(hours=2)}})
    kept = w.data(widget).json()
    assert kept["data"] == good["data"] and kept["at"] != good["at"]
    calls = len(w.calls)
    # It is not asked again right away.
    assert w.data(widget, fresh=False).json()["data"] == good["data"]
    assert len(w.calls) == calls
    w.db.web_widget_data.update_one({}, {"$set": {"at": now() - timedelta(hours=25)}})
    gone = w.data(widget)
    assert (gone.status_code, gone.json()["code"]) == (502, "widget_backend_failed")


def test_one_request_per_student_and_widget_at_a_time(w):
    key, widget = w.live()
    w.world.consent(key, "contacts:read")
    inner = []

    def slow(state, app_id, body):
        inner.append(w.data(widget, fresh=False))
        return {"online": 1}

    widgets.ask_host = slow
    assert w.data(widget).is_success
    assert [r.json()["code"] for r in inner] == ["widget_refresh_too_soon"]


def test_revoked_consent_forgets_the_stored_answer(w):
    key, widget = w.live()
    w.world.consent(key, "contacts:read")
    w.data(widget)
    assert w.db.web_widget_data.count_documents({}) == 1
    w.client.delete(f"/api/mini-apps/{key}/consent")
    assert w.db.web_widget_data.count_documents({}) == 0
    assert w.data(widget).json()["code"] == "consent_required"


def test_an_external_server_gets_a_short_signed_launch_for_the_widget(w):
    mini = {"source": "external", "url": "https://planner.example.com/app"}
    key, widget = w.live(
        "contacts:read", "email", mini=mini, item=manifest(scopes=["openid"])
    )
    w.world.consent(key, "contacts:read", "email")
    w.db.user.update_one({}, {"$set": {"personal_email": "a@example.com"}})
    assert w.data(widget).is_success
    token = w.calls[-1][1]["authorization"].removeprefix("Bearer ")
    claims = mini_launch.verify(
        app.state.settings, token, audience=key, at=now().timestamp()
    )
    assert claims["scopes"] == ["openid"] and claims["widget"] == "peers"
    assert claims["exp"] - claims["iat"] == 60
    assert "email" not in claims and "personal_email" not in claims
    # It opens nothing at 21ID itself.
    assert w.world.exchange(key, token).status_code == 401


def test_the_host_learns_where_external_apps_live_and_what_to_keep(w):
    hosted, _ = w.live()
    outside = w.app(mini={"source": "external", "url": "https://planner.example.com/a"})
    items = w.client.get("/api/internal/mini/apps", headers=RUNTIME).json()["items"]
    items = {i["id"]: i for i in items}
    assert items[hosted]["external"] is None
    assert items[hosted]["pinned_deployments"] == [1]
    assert items[hosted]["widget_deployments"] == [1]
    assert items[outside]["external"] == "https://planner.example.com"
    assert items[outside]["pinned_deployments"] == []


def test_an_external_app_may_deploy_but_not_touch_a_server(w):
    key = w.app(
        owner=w.world.me,
        mini={"source": "external", "url": "https://planner.example.com/"},
    )
    at = int(now().timestamp())
    for action, allowed in (("deploy", True), ("read", True), ("secrets.write", False)):
        token = w.world.token("21id-cli", "apps:manage")
        w.world.tokens[token]["ext"] = {"auth_time": at}
        answer = w.client.post(
            "/api/internal/mini/authorize",
            json={"access_token": token, "app_id": key, "action": action},
            headers=RUNTIME,
        )
        assert answer.json()["allowed"] is allowed, action


# Marketplace and main screen


def test_the_marketplace_is_public_and_shows_demo_data_only(w):
    key, widget = w.live()
    visitor = browser()
    response = visitor.get(
        "/api/public/widgets?lang=ru", headers={"Origin": "https://21app.uz"}
    )
    assert response.headers["Cache-Control"] == "public, max-age=60"
    assert response.headers["Access-Control-Allow-Origin"] == "https://21app.uz"
    widgets.PublicWidgets.model_validate(response.json())
    widgets.PublicWidgets.model_validate(widgets.EXAMPLE)
    item = response.json()["items"][0]
    assert item["title"] == "Пиры" and item["description"] == "Who is here"
    assert item["demo"] == {"online": 3}
    assert item["frame_url"].startswith("https://app")
    assert item["frame_url"].endswith(".21app.uz/_21id/widget/1/peers")
    # Nothing about people, reviews or the server.
    assert not {"data", "hash", "owner", "status", "consent"} & set(item)
    assert "/api/widgets/" not in json.dumps(item)
    other = visitor.get("/api/public/widgets", headers={"Origin": "https://evil.test"})
    assert "Access-Control-Allow-Origin" not in other.headers
    assert not w.calls
    # The data route needs an account.
    assert visitor.post(f"/api/widgets/{widget}/data", json={}).status_code == 401


def test_an_owner_previews_a_draft_that_others_cannot_open(w):
    key = w.app(owner=w.world.me)
    w.deploy(key, 7, manifest())
    item = w.client.get(f"/api/apps/{key}/widgets").json()["items"][0]
    prefix, _, name = item["frame_url"].rpartition("/")
    version, _, token = prefix.rpartition("/")[2].partition(".")
    assert (version, name, item["live"]) == ("7", "peers", False)
    expires, _, signature = token.partition(".")
    assert int(expires) > now().timestamp() and len(signature) == 43


def test_the_dashboard_is_kept_per_student_and_reordered_safely(w):
    key, widget = w.live()
    url = "/api/me/dashboard"
    start = w.client.get(url).json()
    assert start["revision"] == 0
    assert [i["ref"] for i in start["items"]] == ["card", "quick", "todo", "apps"]
    mine = [
        {"kind": "app", "ref": widget, "size": "wide"},
        {"kind": "builtin", "ref": "card", "size": "wide"},
    ]
    saved = w.client.put(url, json={"revision": 0, "items": mine}).json()
    assert saved["revision"] == 1
    assert [i["ref"] for i in saved["items"]] == [widget, "card"]
    card = saved["items"][0]["widget"]
    assert card["consent"] == "required" and card["title"] == "Peers"
    assert "demo" not in card
    stale = w.client.put(url, json={"revision": 0, "items": []})
    assert (stale.status_code, stale.json()["code"]) == (409, "stale_revision")
    peer = email_or_login("peer")
    assert peer.get(url).json()["revision"] == 0
    for bad in (
        [mine[0], mine[0]],
        [{**mine[0], "size": "large"}],
        [{**mine[0], "ref": "unknown"}],
        [{"kind": "builtin", "ref": "nothing", "size": "small"}],
        [{"kind": "builtin", "ref": "card", "size": "small"}] * 21,
    ):
        refused = w.client.put(url, json={"revision": 1, "items": bad})
        assert (refused.status_code, refused.json()["code"]) == (422, "invalid_layout")
    # An unavailable widget stays until the student removes it, and cannot be added.
    w.db.web_apps.update_one({"_id": key}, {"$set": {"mini.hidden": True}})
    kept = w.client.put(url, json={"revision": 1, "items": mine[::-1]})
    assert kept.json()["items"][1]["unavailable"] is True
    assert peer.put(url, json={"revision": 0, "items": mine}).status_code == 422
    assert w.client.delete(url).json()["revision"] == 0
