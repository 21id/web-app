"""Administrator directory, re-sync, queues and review guards. Synthetic data only."""

import asyncio
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest

from web21 import administration
from web21.admin_students import indexes
from web21.sessions import now

from .test_api import client as client
from .test_management import portal as portal


@pytest.fixture
def admin(portal):
    c, state, me, other = portal
    state.settings.global_admin_ids = str(me)
    return c, state, me, other


def test_every_administrator_route_denies_other_students(portal):
    c, state, me, other = portal
    key, app = str(other), str(uuid4())
    calls = [
        ("get", "students", None),
        ("get", "students/facets", None),
        ("get", "students/" + key, None),
        ("post", "students/" + key, {"action": "verify", "reason": "test"}),
        ("post", f"students/{key}/sync", {"reason": "test"}),
        ("get", "sync-jobs/unknown", None),
        ("get", "audit", None),
        ("get", "counts", None),
        ("get", "community-suggestions", None),
        ("post", "community-suggestions/x", {"decision": "approve"}),
        ("get", "reports", None),
        ("post", f"reports/{key}/resolve", {"reason": "test"}),
        ("get", "app-actions", None),
        ("post", "app-actions/app.a.b", {"decision": "approve"}),
        ("post", f"apps/{app}/approve", None),
        ("get", "apps?scope=global", None),
        ("get", "review-queue", None),
        ("get", f"apps/{app}/history", None),
        ("get", "communities?scope=global", None),
        ("get", "community-groups", None),
        (
            "post",
            "community-groups",
            {"name": "a", "kind": "other", "community_ids": []},
        ),
        ("patch", "community-groups/x", {"name": "b"}),
        ("delete", "community-groups/x", None),
        ("get", "card-registry", None),
        ("get", "card-registry/" + key, None),
        ("get", "card-settings", None),
        (
            "post",
            "card-settings/waves",
            {"campus": "TAS", "code": "TAS", "wave": "Alpha", "number": 1},
        ),
        ("get", "tribes", None),
        (
            "patch",
            "tribes",
            {"campus": "TAS", "tribe": "a", "color": "#000000", "svg": ""},
        ),
    ]
    for method, path, body in calls:
        response = c.request(method, "/api/admin/" + path, json=body)
        assert response.status_code == 403, path
    assert c.post("/api/physical/" + key, json={"action": "approve"}).status_code == 403
    assert state.db.security_events.find_one(
        {"action": "admin.access", "outcome": "denied", "actor_id": me}
    )


def test_student_filters_combine_and_page(admin):
    c, state, me, other = admin
    db = state.db
    db.user.update_one(
        {"_id": other},
        {
            "$set": {
                "wave_name": "25_01_SAM",
                "parallel": "Core program",
            }
        },
    )
    twin = db.user.insert_one(
        dict(
            nickname="twin",
            is_verified=True,
            campus={"short_name": "SAM"},
            wave_name="25_01_SAM",
            parallel="I_SAM_1_010125",
        )
    ).inserted_id
    path = "/api/admin/students"
    both = c.get(path, params={"campus": "SAM", "wave": "25_01_SAM"}).json()
    assert both["total"] == 2
    one = c.get(
        path,
        params={"campus": "SAM", "wave": "25_01_SAM", "parallel": "intensive"},
    ).json()
    assert [r["id"] for r in one["items"]] == [str(twin)]
    assert c.get(path, params={"campus": "TAS", "q": "twin"}).json()["total"] == 0
    first = c.get(path, params={"campus": "SAM", "limit": 1}).json()
    second = c.get(
        path, params={"campus": "SAM", "limit": 1, "after": first["next"]}
    ).json()
    assert second["next"] is None and second["total"] == 2
    assert first["items"][0]["id"] != second["items"][0]["id"]
    facets = c.get(path + "/facets").json()
    assert {"value": "SAM", "count": 2} in facets["campuses"]
    assert c.get(path, params={"limit": 101}).status_code == 422


def test_double_sync_click_queues_one_job(admin):
    c, state, _, other = admin
    db = state.db
    asyncio.run(indexes(db))
    path = f"/api/admin/students/{other}/sync"
    assert c.post(path, json={}).status_code == 422
    first = c.post(path, json={"reason": "wave changed"})
    second = c.post(path, json={"reason": "wave changed"})
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    assert db.student_sync_jobs.count_documents({}) == 1
    job = c.get("/api/admin/sync-jobs/" + first.json()["job_id"]).json()
    assert job["status"] == "pending" and job["user_id"] == str(other)
    db.student_sync_jobs.update_one({}, {"$set": {"status": "done"}})
    assert c.post(path, json={"reason": "again"}).json() != first.json()
    assert db.security_events.find_one(
        {"action": "admin.student.sync", "subject_id": other}
    )


