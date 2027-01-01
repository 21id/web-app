"""Mini-apps: review, consent, launch, sessions, gateway and domains. Synthetic only."""

import asyncio
import base64
import os
import threading
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs
from uuid import uuid4

import httpx
import pytest
from bson import ObjectId
from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError

from web21 import developers, mini_apps, mini_domains, mini_launch, mini_runtime, school
from web21.main import app
from web21.sessions import now, record_confirmation

from .proofs import drop_proof
from .test_api import client as client
from .test_login import signed

RUNTIME = {"Authorization": "Bearer runtime-secret"}
SCOPES = ("openid", "profile", "school:read", "contacts:read", "s21:campus")


def seed():
    return base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")


class FakeRedis:
    def __init__(self):
        self.values = {}

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.values:
            return None
        self.values[key] = value
        return True

    def get(self, key):
        return self.values.get(key)

    def incr(self, key):
        self.values[key] = int(self.values.get(key, 0)) + 1
        return self.values[key]

    def expire(self, key, seconds):
        pass

    def eval(self, script, keys, key, window):
        """`onboarding.SPEND`: count one use and return the total."""
        return self.incr(key)

    def delete(self, key):
        self.values.pop(key, None)


class World:
    def __init__(self, client):
        self.client = client
        self.db = app.state.db
        self.tokens = {}
        self.me = self.db.user.find_one()["_id"]
        self.developer = ObjectId()
        self.redis = app.state.redis = FakeRedis()
        settings = app.state.settings
        settings.mini_runtime_token = "runtime-secret"
        settings.mini_launch_private_key = seed()
        settings.mini_launch_previous_public_keys = ""
        settings.mini_issuer = "https://app.21id.uz"
        settings.mini_hosting_domain = "21app.uz"
        settings.mini_apps_host_ips = "203.0.113.10"
        settings.mini_host_url = ""
        settings.cli_client_id = "21id-cli"
        settings.docs_client_id = "21id-docs"
        settings.mini_public_origin = "https://21id.uz"
        app.state.hydra = httpx.Client(
            transport=httpx.MockTransport(self.hydra), base_url="https://hydra"
        )

    def hydra(self, request):
        if request.url.path == "/admin/oauth2/introspect":
            token = parse_qs(request.content.decode())["token"][0]
            return httpx.Response(200, json=self.tokens.get(token, {"active": False}))
        return httpx.Response(204 if request.method == "DELETE" else 200, json=[])

    def token(self, client_id, *scopes, user=None):
        value = str(uuid4())
        self.tokens[value] = {
            "active": True,
            "token_use": "access_token",
            "client_id": client_id,
            "sub": str(user or self.me),
            "scope": " ".join(scopes),
        }
        return value

    def app(self, *scopes, status="approved", owner=None, mini=None, **extra):
        key = str(uuid4())
        slug = "app" + key[:8]
        self.db.web_apps.insert_one(
            {
                "_id": key,
                "client_id": key,
                "owner": owner or self.developer,
                "status": status,
                "name": "Planner",
                "description": "Plans",
                "scopes": ["openid", "profile"],
                "mini": {
                    "source": "hosted",
                    "url": "",
                    "slug": slug,
                    "scopes": ["openid", *scopes],
                    "scope_reasons": {s: "needed" for s in scopes},
                    "status": "approved",
                    **(mini or {}),
                },
                **extra,
            }
        )
        return key

    def launch(self, key, **body):
        self.redis.values.clear()
        return self.client.post(f"/api/mini-apps/{key}/launch", json=body)

    def consent(self, key, *scopes):
        response = self.client.post(
            f"/api/mini-apps/{key}/consent", json={"scopes": list(scopes)}
        )
        assert response.status_code == 204, response.text

    def exchange(self, key, data):
        return self.client.post(
            "/api/internal/mini/session",
            json={"app_id": key, "launch_data": data},
            headers=RUNTIME,
        )

    def session(self, key):
        response = self.exchange(key, self.launch(key).json()["data"])
        assert response.status_code == 200, response.text
        return response.json()["session"]

    def call(self, key, api, method, session=None, params=None, fresh=True):
        if fresh:
            self.redis.values.clear()
        return self.client.post(
            "/api/internal/mini/call",
            json={
                "app_id": key,
                "session": session,
                "api": api,
                "method": method,
                "params": params or {},
            },
            headers=RUNTIME,
        )


@pytest.fixture
def world(client, monkeypatch):
    rows = {
        key: {
            "id": key,
            "locked": key in ("openid", "profile"),
            "titles": {"en": key.title(), "ru": "Ru " + key},
        }
        for key in (*SCOPES, "apps:manage", "school:students:read", "offline_access")
    }
    monkeypatch.setattr(developers, "catalog", lambda state, lang="en": rows)
    asyncio.run(mini_apps.indexes(app.state.db))
    result = World(client)
    assert client.post("/api/login", json=signed(True)).status_code == 200
    return result


