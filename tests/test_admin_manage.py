"""Changes administrators make to a student. Synthetic data only."""

from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from bson import ObjectId

from web21 import hardware
from web21.sessions import now

from .test_api import client as client
from .test_management import portal as portal

WHY = {"reason": "support case"}
QUERY = "?reason=support+case"


@pytest.fixture
def world(portal):
    c, state, me, other = portal
    state.settings.global_admin_ids = str(me)
    state.settings.s3_bucket = "test"
    state.settings.auth_internal = "http://auth.test"
    state.settings.hardware_portal_token = "t" * 32
    state.db.web_devices.update_one(
        {}, {"$set": {"face_reauth": {"subject": me, "at": now()}}}
    )
    return c, state, me, other


def signed_in(db, uid, method="telegram", key="d1"):
    db.web_devices.insert_one(
        dict(
            _id=key,
            secret=key,
            expires=now() + timedelta(days=1),
            members={str(uid): method},
        )
    )


def destructive(uid, app_id):
    base = f"/api/admin/students/{uid}"
    return [
        ("delete", f"{base}/sessions/d1{QUERY}", None),
        ("post", f"{base}/sessions/end-all", WHY),
        ("delete", f"{base}/passkeys/pk{QUERY}", None),
        ("delete", f"{base}/factors{QUERY}", None),
        ("post", f"{base}/face/remove", WHY),
        ("delete", f"{base}/grants/app{QUERY}", None),
        ("delete", f"{base}/mini-consents/{app_id}{QUERY}", None),
        ("delete", f"{base}/photo{QUERY}", None),
    ]


def reversible(uid):
    base = f"/api/admin/students/{uid}"
    return [
        ("patch", f"{base}/profile", {**WHY, "name": "A"}),
        ("patch", f"{base}/sharing", {**WHY, "phone": "nobody"}),
        (
            "put",
            f"{base}/notification-pause",
            {**WHY, "direction": "send", "until": None},
        ),
        ("post", f"{base}/adm", WHY),
    ]


def nothing_changed(db):
    assert not db.admin_audit.count_documents({})
    assert not db.web_delivery_outbox.count_documents({})


def send(c, method, path, body):
    return c.request(method, path, json=body)


def test_other_students_cannot_change_anyone(world):
    c, state, me, other = world
    state.settings.global_admin_ids = ""
    for method, path, body in destructive(other, uuid4()) + reversible(other):
        assert send(c, method, path, body).status_code == 403, path
    nothing_changed(state.db)


def test_administrator_accounts_are_refused(world):
    c, state, me, other = world
    for method, path, body in destructive(me, uuid4()) + reversible(me):
        response = send(c, method, path, body)
        assert response.status_code == 403, path
        assert response.json()["code"] == "administrator_account"
    nothing_changed(state.db)


def test_destructive_changes_need_a_recent_sign_in(world):
    c, state, me, other = world
    state.db.web_devices.update_one(
        {}, {"$set": {"face_reauth.at": now() - timedelta(minutes=10)}}
    )
    for method, path, body in destructive(other, uuid4()):
        response = send(c, method, path, body)
        assert response.status_code == 428, path
    nothing_changed(state.db)


def test_end_one_session_once(world):
    c, state, me, other = world
    db = state.db
    signed_in(db, other)
    path = f"/api/admin/students/{other}/sessions/d1{QUERY}"
    assert c.delete(path).status_code == 204
    assert not db.web_devices.find_one({"_id": "d1"})
    assert db.admin_audit.find_one({"action": "student.session.end"})["actor"] == me
    assert db.web_delivery_outbox.find_one()["changes"] == ["sessions"]
    replay = c.delete(path)
    assert replay.status_code == 404
    assert db.web_delivery_outbox.count_documents({}) == 1


def test_end_all_sessions_keeps_them_when_oauth_fails(world):
    c, state, me, other = world
    db = state.db
    signed_in(db, other)
    state.hydra = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(500)),
        base_url="https://hydra",
    )
    path = f"/api/admin/students/{other}/sessions/end-all"
    assert c.post(path, json=WHY).status_code == 502
    assert db.web_devices.find_one({"_id": "d1"})
    nothing_changed(db)
    state.hydra = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(204)),
        base_url="https://hydra",
    )
    assert c.post(path, json=WHY).status_code == 204
    assert not db.web_devices.find_one({"_id": "d1"})
    assert db.admin_audit.find_one({"action": "student.sessions.end_all"})


def auth_api(monkeypatch, status=200):
    calls = []

    def post(url, json, headers, timeout):
        calls.append((url, json, headers))
        return httpx.Response(status, request=httpx.Request("POST", url))

    monkeypatch.setattr(hardware.httpx, "post", post)
    return calls


