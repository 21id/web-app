"""One admin area for apps: access, queue, history, permissions. Synthetic only."""

import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest
from bson import ObjectId

from web21 import admin_apps, app_notifications, app_stats, delegated_messages
from web21.main import app
from web21.sessions import now

from .test_api import client as client
from .test_mini_apps import world as world

GLOBAL_READS = ("history", "permissions", "templates", "usage", "reports")
NOTICE = {
    "text": "Hi {{name}}",
    "fields": {"name": {"type": "string"}},
}


@pytest.fixture
def area(world, monkeypatch):
    monkeypatch.setattr(
        app_notifications, "transaction", lambda db, operation: operation(None)
    )
    asyncio.run(admin_apps.create_indexes(world.db))
    return world


def become_admin(world):
    app.state.settings.global_admin_ids = str(world.me)
    world.db.web_devices.update_one(
        {}, {"$set": {"face_reauth": {"subject": world.me, "at": now()}}}
    )


def step_down():
    app.state.settings.global_admin_ids = ""


def past(days):
    return now() - timedelta(days=days)


def template(world, key, **fields):
    row = {
        "_id": str(uuid4()),
        "app_id": key,
        "owner": world.me,
        **NOTICE,
        "status": "pending",
        "created_at": now(),
        **fields,
    }
    world.db.web_app_notice_templates.insert_one(row)
    return row["_id"]


@pytest.mark.parametrize("role", ["stranger", "manager", "owner"])
def test_only_global_administrators_reach_the_area(area, role):
    roles = {"manager": {"manager_ids": [area.me]}, "owner": {"owner": area.me}}
    key = area.app(**roles.get(role, {}))
    text = template(area, key)
    calls = [
        ("get", "review-queue", None),
        ("get", "counts", None),
        *(("get", f"apps/{key}/{name}", None) for name in GLOBAL_READS),
        ("get", f"apps/{key}?scope=global", None),
        ("get", "apps?scope=global", None),
        ("get", "apps?waiting=yes", None),
        ("get", "apps?scope=assigned&reports=yes", None),
        ("get", "apps?scope=assigned&permission=special", None),
        ("post", f"apps/{key}/templates", {**NOTICE, "reason": "asked for"}),
        ("post", f"notification-templates/{text}/approve", {"revision": "x"}),
        ("put", f"mini-apps/{key}/special-scopes", {"scopes": [], "reason": "none"}),
        ("post", f"mini-apps/{key}/decision", {"decision": "approve"}),
        ("get", "widgets?app=" + key, None),
        ("get", "app-actions?app=" + key, None),
    ]
    for method, path, body in calls:
        response = area.client.request(method, "/api/admin/" + path, json=body)
        assert response.status_code == 403, path
    assert area.db.web_app_notice_templates.find_one()["status"] == "pending"
    assert area.db.admin_audit.count_documents({}) == 0


def test_a_manager_sees_their_app_without_admin_numbers(area):
    key = area.app(manager_ids=[area.me])
    area.app()
    template(area, key)
    listed = area.client.get("/api/admin/apps?scope=assigned").json()["items"]
    assert [item["id"] for item in listed] == [key]
    shown = area.client.get(f"/api/admin/apps/{key}?scope=assigned").json()
    for item in (*listed, shown):
        assert not {"waiting", "waiting_kinds", "reports_open", "owner_name"} & set(
            item
        )


def test_refusal_numbers_reach_only_administrators(area):
    key = area.app(owner=area.me)
    for kind, outcome, times in (
        ("delegated", "refused", 3),
        ("app_notice", "accepted", 2),
        ("delegated", "blocked", 1),
    ):
        for _ in range(times):
            asyncio.run(app_stats.count(area.db, key, kind, outcome))
    limits = area.client.get(f"/api/apps/{key}/message-limits").json()
    assert set(limits) == {"limits", "used_today"}
    become_admin(area)
    area.db.web_delivery_outbox.insert_one(
        {"app_id": key, "status": "suppressed", "created_at": now()}
    )
    usage = area.client.get(f"/api/admin/apps/{key}/usage").json()
    assert usage["days"] == [
        {
            "day": now().strftime("%Y-%m-%d"),
            "accepted": 2,
            "refused": 3,
            "blocked": 1,
            "delivered": 0,
            "suppressed": 1,
        }
    ]
    assert usage["limits"]["per_sender"] == delegated_messages.LIMITS["per_sender"]
    stored = area.db.app_message_stats.find_one({"kind": "delegated"})
    assert stored["expires_at"] - now() > timedelta(days=179)