@pytest.fixture
def upstream(monkeypatch):
    seen = []

    def fetch(state, path, params=None, **_):
        seen.append((path, params))
        return {"path": path, "level": 7}

    monkeypatch.setattr(school, "fetch", fetch)
    return seen


def admin(world):
    app.state.settings.global_admin_ids = str(world.me)


def test_settings_review_and_stale_revision(world):
    key = world.app(owner=world.me)
    world.db.web_apps.update_one({"_id": key}, {"$unset": {"mini": ""}})
    url = f"/api/apps/{key}/mini"
    body = {
        "source": "external",
        "url": "https://planner.example.com/",
        "slug": "planner",
        "scopes": ["openid", "school:read"],
        "scope_reasons": {"school:read": "show projects"},
    }
    for bad in (
        {"url": "https://id.21id.uz/x"},
        {"url": "http://planner.example.com/"},
        {"slug": "deploy"},
        {
            "scopes": ["school:students:read"],
            "scope_reasons": {"school:students:read": "x"},
        },
        {"scope_reasons": {}},
    ):
        assert world.client.put(url, json=body | bad).status_code == 422, bad
    saved = world.client.put(url, json=body).json()
    assert saved["mini"]["status"] == "draft"
    offered = {s["id"] for s in saved["available_scopes"]}
    assert not offered & {"school:students:read", "apps:manage"}
    first = world.client.post(url + "/submit").json()["mini"]["revision"]
    admin(world)
    changed = body | {"url": "https://other.example.com/"}
    assert world.client.put(url, json=changed).json()["mini"]["status"] == "draft"
    world.client.post(url + "/submit")
    decide = f"/api/admin/mini-apps/{key}/decision"
    stale = world.client.post(decide, json={"decision": "approve", "revision": first})
    assert stale.json()["code"] == "revision_changed"
    item = world.client.get("/api/admin/mini-apps?status=pending").json()["items"][0]
    assert world.client.post(
        decide, json={"decision": "approve", "revision": item["mini"]["revision"]}
    ).is_success
    public = world.client.get("/api/public/mini-apps")
    assert [i["url"] for i in public.json()["items"]] == [changed["url"]]
    assert public.headers["Access-Control-Allow-Origin"] == "https://21id.uz"
    assert public.json()["items"][0]["author"] is None


def test_non_owner_cannot_manage(world):
    key = world.app()
    for method, path, body in (
        ("get", "mini", None),
        ("put", "mini", {"source": "hosted", "slug": "stolen", "scopes": []}),
        ("post", "mini/submit", None),
        ("get", "mini/api-logs", None),
        ("get", "domains", None),
        ("post", "domains", {"domain": "example.com"}),
    ):
        response = world.client.request(method, f"/api/apps/{key}/{path}", json=body)
        assert response.status_code == 404, (method, path)
    assert world.client.get("/api/admin/mini-apps").status_code == 403


def test_hidden_and_suspended_apps_are_closed(world):
    hidden = world.app(mini={"hidden": True})
    suspended = world.app(status="suspended")
    draft = world.app(mini={"status": "draft"})
    own_draft = world.app(owner=world.me, mini={"status": "draft"})
    for key in (hidden, suspended, draft):
        assert world.launch(key).status_code == 404
    items = world.client.get("/api/mini-apps").json()["items"]
    assert [(i["id"], i["test"]) for i in items] == [(own_draft, True)]
    assert world.client.get("/api/public/mini-apps").json()["items"] == []
    data = world.launch(own_draft).json()["data"]
    assert world.exchange(own_draft, data).json()["user"]["sandbox"] is True


def test_consent_needed_then_revoked(world):
    key = world.app("contacts:read")
    refused = world.launch(key, lang="ru")
    assert refused.status_code == 409
    assert refused.json()["code"] == "consent_required"
    assert refused.json()["scopes"] == [
        {
            "id": "contacts:read",
            "title": "Ru contacts:read",
            "description": "",
            "sensitive": False,
            "reason": "needed",
            "locked": True,
        }
    ]
    stale = world.client.post(f"/api/mini-apps/{key}/consent", json={"scopes": []})
    assert stale.status_code == 409
    world.consent(key, "contacts:read")
    session = world.session(key)
    assert world.call(key, "21id", "contacts", session).status_code == 200
    assert world.call(key, "21id", "communities", session).status_code == 403
    listed = world.client.get("/api/mini-apps/consents").json()["items"]
    assert [g["id"] for g in listed] == [key]
    pending = world.launch(key).json()["data"]
    assert world.client.delete(f"/api/mini-apps/{key}/consent").status_code == 204
    assert world.call(key, "21id", "contacts", session).status_code == 401
    assert world.exchange(key, pending).status_code == 401
    assert world.launch(key).status_code == 409