def test_relink_revokes_face_id_and_face_sessions(admin):
    c, state, _, other = admin
    db = state.db
    db.web_profiles.insert_one(
        dict(_id=other, face_reference=b"synthetic", face_generation=1)
    )
    db.web_devices.insert_one(
        dict(
            secret="synthetic-device",
            expires=now() + timedelta(days=1),
            members={str(other): "face:1", "keep": 1},
        )
    )
    body = {"action": "telegram", "telegram_id": 555, "reason": "new phone"}
    assert c.post(f"/api/admin/students/{other}", json=body).is_success
    assert "face_reference" not in db.web_profiles.find_one({"_id": other})
    device = db.web_devices.find_one({"secret": "synthetic-device"})
    assert str(other) not in device["members"]


def declare_action(db, status="pending"):
    db.app_actions.insert_one(
        dict(
            _id="app.rooms.book",
            app_id="a",
            name="book",
            titles={"en": "Book a room"},
            status=status,
            created_at=now(),
        )
    )


def seen_action(c, status="pending"):
    rows = c.get("/api/admin/app-actions", params={"status": status}).json()["items"]
    return rows[0]["revision"]


def test_reviews_require_a_reason_and_a_pending_state(admin):
    c, state, _, other = admin
    db = state.db
    declare_action(db)
    db.community_suggestions.insert_one(
        dict(_id="s", user_id=other, title="t", status="pending", created_at=now())
    )
    for path, collection, seen in (
        (
            "/api/admin/app-actions/app.rooms.book",
            db.app_actions,
            {"revision": seen_action(c)},
        ),
        ("/api/admin/community-suggestions/s", db.community_suggestions, {}),
    ):
        response = c.post(path, json={**seen, "decision": "reject"})
        assert response.status_code == 422
        assert response.json()["code"] == "reason_required"
        assert collection.find_one()["status"] == "pending"
        body = {**seen, "decision": "reject", "reason": "not suitable"}
        assert c.post(path, json=body).is_success
        assert c.post(path, json={**seen, "decision": "approve"}).status_code == 409
        assert collection.find_one()["status"] == "rejected"


def test_action_edited_after_opening_is_not_approved(admin):
    c, state, *_ = admin
    declare_action(state.db)
    seen = seen_action(c)
    state.db.app_actions.update_one({}, {"$set": {"titles": {"en": "Delete rooms"}}})
    path = "/api/admin/app-actions/app.rooms.book"
    for body in ({"revision": seen}, {}):
        response = c.post(path, json={**body, "decision": "approve"})
        assert response.status_code == 409
        assert response.json()["code"] == "revision_changed"
    assert state.db.app_actions.find_one()["status"] == "pending"


def test_withdrawing_an_approved_action_is_recent_and_final(admin):
    c, state, *_ = admin
    declare_action(state.db, "approved")
    path = "/api/admin/app-actions/app.rooms.book"
    body = {
        "decision": "reject",
        "reason": "misused",
        "revision": seen_action(c, "approved"),
    }
    proof = state.db.web_devices.find_one()["face_reauth"]
    state.db.web_devices.update_one(
        {}, {"$set": {"face_reauth.at": now() - timedelta(hours=1)}}
    )
    assert c.post(path, json=body).status_code == 428
    assert state.db.app_actions.find_one()["status"] == "approved"
    state.db.web_devices.update_one({}, {"$set": {"face_reauth": proof}})
    state.db.web_devices.update_one({}, {"$set": {"face_reauth.at": now()}})
    assert c.post(path, json=body).is_success
    assert state.db.app_actions.find_one()["withdrawn_at"]
    # Even if it is submitted again, it can no longer be approved.
    state.db.app_actions.update_one({}, {"$set": {"status": "pending"}})
    again = {"decision": "approve", "revision": seen_action(c)}
    assert c.post(path, json=again).status_code == 409


def test_application_changed_after_opening_is_not_accepted(admin):
    c, state, _, other = admin
    key = str(uuid4())
    state.db.web_apps.insert_one(
        dict(
            _id=key,
            owner=other,
            status="approved",
            name="App",
            scopes=["openid"],
            change={"name": "App two", "tos_url": "https://example.org/a"},
        )
    )
    path = "/api/admin/apps/" + key
    shown = c.get(path).json()
    assert {row["field"] for row in shown["changes"]} == {"name", "tos_url"}
    state.db.web_apps.update_one(
        {}, {"$set": {"change.tos_url": "https://example.org/b"}}
    )
    body = {"revision": shown["revision"]}
    response = c.post(path + "/accept-change", json=body)
    assert response.json()["code"] == "revision_changed"
    assert state.db.web_apps.find_one()["name"] == "App"