def passkey(db, uid):
    db.auth_passkeys.insert_one(dict(_id="pk", subject=str(uid), revoked_at=None))


def test_remove_passkey_revokes_it_and_its_sessions(world, monkeypatch):
    c, state, me, other = world
    db = state.db
    calls = auth_api(monkeypatch)
    passkey(db, other)
    signed_in(db, other, "passkey:pk")
    signed_in(db, other, "telegram", "d2")
    assert c.delete(f"/api/admin/students/{other}/passkeys/pk{QUERY}").is_success
    url, body, headers = calls[0]
    assert body == {"subject": str(other), "id": "pk"}
    assert headers["X-Actor-ID"] == str(me)
    assert not db.web_devices.find_one({"_id": "d1"})
    assert db.web_devices.find_one({"_id": "d2"})
    assert db.admin_audit.find_one({"action": "student.passkey.remove"})


def test_someone_elses_passkey_is_not_found(world, monkeypatch):
    c, state, me, other = world
    calls = auth_api(monkeypatch)
    passkey(state.db, ObjectId())
    response = c.delete(f"/api/admin/students/{other}/passkeys/pk{QUERY}")
    assert response.status_code == 404
    assert not calls
    nothing_changed(state.db)


@pytest.mark.parametrize("path", ["passkeys/pk", "factors"])
def test_auth_service_failure_changes_nothing(world, monkeypatch, path):
    c, state, me, other = world
    db = state.db
    auth_api(monkeypatch, 500)
    passkey(db, other)
    signed_in(db, other, "passkey:pk")
    response = c.delete(f"/api/admin/students/{other}/{path}{QUERY}")
    assert response.status_code == 503
    assert db.web_devices.find_one({"_id": "d1"})["members"]
    nothing_changed(db)


def test_remove_factors_ends_only_factor_sessions(world, monkeypatch):
    c, state, me, other = world
    db = state.db
    calls = auth_api(monkeypatch)
    signed_in(db, other, "passkey:pk", "d1")
    signed_in(db, other, "id_card:x", "d2")
    signed_in(db, other, "telegram", "d3")
    assert c.delete(f"/api/admin/students/{other}/factors{QUERY}").is_success
    assert calls[0][1] == {"subject": str(other)}
    assert [
        d["_id"] for d in db.web_devices.find({"_id": {"$in": ["d1", "d2", "d3"]}})
    ] == ["d3"]
    assert db.web_delivery_outbox.find_one()["changes"] == ["passkey", "id_card"]


def test_remove_face_drops_the_reference(world):
    c, state, me, other = world
    db = state.db
    db.web_profiles.insert_one(dict(_id=other, face_reference="x", face_generation=1))
    signed_in(db, other, "face:1")
    assert c.post(f"/api/admin/students/{other}/face/remove", json=WHY).is_success
    profile = db.web_profiles.find_one({"_id": other})
    assert "face_reference" not in profile and profile["face_generation"] == 2
    device = db.web_devices.find_one({"_id": "d1"})
    assert not device or str(other) not in device["members"]
    assert db.web_delivery_outbox.find_one()["changes"] == ["face"]


@pytest.mark.parametrize("status, expected", [(204, 204), (404, 204), (500, 502)])
def test_revoke_grant(world, status, expected):
    c, state, me, other = world
    db = state.db
    seen = []

    def hydra(request):
        seen.append(dict(request.url.params))
        return httpx.Response(status)

    state.hydra = httpx.Client(
        transport=httpx.MockTransport(hydra), base_url="https://hydra"
    )
    db.mini_consents.insert_one(dict(app_id="app", user_id=other))
    response = c.delete(f"/api/admin/students/{other}/grants/app{QUERY}")
    assert response.status_code == expected
    assert seen == [{"subject": str(other), "client": "app"}]
    if expected == 204:
        assert db.web_disconnected.find_one({"_id": f"{other}:app"})
        assert not db.mini_consents.find_one()
        assert db.admin_audit.find_one({"client_id": "app"})
    else:
        assert db.mini_consents.find_one()
        assert not db.web_disconnected.find_one()
        nothing_changed(db)


def test_revoke_mini_consent_once(world):
    c, state, me, other = world
    db = state.db
    app_id = str(uuid4())
    db.mini_consents.insert_one(dict(app_id=app_id, user_id=other))
    path = f"/api/admin/students/{other}/mini-consents/{app_id}{QUERY}"
    assert c.delete(path).status_code == 204
    assert not db.mini_consents.find_one()
    assert db.admin_audit.find_one({"app_id": app_id, "subject": other})
    assert c.delete(path).status_code == 404
    assert db.admin_audit.count_documents({}) == 1