def test_revoking_ends_the_remembered_sign_in_consent_or_changes_nothing(world):
    key = world.app("contacts:read")
    world.consent(key, "contacts:read")
    seen = []
    answers = iter([503, 204])

    def hydra(request):
        seen.append((request.method, dict(request.url.params)))
        return httpx.Response(next(answers))

    app.state.hydra = httpx.Client(
        transport=httpx.MockTransport(hydra), base_url="https://hydra"
    )
    path = f"/api/mini-apps/{key}/consent"
    assert world.client.delete(path).status_code == 502
    assert world.launch(key).status_code == 200
    assert world.client.delete(path).status_code == 204
    assert seen[-1] == ("DELETE", {"subject": str(world.me), "client": key})
    assert world.launch(key).status_code == 409


def test_declined_optional_permission_is_not_shared(world):
    key = world.app(
        "profile", "contacts:read", mini={"optional_scopes": ["contacts:read"]}
    )
    path = f"/api/mini-apps/{key}/consent"
    asked = ["contacts:read", "profile"]
    # A required permission cannot be declined; a list the student did not see is refused.
    for body in (
        {"scopes": [], "asked": asked},
        {"scopes": ["profile"], "asked": ["profile"]},
    ):
        assert world.client.post(path, json=body).status_code == 409
    accepted = world.client.post(path, json={"scopes": ["profile"], "asked": asked})
    assert accepted.status_code == 204, accepted.text
    session = world.session(key)
    assert world.call(key, "21id", "contacts", session).status_code == 403
    # Allowing it later, then declining again, ends the wider session.
    world.consent(key, *asked)
    wider = world.session(key)
    assert world.call(key, "21id", "contacts", wider).status_code == 200
    world.client.post(path, json={"scopes": ["profile"], "asked": asked})
    assert world.call(key, "21id", "contacts", wider).status_code == 401


def test_stored_partial_consent_is_asked_once_and_grants_grow(world):
    key = world.app("profile", "contacts:read", "communities:read")
    world.db.web_apps.update_one(
        {"_id": key}, {"$set": {"special_scopes": ["school:students:read"]}}
    )
    # An answer from the time when everything but the profile started unticked.
    world.db.mini_consents.insert_one(
        {
            "_id": "old",
            "app_id": key,
            "user_id": world.me,
            "scopes": ["profile"],
            "asked": ["communities:read", "contacts:read", "profile"],
            "granted_at": now(),
        }
    )
    refused = world.launch(key)
    assert refused.status_code == 409
    # The administrator's grant is never put to the student.
    assert [(s["id"], s["locked"]) for s in refused.json()["scopes"]] == [
        ("communities:read", True),
        ("contacts:read", True),
        ("profile", True),
    ]
    assert world.client.get("/api/mini-apps").json()["items"][0]["consent"] == (
        "required"
    )
    world.consent(key, "communities:read", "contacts:read", "profile")
    assert world.launch(key).status_code == 200
    assert world.launch(key).status_code == 200

    world.db.web_apps.update_one(
        {"_id": key}, {"$push": {"mini.scopes": "school:read"}}
    )
    assert world.launch(key).status_code == 409


def test_making_a_permission_required_asks_and_optional_never_widens(world):
    key = world.app("contacts:read", mini={"optional_scopes": ["contacts:read"]})
    path = f"/api/mini-apps/{key}/consent"
    declined = {"scopes": [], "asked": ["contacts:read"]}
    assert world.client.post(path, json=declined).status_code == 204
    assert world.call(key, "21id", "contacts", world.session(key)).status_code == 403
    world.db.web_apps.update_one({"_id": key}, {"$set": {"mini.optional_scopes": []}})
    assert world.launch(key).status_code == 409
    # Walking away stores nothing, and the next launch asks the same.
    assert world.launch(key).status_code == 409
    world.consent(key, "contacts:read")
    world.db.web_apps.update_one(
        {"_id": key}, {"$set": {"mini.optional_scopes": ["contacts:read"]}}
    )
    assert world.launch(key).status_code == 200


def test_login_only_app_opens_at_once_and_launch_is_bound(world):
    key, other = world.app(), world.app()
    launched = world.launch(key).json()
    assert launched["url"].endswith(".21app.uz/")
    keys = world.client.get(mini_launch.JWKS_PATH).json()["keys"]
    claims = mini_launch.verify(
        app.state.settings, launched["data"], audience=key, at=now().timestamp()
    )
    assert claims["sub"] == str(world.me) and claims["nickname"] == "student"
    assert claims["campus"] == "TAS" and claims["wave"] == "Alpha"
    assert claims["exp"] - claims["iat"] == 300 and "name" not in claims
    assert (
        mini_launch.verify(
            app.state.settings, launched["data"], audience=key, at=claims["exp"]
        )
        is None
    )
    assert world.exchange(other, launched["data"]).status_code == 401
    assert world.exchange(key, launched["data"]).status_code == 200
    assert world.exchange(key, launched["data"]).status_code == 401

    # A retired key still verifies until it is dropped from the list.
    old = world.launch(key).json()["data"]
    app.state.settings.mini_launch_private_key = seed()
    assert world.exchange(key, old).status_code == 401
    app.state.settings.mini_launch_previous_public_keys = keys[0]["x"]
    assert world.exchange(key, old).status_code == 200
    assert len(world.client.get(mini_launch.JWKS_PATH).json()["keys"]) == 2


