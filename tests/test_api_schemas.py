"""The documented response models match what the API really answers."""

from uuid import uuid4

import pytest
from pydantic import TypeAdapter

from web21 import api_schemas as shape
from web21 import campuses_public, developers
from web21.campuses_public import Campuses
from web21.main import app
from web21.sessions import now, record_confirmation

from .test_api import catalog as catalog
from .test_api import client as client
from .test_login import signed
from .test_platform import ACTION, action_body, bearer
from .test_platform import messaging as messaging
from .test_platform import world as world

DOCUMENTED = ("/api/v1/", "/api/public/")


def operations():
    for route_path, item in app.openapi()["paths"].items():
        if route_path.startswith(DOCUMENTED):
            for method, operation in item.items():
                yield method, route_path, operation


def test_every_success_answer_has_a_schema_and_an_example():
    for method, path, operation in operations():
        success = [s for s in operation["responses"] if s.startswith("2")]
        for status in success:
            if status == "204":
                continue
            media = operation["responses"][status]["content"]["application/json"]
            assert media["schema"], f"{method} {path}"
            assert media["schema"].get("type") == "null" or "example" in media, path


def test_examples_match_their_models():
    for model, example in shape.EXAMPLES.items():
        model.model_validate(example)
    Campuses.model_validate(campuses_public.EXAMPLE)


def check(response, model, status=200):
    """The answer has exactly the documented fields and types."""
    assert response.status_code == status, response.text
    TypeAdapter(model).validate_python(response.json(), strict=False)
    return response.json()


def test_student_data_and_sandbox(world):
    scopes = (
        "directory:read",
        "contacts:read",
        "communities:read",
        "card:read",
        "school:read",
    )
    consumer = world.application(*scopes, ACTION)
    headers = world.token("t", consumer, "openid", *scopes)
    world.student("peer", campus={"short_name": "TAS"}, parallel="Core program")
    world.db.chat.insert_one({"community_id": "c", "title": "Chat"})
    world.db.user.update_one({"_id": world.sender}, {"$set": {"communities": ["c"]}})
    get = world.client.get
    page = check(get("/api/v1/directory", headers=headers), shape.ApiStudentPage)
    assert page["items"]
    check(get("/api/v1/me/contacts", headers=headers), shape.ApiContacts)
    assert check(get("/api/v1/me/communities", headers=headers), shape.Communities)[
        "items"
    ]
    check(get("/api/v1/me/card", headers=headers), shape.MyCard)
    world.db.web_cards.insert_one(
        {
            "_id": world.sender,
            "student_id": "00000001",
            "document": "DTST000001",
            "issued_at": now(),
        }
    )
    assert check(get("/api/v1/me/card", headers=headers), shape.MyCard)["card"]
    check(get("/api/v1/me/school", headers=headers), shape.SchoolData)

    test = world.token(
        "test", {"client_id": consumer["test_client_id"]}, *scopes, "messages:send"
    )
    world.db.web_apps.update_one(
        {"_id": consumer["_id"]}, {"$push": {"scopes": "messages:send"}}
    )
    for path, model in (
        ("students", shape.SandboxStudents),
        ("directory", shape.ApiStudentPage),
        ("me/contacts", shape.ApiContacts),
        ("me/communities", shape.Communities),
        ("me/card", shape.MyCard),
        ("me/school", shape.SchoolData),
    ):
        check(get("/api/v1/sandbox/" + path, headers=test), model)
    template = str(uuid4())
    world.db.web_app_notice_templates.insert_one(
        {
            "_id": template,
            "app_id": consumer["_id"],
            "status": "approved",
            "text": "Hi",
            "fields": {},
        }
    )
    check(
        world.client.post(
            "/api/v1/sandbox/messages",
            headers=test,
            json={
                "template_id": template,
                "recipient": "testanna",
                "values": {},
                "idempotency_key": str(uuid4()),
            },
        ),
        shape.SandboxAccepted,
        202,
    )

    provider = world.application()
    world.action(provider)
    secret = world.key(provider)
    world.token("a", consumer, "openid", ACTION)
    assert check(world.introspect(secret, "a"), shape.Introspection)["active"]
    check(world.introspect(secret, "unknown"), shape.Introspection)
    check(world.introspect("21key_live_no", "a"), shape.ApiError, 401)

    check(get("/api/v1/me/contacts"), shape.ApiError, 401)
    narrow = world.token("narrow", consumer, "openid")
    check(get("/api/v1/me/contacts", headers=narrow), shape.ApiError, 403)
    check(get("/api/v1/directory?limit=0", headers=headers), shape.ApiError, 422)
    check(get("/api/v1/directory?limit=x", headers=headers), shape.DetailError, 422)


def test_message_answers_and_limits(messaging):
    world, consumer, send = messaging
    key = uuid4()
    check(send("peer", key), shape.Accepted, 202)
    check(send("peer", key, time="five"), shape.ApiError, 409)
    check(send("peer", time=1), shape.DetailError, 422)
    send("peer"), send("peer")
    check(send("peer"), shape.ApiError, 429)