def test_queue_holds_every_kind_oldest_first_and_agrees_with_the_badge(area):
    db = area.db
    db.user.insert_one({"_id": area.developer, "nickname": "dev", "is_verified": True})
    pending = area.app(status="pending", submitted_at=past(5), mini={"status": "draft"})
    changed = area.app(change={"name": "New"}, change_submitted_at=past(3))
    mini = area.app(mini={"status": "pending", "submitted_at": past(6)})
    edited = area.app(mini={"change": {"slug": "x", "submitted_at": past(1)}})
    undated = area.app(mini={"status": "pending"})
    # Nobody can approve anything of a suspended app.
    area.app(status="suspended", mini={"status": "pending", "submitted_at": past(9)})
    db.app_actions.insert_one(
        {
            "_id": "app.a.b",
            "app_id": mini,
            "name": "b",
            "status": "pending",
            "created_at": past(8),
            "submitted_at": past(2),
        }
    )
    db.web_widgets.insert_one(
        {
            "_id": "w",
            "app_id": mini,
            "key": "w",
            "status": "pending",
            "submitted_at": past(4),
            "content": {"title": {"en": "Peers"}},
        }
    )
    text = template(area, mini, created_at=past(7))
    become_admin(area)
    path = "/api/admin/review-queue"
    queue = area.client.get(path).json()
    assert [(item["kind"], item["id"]) for item in queue["items"]] == [
        ("mini", undated),
        ("template", text),
        ("mini", mini),
        ("app", pending),
        ("widget", "w"),
        ("app_change", changed),
        ("action", "app.a.b"),
        ("mini_change", edited),
    ]
    assert queue["total"] == 8 and queue["next"] is None
    assert queue["items"][4]["title"] == "Peers"
    assert {item["owner"] for item in queue["items"]} == {"dev"}
    first = area.client.get(path + "?limit=3").json()
    rest = area.client.get(path + "?limit=5&after=" + first["next"]).json()
    assert first["items"] + rest["items"] == queue["items"]
    only = area.client.get(path + "?kind=mini").json()
    assert [item["id"] for item in only["items"]] == [undated, mini]
    counts = area.client.get("/api/admin/counts").json()
    waiting = {
        "apps": 1,
        "app_changes": 1,
        "mini_apps": 2,
        "mini_changes": 1,
        "app_actions": 1,
        "widgets": 1,
        "notification_templates": 1,
    }
    assert {name: counts[name] for name in waiting} == waiting
    listed = area.client.get("/api/admin/apps?scope=global&waiting=yes").json()
    assert sum(item["waiting"] for item in listed["items"]) == queue["total"]


def test_list_filters_and_columns(area):
    db = area.db
    plain, special, reported = area.app(), area.app(), area.app()
    db.web_apps.update_one({"_id": plain}, {"$unset": {"mini": ""}})
    db.web_apps.update_one(
        {"_id": special}, {"$set": {"special_scopes": ["messages:images"]}}
    )
    db.mini_reports.insert_one({"_id": "r", "app_id": reported, "open": True})
    db.web_widgets.insert_one({"_id": "w", "app_id": reported, "status": "approved"})
    become_admin(area)

    def ids(query):
        response = area.client.get("/api/admin/apps?scope=global&" + query)
        return {item["id"] for item in response.json()["items"]}

    assert ids("type=login") == {plain}
    assert ids("type=mini") == {special, reported}
    assert ids("type=widgets") == {reported}
    assert ids("reports=yes") == {reported}
    assert ids("permission=special") == {special}
    assert ids("type=mini&reports=yes&permission=special") == set()
    items = area.client.get("/api/admin/apps?scope=global").json()["items"]
    by_id = {item["id"]: item for item in items}
    assert by_id[reported]["types"] == ["login", "mini", "widgets"]
    assert by_id[reported]["reports_open"] == 1 and by_id[plain]["reports_open"] == 0


