"""OAuth clients of hosted apps follow their short names and domains. Synthetic only."""

import json
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest

from web21 import mini_domains, sync_clients
from web21.apps import client_definition
from web21.main import app
from web21.sessions import now

from .test_api import catalog as catalog
from .test_api import client as client
from .test_login import signed
from .test_mini_apps import World


class Hydra:
    """Admin API with real client storage: PATCH and PUT change only what they should."""

    def __init__(self):
        self.clients = {}
        self.down = False
        self.writes = []

    def __call__(self, request):
        if self.down:
            return httpx.Response(503)
        prefix = "/admin/clients"
        if not request.url.path.startswith(prefix):
            return httpx.Response(204 if request.method == "DELETE" else 200, json=[])
        key = request.url.path.removeprefix(prefix).strip("/")
        if request.method != "GET":
            self.writes.append((request.method, key))
        if request.method == "POST":
            body = json.loads(request.content)
            if body["client_id"] in self.clients:
                return httpx.Response(409)
            self.clients[body["client_id"]] = body
            return httpx.Response(201, json=body)
        if key not in self.clients:
            return httpx.Response(404)
        if request.method == "PUT":
            self.clients[key] = json.loads(request.content)
        elif request.method == "PATCH":
            for op in json.loads(request.content):
                assert op["op"] == "add"
                self.clients[key][op["path"].strip("/")] = op["value"]
        elif request.method == "DELETE":
            del self.clients[key]
            return httpx.Response(204)
        return httpx.Response(200, json=self.clients[key])


class Hosted(World):
    def __init__(self, client):
        super().__init__(client)
        self.oauth = Hydra()
        app.state.hydra = httpx.Client(
            transport=httpx.MockTransport(self.oauth), base_url="https://hydra"
        )
        app.state.settings.global_admin_ids = str(self.me)

    def registered(self, *scopes, slug="stats", mini=None, **extra):
        """An approved app whose client knows only what its developer typed."""
        fields = {
            "url": "https://stats.example.com/",
            "domain": "stats.example.com",
            "redirect_uri": "https://stats.example.com/callback",
            "privacy_url": "https://stats.example.com/privacy",
            "tos_url": "https://stats.example.com/terms",
            "test_client_id": str(uuid4()),
            "test_enabled": True,
        }
        key = self.app(
            *scopes,
            owner=self.me,
            mini={"slug": slug, "status": "pending", **(mini or {})},
            **(fields | extra),
        )
        row = {k: v for k, v in self.row(key).items() if k != "mini"}
        for client_id in (key, row["test_client_id"]):
            self.oauth.clients[client_id] = client_definition(row, client_id)
        return key

    def row(self, key):
        return self.db.web_apps.find_one({"_id": key})

    def decide(self, key, decision="approve", reason=""):
        items = self.client.get("/api/admin/mini-apps?status=pending").json()["items"]
        mini = next(i["mini"] for i in items if i["id"] == key)
        revision = (mini.get("change") or mini)["revision"]
        return self.client.post(
            f"/api/admin/mini-apps/{key}/decision",
            json={"decision": decision, "revision": revision, "reason": reason},
        )


@pytest.fixture
def world(client, catalog, monkeypatch):
    client.post("/api/login", json=signed(True))
    monkeypatch.setattr(app.state, "synthetic_demo", True, raising=False)
    return Hosted(client)


STATS = "https://stats.21app.uz/"


def test_approving_a_hosted_app_registers_its_address(world):
    key = world.registered("directory:read", "messages:send")
    world.oauth.clients[key]["metadata"] = {"security_reviewed": True}
    world.oauth.clients[key]["redirect_uris"].append("https://by-hand.example.com/")
    assert world.decide(key).status_code == 204
    registered = world.oauth.clients[key]
    # The exact address `connect()` sends, with the browser's token request allowed.
    # What was typed or added by hand stays.
    assert registered["redirect_uris"] == [
        "https://stats.example.com/callback",
        "https://by-hand.example.com/",
        STATS,
    ]
    assert registered["allowed_cors_origins"] == [
        "https://stats.example.com",
        "https://stats.21app.uz",
    ]
    assert {"openid", "profile", "directory:read", "messages:send"} == set(
        registered["scope"].split()
    )
    # What a reviewer decided stays.
    assert registered["metadata"] == {"security_reviewed": True}
    assert (
        STATS in world.oauth.clients[world.row(key)["test_client_id"]]["redirect_uris"]
    )
    assert "client_sync" not in world.row(key)
    assert not any("*" in uri for uri in registered["redirect_uris"])