def test_stale_review_never_reaches_hydra(admin, monkeypatch):
    c, state, _, other = admin
    key = str(uuid4())
    state.db.web_apps.insert_one(
        dict(
            _id=key,
            owner=other,
            status="approved",
            name="App",
            scopes=["openid"],
            change={"name": "App two"},
        )
    )
    path = "/api/admin/apps/" + key
    body = {"revision": c.get(path).json()["revision"]}
    calls = []
    hydra = httpx.Client(
        transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(200)),
        base_url="https://hydra",
    )
    monkeypatch.setattr(state, "hydra", hydra, raising=False)

    def edit_meanwhile(*args, **kwargs):
        # After the first revision check, before the row is reserved.
        state.db.web_apps.update_one({}, {"$set": {"change.name": "App three"}})

    monkeypatch.setattr(administration, "audit", edit_meanwhile)
    response = c.post(path + "/accept-change", json=body)
    assert response.status_code == 409
    assert response.json()["code"] == "revision_changed"
    assert not calls
    assert "review_hold" not in state.db.web_apps.find_one()


def test_suspension_can_be_retried_after_hydra_forgot_the_client(admin, monkeypatch):
    c, state, _, other = admin
    key = str(uuid4())
    state.db.web_apps.insert_one(
        dict(_id=key, owner=other, status="approved", name="App", scopes=["openid"])
    )
    gone = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(404)),
        base_url="https://hydra",
    )
    monkeypatch.setattr(state, "hydra", gone)
    path = f"/api/admin/apps/{key}/suspend"
    assert c.post(path, json={"reason": "abuse report"}).is_success
    assert state.db.web_apps.find_one()["status"] == "suspended"


def test_relink_ends_remembered_oauth_logins(admin, monkeypatch):
    c, state, _, other = admin
    calls = []

    def hydra(request):
        calls.append((request.method, str(request.url)))
        return httpx.Response(204)

    client_ = httpx.Client(
        transport=httpx.MockTransport(hydra), base_url="https://hydra"
    )
    monkeypatch.setattr(state, "hydra", client_)
    body = {"action": "invalidate", "reason": "account recovery"}
    assert c.post(f"/api/admin/students/{other}", json=body).is_success
    assert (
        "DELETE",
        f"https://hydra/admin/oauth2/auth/sessions/login?subject={other}",
    ) in calls
    # Every app's tokens end too, not only the CLI's: Hydra would keep renewing them.
    assert (
        "DELETE",
        f"https://hydra/admin/oauth2/auth/sessions/consent?subject={other}&all=true",
    ) in calls


def test_report_resolution_lifts_the_pause_once(admin):
    c, state, me, other = admin
    db = state.db
    db.peer_reports.insert_one(
        dict(
            _id="r",
            reporter_id=me,
            sender_id=other,
            source="peer",
            created_at=now(),
            resolved_at=None,
        )
    )
    db.notification_pauses.insert_one(
        dict(_id=other, reason="reports", created_at=now(), resolved_by=None)
    )
    assert c.get("/api/admin/counts").json()["reports"] == 1
    row = c.get("/api/admin/reports").json()["items"][0]
    assert row["sender_id"] == str(other) and row["reporters"] == 1
    path = f"/api/admin/reports/{other}/resolve"
    assert c.post(path, json={}).status_code == 422
    assert c.post(path, json={"reason": "checked"}).is_success
    assert db.notification_pauses.find_one()["resolved_by"] == me
    assert c.get("/api/admin/reports").json()["items"] == []
    assert c.post(path, json={"reason": "checked"}).status_code == 409


def test_audit_search_filters_by_subject_and_action(admin):
    c, state, me, other = admin
    c.get(f"/api/admin/students/{other}")
    found = c.get(
        "/api/admin/audit", params={"subject": "other", "action": "admin.student"}
    ).json()["items"]
    assert [(r["action"], r["actor_id"]) for r in found] == [
        ("admin.student.view", str(me))
    ]
    empty = c.get("/api/admin/audit", params={"subject": "nobody"}).json()
    assert empty == {"items": [], "next": None}


