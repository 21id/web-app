from datetime import timedelta
from urllib.parse import parse_qs
from uuid import uuid4

import httpx
import pytest
from bson import ObjectId
from fastapi import HTTPException

from web21 import app_notifications, developers
from web21.apps import Stale, approve
from web21.main import app
from web21.onboarding import digest
from web21.sessions import now, record_confirmation

from .proofs import set_proof
from .test_api import catalog as catalog
from .test_api import client as client
from .test_login import signed

ACTION = "app.rooms.book"
DOCS = "https://docs.21id.uz"
LANGS = ("en", "ru", "uz", "uz_new", "tg")


def bearer(token):
    return {"Authorization": "Bearer " + token}


class World:
    def __init__(self, client):
        self.client = client
        self.db = app.state.db
        self.tokens = {}
        self.sender = self.db.user.find_one()["_id"]
        self.developer = ObjectId()

    def hydra(self, request):
        if request.url.path == "/admin/oauth2/introspect":
            token = parse_qs(request.content.decode())["token"][0]
            return httpx.Response(200, json=self.tokens.get(token, {"active": False}))
        return httpx.Response(200, json={})

    def token(self, value, application, *scopes, user=None, **claims):
        self.tokens[value] = {
            "active": True,
            "token_use": "access_token",
            "client_id": application["client_id"],
            "sub": str(user or self.sender),
            "scope": " ".join(scopes),
            "exp": int((now() + timedelta(hours=1)).timestamp()),
            **claims,
        }
        return bearer(value)

    def application(self, *scopes, status="approved", **extra):
        key = str(uuid4())
        row = {
            "_id": key,
            "client_id": key,
            "test_client_id": str(uuid4()),
            "test_enabled": True,
            "owner": self.developer,
            "status": status,
            "name": "Planner",
            "scopes": ["openid", *scopes],
            **extra,
        }
        self.db.web_apps.insert_one(row)
        return row

    def key(self, application, mode="live"):
        secret = f"21key_{mode}_{uuid4()}"
        self.db.app_api_keys.insert_one(
            {
                "_id": str(uuid4()),
                "app_id": application["_id"],
                "mode": mode,
                "hash": digest(secret),
                "prefix": secret[:12],
                "revoked_at": None,
            }
        )
        return secret

    def action(self, provider, scope=ACTION, status="approved"):
        self.db.app_actions.insert_one(
            {"_id": scope, "app_id": provider["_id"], "status": status}
        )

    def student(self, nickname, **extra):
        return self.db.user.insert_one(
            {
                "nickname": nickname,
                "is_verified": True,
                **extra,
            }
        ).inserted_id

    def introspect(self, secret, token):
        return self.client.post(
            "/api/v1/actions/introspect", json={"token": token}, headers=bearer(secret)
        )


@pytest.fixture
def world(client, catalog, monkeypatch):
    value = World(client)
    app.state.settings.docs_origin = DOCS
    app.state.settings.docs_client_id = "21id-docs"
    monkeypatch.setattr(app.state, "synthetic_demo", True, raising=False)
    monkeypatch.setattr(
        app.state,
        "hydra",
        httpx.Client(
            transport=httpx.MockTransport(value.hydra), base_url="https://hydra"
        ),
    )
    monkeypatch.setattr(app_notifications, "transaction", lambda db, run: run(None))
    return value


def test_introspection_reveals_only_the_callers_actions(world):
    rooms = world.application()
    other = world.application()
    consumer = world.application(ACTION, "app.food.order", "email")
    world.action(rooms)
    world.action(other, "app.food.order")
    world.token("t", consumer, "openid", "email", ACTION, "app.food.order")
    rooms_key, stranger_key = world.key(rooms), world.key(world.application())

    seen = world.introspect(rooms_key, "t").json()
    assert seen["active"] and seen["scopes"] == [ACTION]
    assert seen["sub"] == str(world.sender) and seen["client_name"] == "Planner"
    assert world.introspect(stranger_key, "t").json() == {"active": False}
    assert world.introspect(rooms_key, "unknown").json() == {"active": False}
    world.tokens["t"]["token_use"] = "refresh_token"
    assert world.introspect(rooms_key, "t").json() == {"active": False}