def test_a_rejected_or_external_app_gets_no_hosted_address(world):
    refused = world.registered(slug="refused")
    world.decide(refused, "reject", "not useful")
    outside = world.registered(
        slug="outside", mini={"source": "external", "url": "https://x.example.com/"}
    )
    world.decide(outside)
    for key in (refused, outside):
        assert world.oauth.clients[key]["redirect_uris"] == [
            "https://stats.example.com/callback"
        ]


def test_a_new_short_name_replaces_the_old_address(world):
    key = world.registered()
    world.decide(key)
    world.db.web_apps.update_one(
        {"_id": key},
        {"$set": {"mini.change": {**sample(world.row(key)), "slug": "numbers"}}},
    )
    assert world.decide(key).status_code == 204
    assert world.oauth.clients[key]["redirect_uris"] == [
        "https://stats.example.com/callback",
        "https://numbers.21app.uz/",
    ]


def sample(row):
    keys = ("source", "url", "slug", "scopes", "scope_reasons")
    return {k: row["mini"].get(k) for k in keys}


def test_hydra_failure_keeps_the_decision_and_is_retried(world):
    key = world.registered()
    world.oauth.down = True
    assert world.decide(key).status_code == 204
    assert world.row(key)["mini"]["status"] == "approved"
    assert world.row(key)["client_sync"]
    sync_clients.sync_pending(app.state)
    assert world.row(key)["client_sync"]
    world.oauth.down = False
    sync_clients.sync_pending(app.state)
    assert STATS in world.oauth.clients[key]["redirect_uris"]
    assert "client_sync" not in world.row(key)


def test_a_change_during_a_sync_is_not_lost(world, monkeypatch):
    key = world.registered(mini={"status": "approved"})
    sync_clients.mark(world.db, key)
    patch = sync_clients.apply

    def and_meanwhile(*args, **kwargs):
        world.db.web_apps.update_one({"_id": key}, {"$set": {"mini.slug": "later"}})
        sync_clients.mark(world.db, key)
        return patch(*args, **kwargs)

    monkeypatch.setattr(sync_clients, "apply", and_meanwhile)
    sync_clients.sync_client(app.state, key)
    assert world.row(key)["client_sync"]
    monkeypatch.setattr(sync_clients, "apply", patch)
    sync_clients.sync_pending(app.state)
    assert world.oauth.clients[key]["redirect_uris"] == [
        "https://stats.example.com/callback",
        "https://later.21app.uz/",
    ]


def test_verified_domains_come_and_go(world, monkeypatch):
    records = {}
    monkeypatch.setattr(
        mini_domains, "lookup", lambda name, kind: records.get((name, kind), [])
    )
    key = world.registered()
    world.decide(key)
    base = f"/api/apps/{key}/domains"
    own = "https://numbers.example.net/"
    claim = world.client.post(base, json={"domain": "numbers.example.net"}).json()
    # A claim alone proves nothing.
    assert own not in world.oauth.clients[key]["redirect_uris"]
    records[("_21id.numbers.example.net", "TXT")] = [claim["txt_value"]]
    records[("numbers.example.net", "A")] = ["203.0.113.10"]
    verify = f"{base}/numbers.example.net/verify"
    assert world.client.post(verify).json()["status"] == "verified"
    assert own in world.oauth.clients[key]["redirect_uris"]
    assert own.rstrip("/") in world.oauth.clients[key]["allowed_cors_origins"]
    # One failed check does not cut off sign-in; the host still serves the domain.
    records.clear()
    assert world.client.post(verify).json()["status"] == "failing"
    assert own in world.oauth.clients[key]["redirect_uris"]
    world.db.mini_domains.update_one(
        {"app_id": key},
        {
            "$set": {
                "failing_since": now() - timedelta(days=8),
                "checked_at": now() - timedelta(days=2),
            }
        },
    )
    mini_domains.reverify(app.state)
    sync_clients.sync_pending(app.state)
    assert own not in world.oauth.clients[key]["redirect_uris"]
    assert STATS in world.oauth.clients[key]["redirect_uris"]


DOMAIN = "numbers.example.net"
OWN = f"https://{DOMAIN}/"


def proven(world, monkeypatch, key):
    """A verified custom domain, its DNS records and an hourly check to run."""
    records = {}
    monkeypatch.setattr(
        mini_domains, "lookup", lambda name, kind: records.get((name, kind), [])
    )
    base = f"/api/apps/{key}/domains"
    claim = world.client.post(base, json={"domain": DOMAIN}).json()
    txt = ("_21id." + DOMAIN, "TXT")
    records[txt] = [claim["txt_value"]]
    records[(DOMAIN, "A")] = ["203.0.113.10"]
    assert world.client.post(f"{base}/{DOMAIN}/verify").json()["status"] == "verified"

    def hour(count=1):
        """Time is moved by ageing what was stored."""
        for _ in range(count):
            row = world.db.mini_domains.find_one({"domain": DOMAIN})
            aged = {
                name: row[name] - timedelta(hours=1)
                for name in ("checked_at", "failing_since", "proof_missing_since")
                if row.get(name)
            }
            world.db.mini_domains.update_one({"_id": row["_id"]}, {"$set": aged})
            mini_domains.reverify(app.state)
            sync_clients.sync_pending(app.state)

    return records, txt, hour