def test_wave_number_editable_until_used_and_codes_do_not_burn_serials(admin):
    c, state, me, _ = admin
    db = state.db
    path = "/api/admin/card-settings"
    missing = c.get(path).json()["missing"]
    assert {"campus": "TAS", "wave": "Alpha", "students": 1} in missing
    body = dict(campus="TAS", code="TAS", wave="Alpha", number=1)
    assert c.post(path + "/waves", json=body).is_success
    serials = db.web_counters.find_one({"_id": "campuses"})["value"]
    taken = dict(campus="SAM", code="TAS", wave="Beta", number=1)
    db.user.update_one({"nickname": "other"}, {"$set": {"wave_name": "Beta"}})
    assert c.post(path + "/waves", json=taken).status_code == 409
    assert db.web_counters.find_one({"_id": "campuses"})["value"] == serials
    assert c.post(path + "/waves", json={**body, "number": 2}).is_success
    assert db.web_waves.find_one()["number"] == 2
    db.web_cards.insert_one(
        dict(_id=me, student_id="01 002 001", document="DTAS 000001")
    )
    used = c.post(path + "/waves", json={**body, "number": 3})
    assert used.status_code == 409 and used.json()["code"] == "wave_in_use"


def test_failed_oauth_logout_leaves_the_identity_unchanged(admin, monkeypatch):
    c, state, _, other = admin
    broken = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(500)),
        base_url="https://hydra",
    )
    monkeypatch.setattr(state, "hydra", broken)
    body = {"action": "telegram", "telegram_id": 555, "reason": "new phone"}
    response = c.post(f"/api/admin/students/{other}", json=body)
    assert response.status_code == 502
    assert response.json()["code"] == "sessions_not_ended"
    assert state.db.user.find_one({"_id": other})["telegram_id"] == 888


def test_identity_actions_are_not_offered_for_administrators(admin):
    c, _, me, other = admin
    own = c.get(f"/api/admin/students/{me}").json()["actions"]
    assert own == ["cancel_auth"]
    theirs = c.get(f"/api/admin/students/{other}").json()["actions"]
    assert theirs == ["cancel_auth", "telegram", "invalidate"]


def test_student_search_combines_linked_factors_apps_and_dates(admin):
    c, state, me, other = admin
    db = state.db
    db.user.update_one(
        {"_id": other},
        {"$set": {"verified_at": now() - timedelta(days=30), "parallel": "I_TAS_1"}},
    )
    db.auth_passkeys.insert_one(
        dict(_id="k", subject=str(other), public_key=b"", counter=0, revoked_at=None)
    )
    db.web_apps.insert_one(
        dict(_id="a", name="Rooms", owner=other, status="approved", client_id="a")
    )
    db.web_tribes.insert_one(dict(campus="SAM", name="Lions", members=[other]))

    def found(**params):
        response = c.get("/api/admin/students", params=params)
        assert response.is_success, response.text
        return {row["id"] for row in response.json()["items"]}

    everyone = found()
    assert str(me) in everyone and str(other) in everyone
    narrowed = dict(passkey="yes", owner="yes", tribe="Lions", parallel="intensive")
    assert found(**narrowed) == {str(other)}
    assert found(**narrowed, card="yes") == set()
    assert str(other) not in found(passkey="no")
    old = (now() - timedelta(days=20)).date().isoformat()
    assert found(registered_to=old, passkey="yes") == {str(other)}
    assert found(registered_from=old, passkey="yes") == set()
    assert c.get("/api/admin/students", params={"passkey": "maybe"}).status_code == 422
    apps = c.get("/api/admin/apps", params={"scope": "global", "owner": "oth"})
    assert [row["id"] for row in apps.json()["items"]] == ["a"]
    assert not c.get(
        "/api/admin/apps", params={"scope": "global", "owner": "nobody"}
    ).json()["items"]


def test_only_core_waves_are_numbered(admin):
    c, state, _, other = admin
    db = state.db
    path = "/api/admin/card-settings"
    seen = db.user.find_one({"wave_name": "Alpha"})
    body = dict(campus="TAS", code="TAS", wave="Alpha", number=1)
    assert seen and c.post(path + "/waves", json=body).is_success
    db.user.update_one(
        {"_id": other},
        {
            "$set": {
                "campus": {"short_name": "TAS"},
                "wave_name": "Pool",
                "parallel": "I_TAS_1",
            }
        },
    )
    missing = c.get(path).json()["missing"]
    assert all(row["wave"] != "Pool" for row in missing)
    refused = c.post(path + "/waves", json={**body, "wave": "Pool", "number": 2})
    assert refused.status_code == 409
    assert refused.json()["code"] == "wave_is_intensive"
    assert db.web_waves.count_documents({}) == 1