def test_full_history_of_one_app(area):
    c, db = area.client, area.db
    key = area.app(owner=area.me)
    url = f"/api/apps/{key}/mini"
    body = {
        "source": "hosted",
        "slug": "planner",
        "scopes": ["openid", "contacts:read"],
        "scope_reasons": {"contacts:read": "To call friends"},
    }
    assert c.put(url, json=body).is_success
    since = db.web_apps.find_one({"_id": key})["mini"]["change"]["submitted_at"]
    # A correction keeps the place in the queue.
    body["slug"] = "planner2"
    assert c.put(url, json=body).is_success
    change = db.web_apps.find_one({"_id": key})["mini"]["change"]
    assert change["submitted_at"] == since
    sent = c.post(f"/api/apps/{key}/notification-templates", json=NOTICE).json()

    become_admin(area)
    mini = c.get("/api/admin/mini-apps?app=" + key).json()["items"][0]["mini"]
    decision = f"/api/admin/mini-apps/{key}/decision"
    refused = {"decision": "reject", "revision": mini["change"]["revision"]}
    assert c.post(decision, json=refused).json()["code"] == "reason_required"
    refused["reason"] = "Say which friends"
    assert c.post(decision, json=refused).status_code == 204
    path = f"/api/admin/notification-templates/{sent['id']}"
    body = {"revision": sent["revision"]}
    assert c.post(path + "/reject", json=body).json()["code"] == "reason_required"
    assert c.post(path + "/approve", json=body).is_success
    body["reason"] = "Students complained"
    assert c.post(path + "/revoke", json=body).is_success
    grant = {"scopes": ["messages:images"], "reason": "Trusted sender"}
    assert c.put(f"/api/admin/mini-apps/{key}/special-scopes", json=grant).is_success
    hide = {"hidden": True, "reason": "Broken page"}
    assert c.patch(f"/api/admin/mini-apps/{key}", json=hide).is_success
    stop = {"reason": "Broke the rules"}
    assert c.post(f"/api/admin/apps/{key}/suspend", json=stop).is_success

    page = c.get(f"/api/admin/apps/{key}/history").json()
    entries = [(row["action"], row["reason"]) for row in reversed(page["items"])]
    assert entries == [
        ("mini_app.submit", None),
        ("mini_app.submit", None),
        ("app_notice.submit", None),
        ("mini_app.reject", "Say which friends"),
        ("app_notice.approve", None),
        ("app_notice.revoke", "Students complained"),
        ("mini_app.special_scopes", "Trusted sender"),
        ("mini_app.change", "Broken page"),
        ("app.suspend", "Broke the rules"),
    ]
    assert {row["actor"] for row in page["items"]} == {"student"}
    by_action = {row["action"]: row for row in page["items"]}
    stopped = by_action["app.suspend"]
    assert stopped["before"]["status"] == "approved"
    assert stopped["after"]["status"] == "suspended"
    # What was asked for goes away; what was live stays.
    assert by_action["mini_app.reject"]["before"]["slug"] == "planner2"
    assert by_action["mini_app.reject"]["after"]["slug"].startswith("app")
    assert by_action["mini_app.special_scopes"]["before"] == {"special_scopes": []}
    assert by_action["mini_app.change"]["after"]["hidden"] is True
    first = c.get(f"/api/admin/apps/{key}/history?limit=4").json()
    rest = c.get(f"/api/admin/apps/{key}/history?after={first['next']}").json()
    assert first["items"] + rest["items"] == page["items"]
    # Snapshots stay out of the general security trail.
    event = db.security_events.find_one({"action": "admin.mini_app.reject"})
    assert not {"before", "after"} & set(event["meta"])