def test_expired_launch_is_refused(world, monkeypatch):
    key = world.app()
    monkeypatch.setattr(mini_launch, "LIFETIME", -1)
    assert world.exchange(key, world.launch(key).json()["data"]).status_code == 401


def test_suspension_recovery_and_relink_end_sessions(world):
    key = world.app()
    session = world.session(key)
    assert world.call(key, "21id", "me", session).json()["nickname"] == "student"
    world.db.user.update_one({"_id": world.me}, {"$set": {"telegram_id": 999}})
    assert world.call(key, "21id", "me", session).status_code == 401
    world.db.user.update_one({"_id": world.me}, {"$set": {"telegram_id": 123}})
    admin(world)
    assert world.client.post("/api/me/sessions/end").status_code == 200
    assert world.db.mini_sessions.count_documents({}) == 0
    world.client.cookies.clear()
    world.client.post("/api/login", json=signed(True, stamp=int(now().timestamp()) - 5))
    world.session(key)
    reason = {"reason": "broke the rules"}
    response = world.client.post(f"/api/apps/{key}/suspend", json=reason)
    assert response.status_code == 404  # Admin routes live under /api/admin.
    assert world.client.post(f"/api/admin/apps/{key}/suspend", json=reason).is_success
    assert world.db.mini_sessions.count_documents({}) == 0


def test_runtime_api_needs_its_token(world):
    key = world.app()
    for headers in ({}, {"Authorization": "Bearer wrong"}):
        response = world.client.get("/api/internal/mini/apps", headers=headers)
        assert response.status_code == 401
    app.state.settings.mini_runtime_token = ""
    assert (
        world.client.get(
            "/api/internal/mini/apps", headers={"Authorization": "Bearer "}
        ).status_code
        == 401
    )
    app.state.settings.mini_runtime_token = "runtime-secret"
    hosted = world.client.get("/api/internal/mini/apps", headers=RUNTIME).json()
    assert hosted["items"][0]["id"] == key


def test_direct_visit_token_must_belong_to_the_app(world):
    key, other = world.app("school:read"), world.app()

    def exchange(token):
        return world.client.post(
            "/api/internal/mini/session",
            json={"app_id": key, "access_token": token},
            headers=RUNTIME,
        )

    assert exchange(world.token(other, "openid")).status_code == 401
    ok = exchange(world.token(key, "openid", "school:read", "contacts:read"))
    assert ok.json()["user"]["scopes"] == ["openid", "school:read"]


def test_deploy_authorization(world):
    key = world.app(owner=world.me)

    def ask(token, target=key):
        return world.client.post(
            "/api/internal/mini/authorize",
            json={"access_token": token, "app_id": target, "action": "deploy"},
            headers=RUNTIME,
        )

    good = world.token("21id-cli", "openid", "apps:manage")
    world.tokens[good]["ext"] = {"auth_time": int(now().timestamp())}
    assert ask(good).json()["allowed"] is True
    assert ask(good, world.app()).json() == {
        "allowed": False,
        "user_id": str(world.me),
        "app": None,
    }

    def refusal(token):
        answer = ask(token)
        return answer.status_code, answer.json()["code"]

    # A good token without the right is told so; signing in again would not help it.
    assert refusal(world.token("21id-cli", "openid")) == (403, "insufficient_scope")
    assert refusal(world.token("other", "apps:manage")) == (403, "client_not_allowed")
    assert refusal("expired-or-unknown") == (401, "invalid_token")
    # The docs studio deploys under the same rules, the recent sign-in included.
    docs = world.token("21id-docs", "openid", "apps:manage")
    assert ask(docs).json()["code"] == "recent_sign_in_required"
    world.tokens[docs]["ext"] = {"auth_time": int(now().timestamp())}
    assert ask(docs).json()["allowed"] is True
    assert ask(docs, world.app()).json()["allowed"] is False
    assert refusal(world.token("21id-docs", "openid")) == (403, "insufficient_scope")