def test_console_answers(world, monkeypatch):
    monkeypatch.setattr(developers, "provision", lambda *a, **k: None)
    monkeypatch.setattr(developers, "check_scopes", lambda *a, **k: None)
    world.db.user.insert_one(
        {"_id": world.developer, "nickname": "dev", "is_verified": True}
    )
    world.student("tester", telegram_id=5)
    world.token(
        "docs",
        {"client_id": "21id-docs"},
        "apps:manage",
        user=world.developer,
        ext={"auth_time": int(now().timestamp())},
    )
    world.token("old", {"client_id": "21id-docs"}, "apps:manage", user=world.developer)
    # The tap in Telegram that keys and secrets take.
    record_confirmation(world.db, "token:21id-docs", world.developer, "keys")

    def call(method, path, status=200, model=None, token="docs", **kwargs):
        response = world.client.request(
            method, "/api/v1/apps" + path, headers=bearer(token), **kwargs
        )
        if model:
            return check(response, model, status)
        assert response.status_code == status, response.text
        assert status == 204 or response.json() is None

    registration = {
        "name": "Planner",
        "description": "Rooms",
        "url": "https://example.org/",
        "domain": "example.org",
        "redirect_uri": "https://example.org/cb",
        "privacy_url": "https://example.org/p",
        "tos_url": "https://example.org/t",
        "scopes": ["openid"],
        "client_type": "confidential",
    }
    row = call("POST", "", 201, model=shape.App, json=registration)
    key = "/" + row["id"]
    call("PUT", key, json=registration)
    call("POST", key + "/testers", json={"nickname": "tester"})
    assert call("GET", "", model=list[shape.App])[0]["testers"]
    call(
        "POST", key + "/secret", model=shape.ClientSecret, json={"environment": "test"}
    )
    call(
        "POST",
        key + "/secret",
        428,
        shape.ApiError,
        token="old",
        json={"environment": "test"},
    )
    call("GET", key + "/consent-preview", model=shape.ConsentPreview)
    call("POST", key + "/test-token", model=shape.TestToken)

    app.state.settings.mini_hosting_domain = "apps.example.org"
    app.state.settings.mini_apps_host_ips = "192.0.2.10"
    call("GET", key + "/mini", model=shape.MiniSettings)
    world.db.web_apps.update_one(
        {"_id": row["id"]},
        {
            "$set": {
                "mini": {
                    "source": "hosted",
                    "url": "",
                    "slug": "rooms",
                    "scopes": ["openid"],
                    "scope_reasons": {},
                    "optional_scopes": [],
                    "status": "draft",
                }
            }
        },
    )
    assert call("GET", key + "/mini", model=shape.MiniSettings)["mini"]
    domain = {"domain": "rooms.example.org"}
    call("POST", key + "/domains", model=shape.DomainView, json=domain)
    assert call("GET", key + "/domains", model=shape.Domains)["items"]
    monkeypatch.setattr("web21.mini_domains.lookup", lambda *a: [])
    call(
        "POST",
        key + "/domains/rooms.example.org/verify",
        model=shape.DomainView,
    )
    call("DELETE", key + "/domains/rooms.example.org", 204)

    call(
        "POST",
        key + "/actions",
        201,
        shape.ActionView,
        json=action_body(slug="rooms"),
    )
    call("PATCH", f"{key}/actions/{ACTION}", model=shape.ActionView, json={})
    assert call("GET", key + "/actions", model=shape.Actions)["items"]
    call("POST", key + "/actions", 409, shape.ApiError, json=action_body())
    made = call("POST", key + "/keys", 201, shape.NewKeyView, json={"mode": "test"})
    assert call("GET", key + "/keys", model=shape.Keys)["items"]
    call("DELETE", f"{key}/keys/{made['id']}", 204)
    assert call("GET", key + "/message-limits", model=shape.MessageLimits)

    world.db.web_apps.update_one({"_id": row["id"]}, {"$set": {"status": "approved"}})
    templates = key + "/notification-templates"
    notice = {"text": "At {{time}}", "fields": {"time": {"type": "string"}}}
    monkeypatch.setattr(
        "web21.app_notifications.transaction", lambda db, run: run(None)
    )
    call("POST", templates, model=shape.NoticeTemplate, json=notice)
    assert call("GET", templates, model=list[shape.NoticeTemplate])
    call("GET", "/" + str(uuid4()) + "/keys", 404, shape.DetailError)
    call("GET", "", 401, shape.ApiError, token="nobody")


@pytest.mark.parametrize("seeded", [False, True])
def test_public_answers(client, monkeypatch, seeded):
    app.state.campuses_cache = None
    settings = app.state.settings
    settings.docs_origin = "https://docs.21id.uz"
    settings.mini_public_origin = "https://21id.uz"
    settings.mini_issuer = "https://app.21id.uz"
    settings.mini_hosting_domain = "apps.example.org"
    if seeded:
        app.state.db.web_apps.insert_one(
            {
                "_id": str(uuid4()),
                "owner": app.state.db.user.find_one()["_id"],
                "status": "approved",
                "name": "Rooms",
                "mini": {"status": "approved", "source": "hosted", "slug": "rooms"},
            }
        )
    check(client.get("/api/public/campuses"), Campuses)
    listed = check(client.get("/api/public/mini-apps"), shape.PublicMiniApps)
    assert bool(listed["items"]) is seeded


def test_peer_action_slot_is_shared_with_the_bot(client, monkeypatch):
    """A slot the bot has reserved counts against the web's daily limit."""
    from .test_directory import MemoryRedis, student

    redis = MemoryRedis()
    monkeypatch.setattr(app.state, "redis", redis, raising=False)
    monkeypatch.setattr(app.state, "synthetic_demo", True, raising=False)
    db = app.state.db
    assert client.post("/api/login", json=signed(True)).is_success
    uid = db.user.find_one()["_id"]
    student(db, "alice")
    db.peer_actions.insert_many(
        [{"_id": str(n), "from_user_id": uid, "created_at": now()} for n in range(19)]
    )
    path = "/api/students/alice/actions"
    quota = f"rl:peer-quota:{uid}"
    redis.incr(quota)  # The bot is between reserving the last slot and inserting.
    assert client.post(path, json={"kind": "notify"}).status_code == 429
    redis.decr(quota)
    assert client.post(path, json={"kind": "notify"}).status_code == 202
    assert redis.values[quota][0] == 0
    assert db.peer_actions.count_documents({}) == 20