def test_history_of_earlier_releases_is_still_readable(area):
    key = area.app()
    for minute, entry in enumerate(
        (
            {"action": "app.accept-change", "before_name": "A", "after_name": "B"},
            {"action": "mini_app.special_scopes", "scopes": ["messages:moderated"]},
            {"action": "mini_app.approve", "change": True},
            {"action": "web_apps.add_manager", "manager": area.me},
            {"action": "app.view"},
            {"action": "app.request.suspend"},
        )
    ):
        area.db.admin_audit.insert_one(
            {
                "target": key,
                "actor": ObjectId(),
                "at": past(1) + timedelta(minutes=minute),
                **entry,
            }
        )
    become_admin(area)
    rows = area.client.get(f"/api/admin/apps/{key}/history").json()["items"]
    assert [(row["before"], row["after"]) for row in rows] == [
        (None, {"managers": "student"}),
        (None, None),
        (None, {"special_scopes": ["messages:moderated"]}),
        ({"name": "A"}, {"name": "B"}),
    ]
    assert {row["actor"] for row in rows} == {None}


def test_permissions_say_where_why_and_who_granted(area):
    key = area.app(
        "contacts:read",
        "school:read",
        mini={
            "scope_reasons": {"contacts:read": "To call", "school:read": "-"},
            "optional_scopes": ["contacts:read"],
        },
    )
    area.db.audit.insert_one(
        {
            "event": "consent.granted",
            "client_id": key,
            "user_id": str(area.me),
            "scopes": ["openid", "profile"],
            "at": now(),
        }
    )
    become_admin(area)
    grant = {"scopes": ["messages:moderated"], "reason": "Tree of wishes"}
    path = f"/api/admin/mini-apps/{key}/special-scopes"
    assert area.client.put(path, json=grant).is_success
    # A later change of another permission does not change who granted this one.
    grant = {"scopes": ["messages:moderated", "messages:images"], "reason": "Cards"}
    assert area.client.put(path, json=grant).is_success
    body = area.client.get(f"/api/admin/apps/{key}/permissions").json()
    found = {(row["source"], row["scope"]): row for row in body["items"]}
    contacts = found["mini", "contacts:read"]
    assert contacts["reason"] == "To call" and contacts["optional"]
    school = found["mini", "school:read"]
    assert school["reason"] == "" and not school["optional"]
    assert found["login", "profile"]["granted_count"] == 1
    assert found["login", "profile"]["basic"]
    moderated = found["special", "messages:moderated"]
    assert moderated["granted"] and moderated["granted_by"] == "student"
    assert moderated["reason"] == "Tree of wishes" and moderated["granted_at"]
    assert not found["special", "school:students:read"]["granted"]


def test_an_app_without_a_mini_app_can_only_get_pictures(area):
    key = area.app()
    area.db.web_apps.update_one({"_id": key}, {"$unset": {"mini": ""}})
    become_admin(area)
    path = f"/api/admin/mini-apps/{key}/special-scopes"
    body = {"scopes": ["messages:moderated"], "reason": "asked for"}
    refused = area.client.put(path, json=body)
    assert refused.status_code == 409 and refused.json()["code"] == "mini_app_required"
    body["scopes"] = ["messages:images"]
    assert area.client.put(path, json=body).status_code == 204