def signs_in(world, key):
    return OWN in world.oauth.clients[key]["redirect_uris"]


def test_a_lost_domain_stops_being_a_sign_in_address_after_a_day(world, monkeypatch):
    key = world.registered()
    world.decide(key)
    records, txt, hour = proven(world, monkeypatch, key)
    proof = records.pop(txt)
    # A working domain is looked at once a day.
    hour(24)
    status = world.db.mini_domains.find_one({"domain": DOMAIN})
    assert status["status"] == "failing"
    hour(20)
    status = world.db.mini_domains.find_one({"domain": DOMAIN})
    # Failing domains are looked at every hour, not every day.
    assert status["proof_missing_checks"] >= mini_domains.MIN_MISSING
    assert signs_in(world, key)
    hour(5)
    assert not signs_in(world, key)
    assert STATS in world.oauth.clients[key]["redirect_uris"]
    # Still the app's claim: the proof brings the address back.
    records[txt] = proof
    hour()
    assert signs_in(world, key)


def test_silent_dns_never_takes_an_address_away(world, monkeypatch):
    key = world.registered()
    world.decide(key)
    records, txt, hour = proven(world, monkeypatch, key)
    answers = dict(records)
    records.update({name: None for name in answers})
    hour(24 * 6)
    assert signs_in(world, key)
    records.update(answers)
    hour()
    assert world.db.mini_domains.find_one({"domain": DOMAIN})["status"] == "verified"
    # One confirmed miss, then two days of silence: still one miss.
    records[txt] = []
    hour(24)
    records[txt] = None
    hour(48)
    assert signs_in(world, key)
    # A wrong address with the proof in place is not a lost domain.
    records.update(answers)
    records[(DOMAIN, "A")] = ["198.51.100.7"]
    hour(48)
    assert signs_in(world, key)


@pytest.mark.parametrize(
    ("error", "answer"),
    [
        (mini_domains.dns.resolver.NXDOMAIN, []),
        (mini_domains.dns.resolver.NoAnswer, []),
        (mini_domains.dns.resolver.NoNameservers, None),
        (mini_domains.dns.resolver.LifetimeTimeout, None),
    ],
)
def test_no_record_differs_from_no_answer(monkeypatch, error, answer):
    def resolve(*_, **__):
        raise error() if error is not mini_domains.dns.resolver.NoAnswer else NoAnswer()

    class NoAnswer(mini_domains.dns.resolver.NoAnswer):
        def __init__(self):
            Exception.__init__(self)

    monkeypatch.setattr(mini_domains.dns.resolver, "resolve", resolve)
    assert mini_domains.lookup("x.example.net", "TXT") == answer


@pytest.mark.parametrize("between", ["restore", "accept-change"])
def test_a_recreated_client_forgets_a_lost_domain(world, monkeypatch, between):
    """The domain reaches Hydra inside a full client, not through the sync."""
    key = world.registered()
    world.decide(key)
    path = f"/api/admin/apps/{key}"
    if between == "restore":
        world.client.post(path + "/suspend", json={"reason": "abuse"})
        proven(world, monkeypatch, key)
        assert world.client.post(path + "/restore").is_success
    else:
        world.oauth.down = True
        proven(world, monkeypatch, key)
        world.oauth.down = False
        row = world.row(key)
        fields = ("url", "privacy_url", "tos_url", "description", "scopes")
        change = {k: row[k] for k in (*fields, "domain", "redirect_uri")}
        world.db.web_apps.update_one(
            {"_id": key}, {"$set": {"change": {**change, "name": "Stats"}}}
        )
        revision = world.client.get(path).json()["revision"]
        body = {"revision": revision}
        assert world.client.post(path + "/accept-change", json=body).is_success
    assert signs_in(world, key)
    assert world.client.delete(f"/api/apps/{key}/domains/{DOMAIN}").status_code == 204
    for client_id in (key, world.row(key)["test_client_id"]):
        assert not signs_in(world, client_id)