def test_profile_edit_stores_fields_and_tells_the_student(world):
    c, state, me, other = world
    db = state.db
    path = f"/api/admin/students/{other}/profile"
    assert c.patch(path, json=WHY).json()["code"] == "nothing_to_change"
    assert c.patch(path, json={**WHY, "phone_number": "call me"}).status_code == 422
    assert c.patch(path, json={**WHY, "campus": "TAS"}).status_code == 422
    nothing_changed(db)
    body = {**WHY, "name": "Ann", "phone_number": "+998 90 123", "language": "ru"}
    assert c.patch(path, json=body).status_code == 204
    assert db.user.find_one({"_id": other})["language"] == "ru"
    profile = db.web_profiles.find_one({"_id": other})
    assert (profile["name"], profile["phone_number"]) == ("Ann", "+998 90 123")
    row = db.admin_audit.find_one({"action": "student.profile.update"})
    assert row["fields"] == ["language", "name", "phone_number"]
    assert "Ann" not in str(row)
    assert db.web_delivery_outbox.find_one()["changes"] == [
        "language",
        "name",
        "phone",
    ]
    assert c.patch(path, json={**WHY, "language": "uz"}).status_code == 204
    assert db.web_profiles.find_one({"_id": other})["name"] == "Ann"


def test_photo_is_removed_from_storage_once(world):
    c, state, me, other = world
    db = state.db
    deleted = []

    class Storage:
        def delete_object(self, **kwargs):
            deleted.append(kwargs)

    state.s3 = Storage()
    path = f"/api/admin/students/{other}/photo{QUERY}"
    assert c.delete(path).status_code == 404
    db.web_profiles.insert_one(dict(_id=other, photo="photos/x"))
    assert c.delete(path).status_code == 204
    assert deleted == [{"Bucket": "test", "Key": "photos/x"}]
    assert "photo" not in db.web_profiles.find_one({"_id": other})
    assert c.delete(path).status_code == 404
    assert len(deleted) == 1


def test_sharing_only_gets_more_private(world):
    c, state, me, other = world
    db = state.db
    db.web_profiles.insert_one(
        dict(_id=other, contact_sharing={"telegram": "everyone", "phone": "everyone"})
    )
    path = f"/api/admin/students/{other}/sharing"
    assert c.patch(path, json={**WHY, "phone": "everyone"}).status_code == 422
    assert c.patch(path, json=WHY).status_code == 422
    assert c.patch(path, json={**WHY, "phone": "nobody"}).status_code == 204
    sharing = db.web_profiles.find_one({"_id": other})["contact_sharing"]
    assert sharing == {"telegram": "everyone", "phone": "nobody"}


def test_notification_pause_and_resume(world):
    c, state, me, other = world
    db = state.db
    path = f"/api/admin/students/{other}/notification-pause"
    past = {**WHY, "direction": "send", "until": "2001-01-01T00:00:00Z"}
    assert c.put(path, json=past).json()["code"] == "invalid_date"
    until = (now() + timedelta(days=2)).replace(microsecond=0)
    body = {**WHY, "direction": "receive", "until": until.isoformat()}
    assert c.put(path, json=body).status_code == 204
    field = "notification_receive_paused_until"
    assert db.user.find_one({"_id": other})[field] == until
    assert c.put(path, json={**body, "until": None}).status_code == 204
    assert db.user.find_one({"_id": other})[field] is None
    actions = [r["action"] for r in db.admin_audit.find().sort("at")]
    assert actions == [
        "student.notifications.pause",
        "student.notifications.resume",
    ]


def test_adm_number_only_before_a_card(world):
    c, state, me, other = world
    db = state.db
    path = f"/api/admin/students/{other}/adm"
    db.web_cards.insert_one(dict(_id=other))
    assert c.post(path, json=WHY).status_code == 409
    assert not db.web_adm.find_one()
    db.web_cards.delete_one({"_id": other})
    assert c.post(path, json=WHY).status_code == 204
    assert db.web_adm.find_one({"_id": other})["adm"] is True


def test_notes_are_admin_only_and_stay_out_of_history(world):
    c, state, me, other = world
    db = state.db
    response = c.post(f"/api/admin/students/{me}/notes", json={"text": "secret note"})
    assert response.status_code == 201
    note = db.admin_notes.find_one({"_id": response.json()["id"]})
    assert note["author"] == me and note["text"] == "secret note"
    assert "secret note" not in str(list(db.admin_audit.find()))
    state.settings.global_admin_ids = ""
    refused = c.post(f"/api/admin/students/{other}/notes", json={"text": "x"})
    assert refused.status_code == 403
    assert db.admin_notes.count_documents({}) == 1