def test_a_text_written_by_an_administrator_is_the_developers_too(area):
    db = area.db
    key = area.app(owner=area.me)
    become_admin(area)
    path = f"/api/admin/apps/{key}/templates"
    assert area.client.post(path, json=NOTICE).status_code == 422
    made = area.client.post(path, json={**NOTICE, "reason": "Asked by phone"})
    assert made.status_code == 201, made.text
    assert made.json()["status"] == "approved" and made.json()["created_by_admin"]
    assert made.json()["reviewed_by"] == "student"
    template(area, key, status="rejected")
    template(area, area.app())
    rows = area.client.get(path).json()["items"]
    assert len(rows) == 2
    only = area.client.get(path + "?status=approved").json()["items"]
    assert [row["id"] for row in only] == [made.json()["id"]]
    entry = db.admin_audit.find_one({"action": "app_notice.create"})
    assert entry["app_id"] == key and entry["reason"] == "Asked by phone"
    step_down()
    shown = area.client.get(f"/api/apps/{key}/notification-templates").json()
    own = next(row for row in shown if row["created_by_admin"])
    assert own["review_reason"] == "Asked by phone" and own["reviewed_at"]
    assert all("reviewed_by" not in row for row in shown)


def test_a_corrected_text_names_the_one_it_replaces(area):
    key, other = area.app(owner=area.me), area.app(owner=area.me)
    path = f"/api/apps/{key}/notification-templates"
    foreign = template(area, other, status="rejected")
    body = {**NOTICE, "replaces": foreign}
    assert area.client.post(path, json=body).json()["code"] == "template_not_found"
    earlier = template(area, key, status="rejected", text="Hi {{name}}!!!")
    sent = area.client.post(path, json={**NOTICE, "replaces": earlier}).json()
    assert sent["replaces"] == earlier
    entry = area.db.admin_audit.find_one({"action": "app_notice.submit"})
    assert entry["before"]["text"] == "Hi {{name}}!!!"
    assert entry["after"]["text"] == "Hi {{name}}"


def test_a_student_reports_only_an_app_they_signed_in_with(area):
    db = area.db
    key = area.app()
    db.web_apps.update_one({"_id": key}, {"$unset": {"mini": ""}})
    path, body = f"/api/apps/{key}/report", {"reason": "It sends spam"}
    assert area.client.post(path, json=body).status_code == 404
    db.audit.insert_one(
        {
            "event": "consent.granted",
            "client_id": key,
            "user_id": str(area.me),
            "scopes": ["openid"],
            "at": now(),
        }
    )
    assert area.client.post(path, json={"reason": "no"}).status_code == 422
    for _ in range(2):
        area.redis.values.clear()
        assert area.client.post(path, json=body).status_code == 204
    assert db.mini_reports.count_documents({"open": True}) == 1
    mine = area.client.get("/api/connected-apps").json()["items"]
    assert [(row["id"], row["reported"]) for row in mine] == [(key, True)]
    become_admin(area)
    db.peer_reports.insert_one(
        {
            "_id": "p",
            "app_id": key,
            "sender_id": area.me,
            "reporter_id": ObjectId(),
            "resolved_at": None,
            "created_at": now(),
        }
    )
    shown = area.client.get(f"/api/admin/apps/{key}/reports").json()
    assert [row["reason"] for row in shown["mini"]] == ["It sends spam"]
    assert [(row["nickname"], row["count"]) for row in shown["senders"]] == [
        ("student", 1)
    ]


def test_connected_apps_explain_reasons_and_messages(area):
    key = area.app(
        "contacts:read",
        "school:read",
        mini={"scope_reasons": {"contacts:read": "To call", "school:read": "-"}},
        special_scopes=["messages:moderated"],
    )
    area.app("profile")
    area.consent(key, "contacts:read", "school:read")
    template(area, key, status="approved")
    items = area.client.get("/api/connected-apps").json()["items"]
    assert len(items) == 1
    assert items[0]["reasons"] == {"contacts:read": "To call"}
    assert items[0]["notices"] and items[0]["moderated"] and not items[0]["reported"]


def test_a_mini_app_learns_that_an_account_is_staff(area):
    key = area.app()
    session = area.session(key)
    assert "account_type" not in area.call(key, "21id", "me", session).json()
    area.db.user.update_one(
        {"_id": area.me}, {"$set": {"account_type": "sup", "campus": None}}
    )
    shown = area.call(key, "21id", "me", session).json()
    assert shown["account_type"] == "sup" and shown["campus"] is None