def test_introspection_refuses_revoked_keys_and_suspended_apps(world):
    rooms = world.application()
    consumer = world.application(ACTION)
    world.action(rooms)
    world.token("t", consumer, "openid", ACTION)
    secret = world.key(rooms)
    world.db.app_api_keys.update_one({}, {"$set": {"revoked_at": now()}})
    assert world.introspect(secret, "t").status_code == 401
    secret = world.key(rooms)
    world.db.web_apps.update_one(
        {"_id": consumer["_id"]}, {"$set": {"status": "suspended"}}
    )
    assert world.introspect(secret, "t").json() == {"active": False}
    world.db.web_apps.update_one(
        {"_id": rooms["_id"]}, {"$set": {"status": "suspended"}}
    )
    assert world.introspect(secret, "t").status_code == 401


def test_draft_actions_work_only_in_the_sandbox(world):
    rooms = world.application(status="pending")
    consumer = world.application(ACTION)
    world.action(rooms, status="draft")
    secret, testing = world.key(rooms), world.key(rooms, "test")
    test_client = {"client_id": consumer["test_client_id"]}
    world.token("test", test_client, ACTION, obfuscated_subject="pairwise")
    world.token("live", consumer, ACTION)

    sandboxed = world.introspect(testing, "test").json()
    assert sandboxed["scopes"] == [ACTION] and sandboxed["sub"] == "pairwise"
    assert sandboxed["sandbox"] is True
    assert world.introspect(testing, "live").json() == {"active": False}
    assert world.introspect(secret, "test").json() == {"active": False}
    assert world.introspect(secret, "live").json() == {"active": False}


def test_bearer_data_needs_its_scope_and_an_active_app(world):
    consumer = world.application("contacts:read")
    path = "/api/v1/me/contacts"
    headers = world.token("t", consumer, "openid", "contacts:read")
    assert world.client.get(path, headers=headers).is_success
    used = developers.last_used(world.db, world.sender, [consumer["client_id"]])
    assert used and world.client.get(path, headers=headers).is_success
    assert developers.last_used(world.db, world.sender, [consumer["client_id"]]) == used
    assert world.client.get(path).status_code == 401
    missing = world.token("narrow", consumer, "openid")
    assert world.client.get(path, headers=missing).status_code == 403
    assert world.client.get("/api/v1/me/card", headers=headers).status_code == 403
    world.db.web_apps.update_one({}, {"$set": {"status": "suspended"}})
    assert world.client.get(path, headers=headers).status_code == 403


def test_production_refuses_sandbox_tokens(world):
    consumer = world.application("contacts:read", "messages:send")
    world.db.web_test_tokens.insert_one(
        {
            "_id": consumer["_id"],
            "hash": digest("21test_x"),
            "expires_at": now() + timedelta(hours=1),
        }
    )
    test_client = world.token(
        "test", {"client_id": consumer["test_client_id"]}, "contacts:read"
    )
    for headers in (bearer("21test_x"), test_client):
        assert world.client.get("/api/v1/me/contacts", headers=headers).status_code in (
            401,
            403,
        )
        assert world.client.get(
            "/api/v1/sandbox/me/contacts", headers=headers
        ).is_success
    live = world.token("live", consumer, "contacts:read")
    assert (
        world.client.get("/api/v1/sandbox/me/contacts", headers=live).status_code == 401
    )


@pytest.fixture
def messaging(world):
    consumer = world.application("messages:send")
    template = str(uuid4())
    world.db.web_app_notice_templates.insert_one(
        {
            "_id": template,
            "app_id": consumer["_id"],
            "status": "approved",
            "text": "See you at {{time}}",
            "fields": {"time": {"type": "string"}},
        }
    )
    headers = world.token("t", consumer, "openid", "messages:send")

    def send(recipient, key=None, time="noon", headers=headers):
        return world.client.post(
            "/api/v1/messages",
            headers=headers,
            json={
                "template_id": template,
                "recipient": recipient,
                "values": {"time": time},
                "idempotency_key": str(key or uuid4()),
            },
        )

    return world, consumer, send


def test_message_is_queued_once_per_idempotency_key(messaging):
    world, consumer, send = messaging
    recipient = world.student("peer")
    key = uuid4()
    first = send("peer", key)
    assert first.status_code == 202 and send("peer", key).json() == first.json()
    assert send("peer", key, time="five").status_code == 409
    row = world.db.web_delivery_outbox.find_one()
    assert world.db.web_delivery_outbox.count_documents({}) == 1
    assert row["kind"] == "delegated_message" and row["subject"] == recipient
    assert row["from_user_id"] == world.sender and row["app_name"] == "Planner"
    assert row["text"] == "See you at noon"
    assert row["message_id"] == first.json()["id"]