def test_a_domain_of_a_newly_approved_app_can_be_unregistered(world, monkeypatch):
    key = world.registered(status="pending", mini={"status": "approved"})
    del world.oauth.clients[key]
    proven(world, monkeypatch, key)
    path = f"/api/admin/apps/{key}"
    revision = world.client.get(path).json()["revision"]
    approved = world.client.post(path + "/approve", json={"revision": revision})
    assert approved.is_success, approved.text
    assert signs_in(world, key)
    assert world.client.delete(f"/api/apps/{key}/domains/{DOMAIN}").status_code == 204
    assert not signs_in(world, key)


def test_removing_a_domain_unregisters_it(world):
    key = world.registered()
    world.db.mini_domains.insert_one(
        {
            "_id": "d",
            "app_id": key,
            "domain": "numbers.example.net",
            "status": "verified",
            "verified_domain": "numbers.example.net",
        }
    )
    world.decide(key)
    own = "https://numbers.example.net/"
    assert own in world.oauth.clients[key]["redirect_uris"]
    removed = world.client.delete(f"/api/apps/{key}/domains/numbers.example.net")
    assert removed.status_code == 204
    assert own not in world.oauth.clients[key]["redirect_uris"]


def test_restore_keeps_the_address_and_asks_for_a_new_secret(world):
    key = world.registered(client_type="confidential")
    world.decide(key)
    path = f"/api/admin/apps/{key}"
    assert world.client.post(path + "/suspend", json={"reason": "abuse"}).is_success
    assert key not in world.oauth.clients
    assert world.client.post(path + "/restore").is_success
    assert STATS in world.oauth.clients[key]["redirect_uris"]

    def mine():
        return next(a for a in world.client.get("/api/apps").json() if a["id"] == key)

    assert mine()["secret_rotation_required"] is True
    url = f"/api/apps/{key}/secret"
    assert world.client.post(url, json={"environment": "test"}).is_success
    assert mine()["secret_rotation_required"] is True
    assert world.client.post(url, json={"environment": "production"}).is_success
    assert mine()["secret_rotation_required"] is False


def test_an_accepted_change_keeps_the_hosted_address(world):
    key = world.registered()
    world.decide(key)
    row = world.row(key)
    change = {
        k: row[k] for k in ("url", "privacy_url", "tos_url", "description", "scopes")
    }
    moved = {"domain": "new.example.com", "redirect_uri": "https://new.example.com/cb"}
    world.db.web_apps.update_one(
        {"_id": key}, {"$set": {"change": {**change, **moved, "name": "Stats"}}}
    )
    path = f"/api/admin/apps/{key}"
    revision = world.client.get(path).json()["revision"]
    accepted = world.client.post(path + "/accept-change", json={"revision": revision})
    assert accepted.is_success, accepted.text
    assert world.oauth.clients[key]["redirect_uris"] == [moved["redirect_uri"], STATS]


def run(world, *args):
    return sync_clients.run(app.state, *args)


def test_backfill_shows_then_adds_and_never_removes(world, capsys):
    key = world.registered("directory:read", mini={"status": "approved"})
    other = world.registered(slug="other", mini={"status": "approved"})
    world.oauth.clients[key]["redirect_uris"].append("https://by-hand.example.com/")
    before = json.dumps(world.oauth.clients, sort_keys=True)
    assert run(world, None, False) == 0
    shown = capsys.readouterr().out
    assert STATS in shown and "directory:read" in shown and "dry run" in shown
    assert json.dumps(world.oauth.clients, sort_keys=True) == before
    assert not world.oauth.writes and "client_addresses" not in world.row(key)

    assert run(world, key, True) == 0
    assert world.oauth.clients[key]["redirect_uris"] == [
        "https://stats.example.com/callback",
        "https://by-hand.example.com/",
        STATS,
    ]
    assert world.oauth.clients[other]["redirect_uris"] == [
        "https://stats.example.com/callback"
    ]
    world.oauth.writes.clear()
    assert run(world, key, True) == 0
    assert not world.oauth.writes


def test_backfill_reports_failures_and_unknown_apps(world, capsys):
    world.registered(mini={"status": "approved"})
    world.oauth.down = True
    assert run(world, None, True) == 1
    assert "failed" in capsys.readouterr().out
    assert run(world, str(uuid4()), False) == 1


def test_the_directory_also_signs_in_from_the_apps_domain(world):
    app.state.settings.directory_slug = "directory"
    ours = world.registered(slug="directory")
    other = world.registered(slug="numbers")
    world.decide(ours)
    world.decide(other)
    assert world.oauth.clients[ours]["redirect_uris"] == [
        "https://stats.example.com/callback",
        "https://directory.21app.uz/",
        "https://21app.uz/",
    ]
    assert world.oauth.clients[other]["redirect_uris"] == [
        "https://stats.example.com/callback",
        "https://numbers.21app.uz/",
    ]