def test_edit_of_an_approved_app_waits_beside_the_live_one(world):
    key = world.app(
        owner=world.me,
        special_scopes=["school:students:read"],
        mini={"source": "external", "url": "https://old.example.com/", "slug": "live"},
    )
    admin(world)
    url = f"/api/apps/{key}/mini"
    decide = f"/api/admin/mini-apps/{key}/decision"
    body = {"source": "external", "url": "https://new.example.com/", "slug": "live"}

    def edit(**changes):
        return world.client.put(url, json=body | {"scopes": []} | changes).json()

    def granted():
        return world.db.web_apps.find_one({"_id": key}).get("special_scopes")

    def live():
        return world.client.get("/api/public/mini-apps").json()["items"][0]["url"]

    first = edit()["mini"]
    assert first["status"] == "approved" and first["url"] == "https://old.example.com/"
    assert first["change"]["url"] == body["url"]
    assert live() == "https://old.example.com/" and granted()
    second = edit(url="https://newer.example.com/")["mini"]["change"]
    stale = world.client.post(
        decide, json={"decision": "approve", "revision": first["change"]["revision"]}
    )
    assert stale.json()["code"] == "revision_changed"
    queue = world.client.get("/api/admin/mini-apps?status=pending").json()["items"]
    assert queue[0]["actions"] == ["approve", "reject"]
    rejected = {"decision": "reject", "reason": "broken page"}
    assert world.client.post(
        decide, json=rejected | {"revision": second["revision"]}
    ).is_success
    after = world.client.get(url).json()["mini"]
    assert after["change"] is None and after["review_reason"] == "broken page"
    assert live() == "https://old.example.com/" and granted()
    third = edit()["mini"]["change"]
    assert world.client.post(
        decide, json={"decision": "approve", "revision": third["revision"]}
    ).is_success
    assert live() == body["url"] and not granted()


def test_cli_token_manages_apps_like_the_docs_client(world, monkeypatch):
    monkeypatch.setattr(mini_domains, "lookup", lambda name, kind: [])
    key = world.app(owner=world.me)
    token = world.token("21id-cli", "apps:manage")
    cli = {"Authorization": "Bearer " + token}
    listed = world.client.get("/api/v1/apps", headers=cli).json()
    assert [row["mini"]["source"] for row in listed] == ["hosted"]
    added = world.client.post(
        f"/api/v1/apps/{key}/domains", json={"domain": "a.example.com"}, headers=cli
    )
    assert added.json()["status"] == "pending"
    # Secrets need a recent sign-in, as for the docs client.
    world.db.web_apps.update_one(
        {"_id": key},
        {
            "$set": {
                "client_type": "confidential",
                "test_enabled": True,
                "test_client_id": "test",
            }
        },
    )
    secret = world.client.post(
        f"/api/v1/apps/{key}/secret", json={"environment": "test"}, headers=cli
    )
    assert secret.status_code == 428
    other = {"Authorization": "Bearer " + world.token("x", "apps:manage")}
    assert world.client.get("/api/v1/apps", headers=other).status_code == 403


def test_hosting_proxy_checks_access_first(world, monkeypatch):
    seen = []
    app.state.settings.mini_host_url = "http://host:8080"
    app.state.settings.host_internal_token = "h" * 32

    def request(method, url, **options):
        seen.append((method, url, options))
        if url.endswith("/usage"):
            raise httpx.ConnectError("down")
        return httpx.Response(
            200, json={"items": []}, request=httpx.Request(method, url)
        )

    monkeypatch.setattr(httpx, "request", request)
    other, mine = world.app(), world.app(owner=world.me)
    base = f"/api/apps/{other}/mini"
    assert world.client.get(base + "/deployments").status_code == 404
    assert world.client.get(base + "/logs").status_code == 404
    assert not seen
    base = f"/api/apps/{mine}/mini"
    assert world.client.get(base + "/logs?after=3&limit=5").json() == {"items": []}
    assert seen[-1][1] == f"http://host:8080/internal/apps/{mine}/logs"
    assert seen[-1][2]["params"] == {"after": 3, "limit": 5}
    assert seen[-1][2]["headers"]["Authorization"] == "Bearer " + "h" * 32
    down = world.client.get(base + "/usage")
    assert down.status_code == 503 and down.json()["code"] == "hosting_unavailable"
    assert world.client.post(base + "/rollback", json={"version": 2}).status_code == 200
    drop_proof(world.db)
    stale = world.client.post(base + "/rollback", json={"version": 2})
    assert stale.status_code == 428


def test_own_data_and_special_scope(world, upstream):
    key = world.app("school:read")
    world.consent(key, "school:read")
    session = world.session(key)
    own = world.call(key, "school21", "xpHistory", session, {"limit": 5})
    assert own.json()["level"] == 7
    assert upstream[-1] == (
        "/v1/participants/student/experience-history",
        {"limit": 5, "offset": 0},
    )
    # No parameter can name another student without the grant.
    named = world.call(key, "school21", "projects", session, {"login": "other"})
    assert named.status_code == 422
    for token in (session, None):
        refused = world.call(key, "school21", "student", token, {"login": "other"})
        assert refused.status_code == 403
    admin(world)
    grant = {"scopes": ["school:students:read"], "reason": "statistics"}
    url = f"/api/admin/mini-apps/{key}/special-scopes"
    assert world.client.put(url, json=grant).status_code == 204
    found = world.call(key, "school21", "student", None, {"login": "Other"})
    assert found.status_code == 200 and upstream[-1][0] == "/v1/participants/other"
    world.db.web_apps.update_one({"_id": key}, {"$set": {"mini.status": "draft"}})
    again = world.call(key, "school21", "campuses", None)
    assert again.status_code == 403
    logs = list(world.db.mini_api_logs.find({"app_id": key}))
    assert {r["status"] for r in logs} == {200, 403, 422}
    assert not any("params" in r for r in logs)