@pytest.mark.parametrize("kind", ["app", "user", "unregistered"])
def test_blocked_or_unregistered_recipient_looks_accepted(messaging, kind):
    world, consumer, send = messaging
    recipient = world.student(
        "peer", **({"is_verified": False} if kind == "unregistered" else {})
    )
    if kind != "unregistered":
        blocked = consumer["_id"] if kind == "app" else world.sender
        world.db.user_blocks.insert_one(
            {"user_id": recipient, "blocked_kind": kind, "blocked_id": blocked}
        )
    response = send("peer")
    assert response.status_code == 202 and response.json()["status"] == "accepted"
    assert world.db.web_delivery_outbox.count_documents({}) == 0
    assert world.db.delegated_messages.find_one()["status"] == "blocked"


def test_recipient_and_sender_daily_limits(messaging):
    world, consumer, send = messaging
    for _ in range(3):
        assert send("peer").status_code == 202
    assert send("peer").json()["code"] == "limit_per_recipient"
    for index in range(7):
        assert send(f"other{index}").status_code == 202
    assert send("another").json()["code"] == "limit_per_sender"


def test_app_daily_limit_covers_all_senders(messaging):
    world, consumer, send = messaging
    world.db.delegated_quotas.insert_one(
        {"_id": f"{consumer['_id']}:{now():%Y-%m-%d}", "count": 100}
    )
    response = send("peer")
    assert response.status_code == 429 and response.json()["code"] == "limit_per_app"


def test_paused_sender_and_missing_scope(messaging):
    world, consumer, send = messaging
    narrow = world.token("narrow", consumer, "openid")
    assert send("peer", headers=narrow).status_code == 403
    world.db.notification_pauses.insert_one(
        {"_id": world.sender, "until": None, "resolved_by": None}
    )
    assert send("peer").json()["code"] == "sender_paused"


def action_body(**extra):
    return {
        "name": "book",
        "titles": dict.fromkeys(LANGS, "Book a room"),
        "descriptions": dict.fromkeys(LANGS, "Books a room for you"),
        **extra,
    }


def test_actions_and_keys_lifecycle(world):
    client = world.client
    client.post("/api/login", json=signed(True))
    mine = world.application(owner=world.sender)
    theirs = world.application()
    path = f"/api/apps/{mine['_id']}"
    assert client.get(f"/api/apps/{theirs['_id']}/actions").status_code == 404

    created = client.post(path + "/actions", json=action_body(slug="rooms"))
    assert created.status_code == 201 and created.json()["id"] == ACTION
    assert created.json()["status"] == "draft"
    renamed = client.post(path + "/actions", json=action_body(slug="other", name="x2"))
    assert renamed.json()["code"] == "slug_locked"
    submitted = client.patch(f"{path}/actions/{ACTION}", json={"submit": True})
    assert submitted.json()["status"] == "pending"
    world.db.app_actions.update_one({}, {"$set": {"status": "approved"}})
    assert client.patch(f"{path}/actions/{ACTION}", json={}).status_code == 409
    missing = action_body()
    del missing["titles"]["tg"]
    assert client.post(path + "/actions", json=missing).status_code == 422

    key = client.post(path + "/keys", json={"mode": "live"}).json()
    listed = client.get(path + "/keys").json()["items"]
    assert key["key"].startswith(key["prefix"]) and "key" not in listed[0]
    assert key["key"] not in str(world.db.app_api_keys.find_one())
    assert client.delete(f"{path}/keys/{key['id']}").status_code == 204
    assert world.introspect(key["key"], "t").status_code == 401


def test_only_the_docs_client_manages_apps(world):
    docs = {"client_id": "21id-docs"}
    consumer = world.application()
    world.token("docs", docs, "openid", "apps:manage", user=world.developer)
    world.token("plain", docs, "openid", user=world.developer)
    world.token("other", consumer, "apps:manage", user=world.developer)
    world.db.user.insert_one(
        {"_id": world.developer, "nickname": "dev", "is_verified": True}
    )
    listed = world.client.get("/api/v1/apps", headers=bearer("docs"))
    assert [row["id"] for row in listed.json()] == [consumer["_id"]]
    for token in ("plain", "other"):
        assert world.client.get("/api/v1/apps", headers=bearer(token)).status_code == (
            403
        )


