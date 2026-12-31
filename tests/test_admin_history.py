"""The security trail, mini-app moderation and ending all sessions. Synthetic only."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from web21 import security_events
from web21.main import app
from web21.sessions import now

from .test_api import client as client
from .test_management import portal as portal
from .test_mini_apps import world as world

AUDIT = "/api/admin/audit"


@pytest.fixture
def admin(portal):
    c, state, me, other = portal
    state.settings.global_admin_ids = str(me)
    return c, state, me, other


def event(db, key, minutes, action="auth.signin", **fields):
    db.security_events.insert_one(
        {
            "_id": key,
            "at": datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=minutes),
            "action": action,
            "service": "web",
            **fields,
        }
    )


def test_audit_search_filters_pages_and_records_the_look(admin):
    c, state, me, other = admin
    db = state.db
    db.security_events.delete_many({})
    event(db, "a", 1, actor_id=other, subject_id=str(other), ip="10.0.0.1")
    event(db, "b", 2, "admin.student.verify", actor_id=me, subject_id=other)
    event(db, "c", 3, actor_id=me, subject_id=me, service="bot", meta={"id": other})

    def ids(**params):
        return [r["id"] for r in c.get(AUDIT, params=params).json()["items"]]

    assert ids(actor="@Other") == ["a"]
    assert ids(subject=str(other)) == ["b", "a"]
    assert ids(action="admin.stu") == ["b"]
    assert ids(service="bot") == ["c"]
    window = {"from": "2026-01-01T00:02:00Z", "to": "2026-01-01T00:02:30Z"}
    assert ids(**window) == ["b"]
    first = c.get(AUDIT, params={"limit": 1, "subject": "other"}).json()
    assert first["items"][0]["actor"] == "student"
    assert first["items"][0]["subject"] == "other"
    rest = c.get(
        AUDIT, params={"limit": 1, "subject": "other", "after": first["next"]}
    ).json()
    assert [r["id"] for r in rest["items"]] == ["a"] and rest["next"] is None
    assert rest["items"][0]["ip"] == "10.0.0.1"
    assert c.get(AUDIT, params={"after": "yesterday"}).status_code == 422
    assert db.security_events.find_one({"action": "admin.audit.view", "actor_id": me})


def test_own_history_pages_and_hides_other_peoples_addresses(admin):
    c, state, me, other = admin
    db = state.db
    db.security_events.delete_many({})
    for number in range(security_events.PAGE + 2):
        event(db, f"{number:03}", number, subject_id=me, actor_id=other, ip="1.2.3.4")
    first = c.get("/api/me/security-events").json()
    assert len(first["items"]) == security_events.PAGE
    assert first["items"][0]["ip"] is None
    rest = c.get("/api/me/security-events", params={"after": first["next"]}).json()
    assert [r["id"] for r in rest["items"]] == ["001", "000"]
    assert rest["next"] is None
    bad = c.get("/api/me/security-events", params={"after": "x"})
    assert bad.status_code == 422


def test_ending_every_session_reports_an_oauth_failure(admin):
    c, state, me, other = admin
    db = state.db
    state.hydra = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(500)),
        base_url="https://hydra",
    )
    assert c.post("/api/me/sessions/end").status_code == 502
    assert c.get("/api/me").status_code == 200
    failed = db.security_events.find_one({"action": "auth.sessions.end_all"})
    assert failed["outcome"] == "failed"
    state.hydra = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(204)),
        base_url="https://hydra",
    )
    assert c.post("/api/me/sessions/end").json() == {"ok": True, "signed_out": True}
    assert c.get("/api/me").status_code == 401


def test_revoking_one_oauth_grant(admin):
    c, state, me, other = admin
    db = state.db
    answers = iter([500, 204])
    state.hydra = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(next(answers))),
        base_url="https://hydra",
    )
    assert c.delete("/api/grants/app").status_code == 502
    assert not db.web_disconnected.find_one()
    assert c.delete("/api/grants/app").is_success
    assert db.web_disconnected.find_one({"_id": f"{me}:app"})


@pytest.fixture
def moderation(world):
    app.state.settings.global_admin_ids = str(world.me)
    world.client.app.state.db.web_devices.update_one(
        {}, {"$set": {"face_reauth": {"subject": world.me, "at": now()}}}
    )
    return world, "/api/admin/mini-apps"


def test_hiding_needs_a_reason_and_order_is_stored(moderation):
    world, url = moderation
    c, db = world.client, world.db
    key = world.app()
    assert c.patch(f"{url}/{key}", json={}).json()["code"] == "nothing_to_change"
    assert c.patch(f"{url}/{key}", json={"hidden": True}).status_code == 422
    assert "hidden" not in db.web_apps.find_one({"_id": key})["mini"]
    body = {"hidden": True, "reason": "spam links", "position": 3}
    assert c.patch(f"{url}/{key}", json=body).status_code == 204
    mini = db.web_apps.find_one({"_id": key})["mini"]
    assert (mini["hidden"], mini["hidden_reason"], mini["position"]) == (
        True,
        "spam links",
        3,
    )
    assert c.patch(f"{url}/{key}", json={"hidden": False}).status_code == 204
    assert db.web_apps.find_one({"_id": key})["mini"]["hidden_reason"] == ""


def test_special_scope_is_granted_and_taken_back(moderation):
    world, url = moderation
    c, db = world.client, world.db
    key = world.app()
    path = f"{url}/{key}/special-scopes"
    body = {"scopes": ["school:students:read"], "reason": "needed for rooms"}
    assert c.put(path, json=body).status_code == 204
    row = db.web_apps.find_one({"_id": key})
    assert row["special_scopes"] == ["school:students:read"]
    db.mini_sessions.insert_one({"_id": "s", "app_id": key, "user_id": world.me})
    assert c.put(path, json={**body, "scopes": []}).status_code == 204
    assert not db.mini_sessions.find_one({"_id": "s"})
    assert db.admin_audit.count_documents({"action": "mini_app.special_scopes"}) == 2


def test_reports_are_resolved_once(moderation):
    world, url = moderation
    c, db = world.client, world.db
    key = world.app()
    db.mini_reports.insert_one({"app_id": key, "open": True})
    path = f"{url}/{key}/reports/resolve"
    body = {"reason": "checked it"}
    assert c.post(path, json=body).status_code == 204
    report = db.mini_reports.find_one()
    assert not report["open"] and report["resolved_by"] == world.me
    assert c.post(path, json=body).json()["code"] == "nothing_to_resolve"
    missing = f"{url}/00000000-0000-0000-0000-000000000000"
    assert c.patch(missing, json={"position": 1}).status_code == 404