def test_school21_limits(world, upstream):
    keys = []
    for _ in range(4):
        keys.append(world.app(special_scopes=["school:students:read"]))
    first, *rest = keys

    def call(key):
        return world.call(key, "school21", "campuses", fresh=False)

    import time

    assert call(first).status_code == 200
    again = call(first)
    assert again.json()["code"] == "school21_limited"
    assert again.json()["retry_after"] == 1
    assert [call(k).status_code for k in rest] == [200, 200, 429]
    plain = world.app("school:read")
    world.consent(plain, "school:read")
    session = world.session(plain)
    world.redis.values[f"mini:s21:day:{plain}:{int(time.time() // 86400)}"] = 5000
    spent = world.client.post(
        "/api/internal/mini/call",
        json={
            "app_id": plain,
            "session": session,
            "api": "school21",
            "method": "profile",
        },
        headers=RUNTIME,
    )
    assert spent.status_code == 429 and spent.json()["retry_after"] > 1


def test_report_once_and_resolve(world):
    key = world.app()
    for _ in range(2):
        world.redis.values.clear()
        response = world.client.post(
            f"/api/mini-apps/{key}/report", json={"reason": "asks passwords"}
        )
        assert response.status_code == 204
    admin(world)
    groups = world.client.get("/api/admin/reports").json()["mini_apps"]
    assert [(g["app_id"], g["count"]) for g in groups] == [(key, 1)]
    url = f"/api/admin/mini-apps/{key}/reports/resolve"
    assert world.client.post(url, json={"reason": "checked"}).status_code == 204
    assert world.client.post(url, json={"reason": "checked"}).status_code == 409


def test_domain_takeover(world, monkeypatch):
    records = {}
    monkeypatch.setattr(
        mini_domains, "lookup", lambda name, kind: records.get((name, kind), [])
    )
    mine = world.app(owner=world.me)
    other_owner = world.app(owner=world.me)
    base = f"/api/apps/{mine}/domains"
    for name in (
        "21id.uz",
        "evil.21id.uz",
        "x.21app.uz",
        "21-school.ru",
        "a.21-school.uz",
        "co.uk",
        "com.uz",
        "uz",
        "Bad_name.com",
        "127.0.0.1",
    ):
        response = world.client.post(base, json={"domain": name})
        assert response.status_code == 422, name
    claim = world.client.post(base, json={"domain": "Planner.Example.com."}).json()
    assert claim["domain"] == "planner.example.com"

    def verify():
        world.redis.values.clear()
        return world.client.post(f"{base}/planner.example.com/verify").json()

    assert verify()["error"] == "txt_missing"
    records[("_21id.planner.example.com", "TXT")] = [claim["txt_value"]]
    records[("planner.example.com", "A")] = ["203.0.113.10", "198.51.100.1"]
    assert verify()["error"] == "dns_mismatch"
    records[("planner.example.com", "A")] = ["203.0.113.10"]
    assert verify()["status"] == "verified"
    other = f"/api/apps/{other_owner}/domains"
    assert world.client.delete(f"{other}/planner.example.com").status_code == 404
    rival = world.client.post(other, json={"domain": "planner.example.com"}).json()

    def rival_verify():
        world.redis.values.clear()
        return world.client.post(f"{other}/planner.example.com/verify").json()

    # Without DNS control, or while the holder still proves it, the holder keeps it.
    assert rival_verify()["error"] == "txt_missing"
    proofs = records[("_21id.planner.example.com", "TXT")]
    proofs.append(rival["txt_value"])
    assert rival_verify()["error"] == "domain_taken"

    # An unproven claim blocks nobody.
    squat = {"domain": "squat.example.com"}
    assert world.client.post(other, json=squat).status_code == 200
    assert world.client.post(base, json=squat).status_code == 200

    # The new controller of the DNS takes the domain over.
    proofs.remove(claim["txt_value"])
    assert rival_verify()["status"] == "verified"
    holders = list(world.db.mini_domains.find({"domain": "planner.example.com"}))
    assert [h["app_id"] for h in holders] == [other_owner]

    # Failing for 7 days removes a verified domain, and leaves a trace.
    records.clear()
    assert rival_verify()["status"] == "failing"
    world.db.mini_domains.update_one(
        {"app_id": other_owner, "domain": "planner.example.com"},
        {
            "$set": {
                "failing_since": now() - timedelta(days=8),
                "checked_at": now() - timedelta(days=2),
            }
        },
    )
    mini_domains.reverify(app.state)
    assert not world.db.mini_domains.find_one({"domain": "planner.example.com"})
    removed = world.db.security_events.find({"action": "mini.domain.removed"})
    assert {e["meta"]["reason_code"] for e in removed} == {"replaced", "failing"}