def test_registration_checks_reasons_and_permissions(world):
    client = world.client
    client.post("/api/login", json=signed(True))
    data = registration(client_type="confidential", device_flow=True)
    assert client.post("/api/apps", json={**data, "scope_reasons": {}}).status_code == (
        422
    )
    manage = {
        **data,
        "scopes": [*data["scopes"], "apps:manage"],
        "scope_reasons": {**data["scope_reasons"], "apps:manage": "x"},
    }
    assert client.post("/api/apps", json=manage).status_code == 422
    row = client.post("/api/apps", json=data).json()
    assert row["scope_reasons"] == data["scope_reasons"] and row["device_flow"]
    secret = client.post(
        f"/api/apps/{row['id']}/secret", json={"environment": "test"}
    ).json()
    assert secret["client_id"] == row["test_client_id"]
    assert secret["client_secret"] not in str(world.db.web_apps.find_one())


def test_cors_is_limited_to_the_docs_origin(world):
    preflight = {"Origin": DOCS, "Access-Control-Request-Method": "GET"}
    allowed = world.client.options("/api/v1/apps", headers=preflight)
    assert allowed.status_code == 204
    assert allowed.headers["access-control-allow-origin"] == DOCS
    for path, origin in (
        ("/api/v1/apps", "https://docs.21id.uz.evil.example"),
        ("/api/me", DOCS),
        ("/api/v1/actions/introspect", DOCS),
    ):
        response = world.client.options(path, headers={**preflight, "Origin": origin})
        assert "access-control-allow-origin" not in response.headers


def test_approval_pins_the_reviewed_content(world):
    pending = world.application(status="pending")
    with pytest.raises(Stale):
        approve(world.db, app.state.hydra, pending["_id"], {"scopes": ["openid", "x"]})
    assert world.db.web_apps.find_one({"_id": pending["_id"]})["status"] == "pending"


def test_withdrawn_action_cannot_return(world):
    client = world.client
    client.post("/api/login", json=signed(True))
    mine = world.application(owner=world.sender, slug="rooms")
    path = f"/api/apps/{mine['_id']}/actions"
    client.post(path, json=action_body())
    world.db.app_actions.update_one(
        {}, {"$set": {"status": "rejected", "withdrawn_at": now()}}
    )
    assert client.get(path).json()["items"][0]["withdrawn_at"]
    again = client.patch(f"{path}/{ACTION}", json={"submit": True})
    assert again.json()["code"] == "action_withdrawn"
    assert client.post(path, json=action_body()).status_code == 409


def test_edit_keeps_slug_managers_and_icon(world, monkeypatch):
    client = world.client
    client.post("/api/login", json=signed(True))
    mine = world.application(owner=world.sender, status="pending")
    manager = ObjectId()

    def meanwhile(state, row, *, edit=False):
        world.db.web_apps.update_one(
            {"_id": mine["_id"]},
            {"$set": {"slug": "rooms", "manager_ids": [manager], "icon": "new.jpg"}},
        )

    monkeypatch.setattr(developers, "provision", meanwhile)
    assert client.put(f"/api/apps/{mine['_id']}", json=registration()).is_success
    saved = world.db.web_apps.find_one({"_id": mine["_id"]})
    assert saved["slug"] == "rooms" and saved["icon"] == "new.jpg"
    assert saved["manager_ids"] == [manager] and saved["status"] == "pending"
    event = world.db.security_events.find_one({"action": "app.update"})
    assert "redirect_uri" in event["meta"]["fields"]
    assert "example.org" not in str(event["meta"])


@pytest.mark.parametrize(
    "value",
    [
        "пример.рф/вход",
        "xn--e1afmkfd.xn--p1ai",
        "1.2.3.4/login",
        "go to 10.0.0.1.",
        "2001:db8::1",
        "::1",
        "пример\u3002рф",
    ],
)
def test_links_in_any_form_are_refused(value):
    template = app_notifications.TemplateCreate(
        text="{{v}}", fields={"v": {"type": "string"}}
    )
    with pytest.raises(HTTPException):
        app_notifications.render(template, {"v": value})


@pytest.mark.parametrize("value", ["12:30:45", "version 1.5", "Room 3.14, 5.5кг"])
def test_ordinary_values_are_not_links(value):
    assert not app_notifications.URL_VALUE.search(value)