def test_end_all_revokes_the_cli(world):
    seen = []

    def hydra(request):
        seen.append((request.method, request.url.path, dict(request.url.params)))
        return httpx.Response(204)

    app.state.hydra = httpx.Client(
        transport=httpx.MockTransport(hydra), base_url="https://hydra"
    )
    assert world.client.post("/api/me/sessions/end").status_code == 200
    assert (
        "DELETE",
        "/admin/oauth2/auth/sessions/consent",
        {"subject": str(world.me), "client": "21id-cli"},
    ) in seen


def test_cli_changes_need_a_recent_sign_in(world):
    key = world.app(owner=world.me)
    token = world.token("21id-cli", "apps:manage")

    def ask(action, age):
        world.tokens[token]["ext"] = {"auth_time": int(now().timestamp()) - age}
        return world.client.post(
            "/api/internal/mini/authorize",
            json={"access_token": token, "app_id": key, "action": action},
            headers=RUNTIME,
        )

    month = 31 * 86400
    for action in ("deploy", "rollback"):
        assert ask(action, 3600).json()["allowed"] is True
        assert ask(action, month).json()["code"] == "recent_sign_in_required"
    # Secrets also take a tap in Telegram for this CLI login.
    assert ask("secrets.write", 60).json()["code"] == "confirmation_required"
    record_confirmation(world.db, "token:21id-cli", world.me, "secrets")
    for action in ("secrets.write", "secrets.read"):
        assert ask(action, 3600).json()["allowed"] is True
    assert ask("read", month).json()["allowed"] is True
    outcomes = [
        e["outcome"]
        for e in world.db.security_events.find({"action": "mini.cli.authorize"})
    ]
    assert "denied" in outcomes and "ok" in outcomes


def test_a_used_short_name_is_never_released(world):
    key = world.app(owner=world.me, mini={"status": "draft", "slug": "first"})
    thief = world.app(owner=world.me, mini={"status": "draft", "slug": "thief"})
    mini_apps.backfill_slugs(world.db)

    def rename(app_id, slug):
        return world.client.put(
            f"/api/apps/{app_id}/mini",
            json={"source": "hosted", "slug": slug, "scopes": []},
        )

    assert rename(key, "second").status_code == 200
    assert rename(thief, "first").json()["code"] == "slug_taken"
    assert rename(key, "first").status_code == 200


def test_school21_protects_the_shared_account(world, upstream, monkeypatch):
    drafts = [
        world.app("school:read", owner=world.me, mini={"status": "draft"})
        for _ in range(2)
    ]
    sessions = []
    for key in drafts:
        world.consent(key, "school:read")
        sessions.append(world.session(key))
    world.redis.values.clear()

    def call(index):
        return world.call(
            drafts[index], "school21", "profile", sessions[index], fresh=False
        )

    assert call(0).status_code == 200
    assert call(1).status_code == 429  # Unlisted apps share one call a second.
    monkeypatch.setattr(mini_runtime, "SCHOOL_SLOTS", threading.Semaphore(0))
    world.redis.values.clear()
    assert call(0).json()["code"] == "school21_limited"
    assert len(upstream) == 1


def test_failed_school21_sign_in_is_not_retried_by_every_caller(monkeypatch):
    attempts = []

    def grant(settings, form):
        attempts.append(form)
        raise httpx.ConnectError("down")

    monkeypatch.setattr(school, "_grant", grant)
    state = SimpleNamespace(
        settings=SimpleNamespace(s21api_login="a", s21api_password="b")
    )
    for _ in range(3):
        with pytest.raises(httpx.HTTPError):
            school.session_token(state)
    assert len(attempts) == 1


@pytest.mark.skipif(not os.getenv("TEST_MONGO_URI"), reason="Requires a real MongoDB")
def test_real_mongo_unique_indexes():
    with MongoClient(os.environ["TEST_MONGO_URI"], tz_aware=True) as mongo:
        db = mongo["mini_test_" + uuid4().hex]
        try:
            asyncio.run(mini_apps.indexes(db))

            def refused(collection, first, second):
                collection.insert_one(first)
                with pytest.raises(DuplicateKeyError):
                    collection.insert_one(second)

            slug = {"mini": {"slug": "planner"}}
            refused(db.web_apps, dict(slug), dict(slug))
            db.web_apps.insert_many([{}, {}])  # Apps without a mini-app.
            pair = {"app_id": "a", "user_id": 1}
            refused(db.mini_consents, dict(pair), dict(pair))
            refused(db.mini_reports, {**pair, "open": True}, {**pair, "open": True})
            db.mini_reports.insert_many(
                [{**pair, "open": False}, {**pair, "open": False}]
            )
        finally:
            mongo.drop_database(db.name)


def test_send_needs_a_listed_app(world):
    key = world.app("messages:send", owner=world.me, mini={"status": "draft"})
    world.db.mini_consents.insert_one(
        {"_id": "c", "app_id": key, "user_id": world.me, "scopes": ["messages:send"]}
    )
    session = world.session(key)
    response = world.call(
        key,
        "21id",
        "messages.send",
        session,
        {
            "template_id": str(uuid4()),
            "recipient": "someone",
            "values": {},
            "idempotency_key": str(uuid4()),
        },
    )
    assert response.json()["code"] == "sandbox"


def test_school_call_without_data_returns_null(world, monkeypatch):
    monkeypatch.setattr(school, "fetch", lambda *args, **kwargs: None)
    key = world.app("school:read")
    world.consent(key, "school:read")
    session = world.session(key)
    response = world.call(key, "school21", "xpHistory", session, {"limit": 5})
    assert (response.status_code, response.json()) == (200, None)


def test_runtime_limits_and_unknown_methods(world, monkeypatch):
    # The limits count per clock minute; the calls below must not straddle two.
    started = mini_runtime.time.time()
    monkeypatch.setattr(mini_runtime.time, "time", lambda: started)
    key = world.app()
    logs = world.db.mini_api_logs

    assert world.call(key, "21id", "nope").status_code == 404
    assert logs.count_documents({"app_id": key}) == 0

    world.redis.values.clear()
    refused = [
        world.call(key, "21id", "me", fresh=False).status_code
        for _ in range(mini_runtime.CALLS_PER_MINUTE + 5)
    ]
    assert refused[-1] == 429
    assert logs.count_documents({"app_id": key}) == mini_runtime.LOGS_PER_MINUTE

    world.redis.values.clear()
    with mini_runtime.app_slot(key):
        mini_runtime._busy[key] = mini_runtime.APP_SLOTS
        try:
            assert world.call(key, "21id", "me").status_code == 429
        finally:
            mini_runtime._busy[key] = 1


def test_a_widget_opens_a_page_of_its_own_app(world):
    hosted = world.app(owner=world.me)
    outside = {"source": "external", "url": "https://planner.example.com/app/"}
    external = world.app(owner=world.me, mini=outside)
    draft = world.app(owner=world.me, mini={"status": "draft"})
    root = world.launch(hosted).json()["url"]
    page = "/peers?campus=a&day=1"
    assert world.launch(hosted, path=page).json()["url"] == root + page[1:]
    assert (
        world.launch(external, path="/peers").json()["url"]
        == "https://planner.example.com/peers"
    )
    assert world.launch(external).json()["url"] == outside["url"]
    assert (
        "/peers?campus=a&day=1&21id_preview="
        in (world.launch(draft, path=page).json()["url"])
    )
    assert "/peers?21id_preview=" in world.launch(draft, path="/peers").json()["url"]
    for path in (
        "",
        "peers",
        "//evil.example",
        "/%2fevil.example",
        "/\\evil.example",
        "/%5cevil.example",
        "https://evil.example/",
        "/../admin",
        "/%2e%2e/admin",
        "/a b",
        "/a%0d%0ab",
        "/a\n",
        "/a%00",
        "/a#b",
        "/" + "a" * 200,
    ):
        assert world.launch(hosted, path=path).status_code == 422, path


def test_unlisted_launch_carries_the_preview_token(world):
    listed = world.app(owner=world.me)
    draft = world.app(owner=world.me, mini={"status": "draft"})
    assert "?" not in world.launch(listed).json()["url"]
    url, token = world.launch(draft).json()["url"].split("?21id_preview=")
    expires = int(token.split(".")[0])
    assert url.endswith(".21app.uz/")
    assert token == mini_runtime.preview_token("runtime-secret", draft, expires)
    # The same vector is checked by the host (serverless limits.test.ts).
    assert (
        mini_runtime.preview_token("runtime-token", "a" * 8, 2000000000)
        == "2000000000.8vwjWVVjVtVpCTdSK2w2ur7QCvWconVzTq9sl_mGxnY"
    )
    items = world.client.get("/api/internal/mini/apps", headers=RUNTIME).json()
    flags = {i["id"]: (i["listed"], i["owner"]) for i in items["items"]}
    assert flags[listed] == (True, str(world.me))
    assert flags[draft] == (False, str(world.me))


@pytest.mark.parametrize("slug", ["login", "my-21id", "school21-portal", "support"])
def test_names_that_look_like_ours_are_reserved(world, slug):
    key = world.app(owner=world.me)
    response = world.client.put(
        f"/api/apps/{key}/mini",
        json={"source": "hosted", "slug": slug, "scopes": []},
    )
    assert response.json()["code"] == "slug_reserved"