def test_pending_templates_are_capped(world, monkeypatch):
    monkeypatch.setattr(
        app_notifications, "transaction", lambda db, operation: operation(None)
    )
    client = world.client
    client.post("/api/login", json=signed(True))
    mine = world.application(owner=world.sender)
    path = f"/api/apps/{mine['_id']}/notification-templates"
    for index in range(5):
        assert client.post(path, json={"text": f"Hi {index}", "fields": {}}).is_success
    refused = client.post(path, json={"text": "Hi", "fields": {}})
    assert refused.json()["code"] == "too_many_templates"
    events = world.db.security_events
    assert events.count_documents({"action": "app.template.submit"}) == 5


def test_template_cap_is_checked_inside_the_transaction(world, monkeypatch):
    client = world.client
    client.post("/api/login", json=signed(True))
    mine = world.application(owner=world.sender)
    templates = world.db.web_app_notice_templates

    def after_others(db, operation):
        # Other submits commit between this request's start and its transaction.
        templates.insert_many(
            [
                {"_id": str(uuid4()), "app_id": mine["_id"], "status": "pending"}
                for _ in range(app_notifications.PENDING_LIMIT)
            ]
        )
        return operation(None)

    monkeypatch.setattr(app_notifications, "transaction", after_others)
    path = f"/api/apps/{mine['_id']}/notification-templates"
    refused = client.post(path, json={"text": "Hi", "fields": {}})
    assert refused.json()["code"] == "too_many_templates"
    assert templates.count_documents({}) == app_notifications.PENDING_LIMIT


def test_template_decision_needs_the_seen_content(world):
    client = world.client
    client.post("/api/login", json=signed(True))
    mine = world.application(owner=world.sender)
    row = client.post(
        f"/api/apps/{mine['_id']}/notification-templates",
        json={"text": "Hi", "fields": {}},
    ).json()
    app.state.settings.global_admin_ids = str(world.sender)
    path = f"/api/admin/notification-templates/{row['id']}/approve"
    world.db.web_app_notice_templates.update_one({}, {"$set": {"text": "Changed"}})
    stale = client.post(path, json={"revision": row["revision"]})
    assert stale.status_code == 409 and stale.json()["code"] == "revision_changed"
    queue = client.get("/api/admin/notification-templates?status=pending").json()
    assert client.post(path, json={"revision": queue[0]["revision"]}).is_success


def test_disruptive_actions_need_a_recent_sign_in(world):
    client = world.client
    client.post("/api/login", json=signed(True))
    mine = world.application(owner=world.sender)
    path = f"/api/apps/{mine['_id']}/keys"
    set_proof(world.db, timedelta(minutes=10))
    old = client.post(path, json={"mode": "test"})
    assert old.status_code == 428 and old.json()["code"] == "recent_sign_in_required"
    assert client.delete(f"{path}/{uuid4()}").status_code == 428

    world.db.user.insert_one(
        {"_id": world.developer, "nickname": "dev", "is_verified": True}
    )
    theirs = world.application()
    docs = {"client_id": "21id-docs"}
    for name, ext in (
        ("fresh", {"auth_time": int(now().timestamp()) - 60}),
        ("stale", {"auth_time": int(now().timestamp()) - 31 * 86400}),
        ("unknown", {}),
    ):
        world.token(name, docs, "apps:manage", user=world.developer, ext=ext)
    path = f"/api/v1/apps/{theirs['_id']}/keys"
    # Without the tap in Telegram even a fresh sign-in makes no key.
    refused = client.post(path, json={"mode": "test"}, headers=bearer("fresh"))
    assert refused.json()["code"] == "confirmation_required"
    record_confirmation(world.db, "token:21id-docs", world.developer, "keys")
    for name, status in (("fresh", 201), ("stale", 428), ("unknown", 428)):
        response = client.post(path, json={"mode": "test"}, headers=bearer(name))
        assert response.status_code == status


def registration(**extra):
    return {
        "name": "Atlas",
        "description": "Maps",
        "url": "https://example.org",
        "domain": "example.org",
        "redirect_uri": "https://example.org/callback",
        "privacy_url": "https://example.org/privacy",
        "tos_url": "https://example.org/terms",
        "scopes": ["openid", "profile", "email"],
        "scope_reasons": {"email": "Send receipts"},
        **extra,
    }
