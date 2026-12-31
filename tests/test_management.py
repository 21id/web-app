from datetime import timedelta
from io import BytesIO
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from bson import ObjectId

from web21.administration import revision
from web21.main import app
from web21.onboarding import digest
from web21.physical import REVIEWED
from web21.sessions import now

from .test_api import client as client
from .test_login import signed


@pytest.fixture
def portal(client, monkeypatch):
    assert client.post("/api/login", json=signed(True)).is_success
    state = app.state
    monkeypatch.setattr(state, "synthetic_demo", True, raising=False)
    me = state.db.user.find_one()["_id"]
    other = state.db.user.insert_one(
        dict(
            nickname="other",
            is_verified=True,
            telegram_id=888,
            campus={"short_name": "SAM"},
            telegram_username="other_tg",
        )
    ).inserted_id
    return client, state, me, other


def test_restrict_directory_and_cancel(portal):
    c, state, me, other = portal
    path = "/api/admin/students"
    assert c.get(path).status_code == 403
    assert c.get("/api/admin/audit").status_code == 403
    state.settings.global_admin_ids = str(me)
    assert c.get(path + "?q=888").json()["items"][0]["nickname"] == "other"
    assert c.get(path + "?q=oth").json()["items"][0]["id"] == str(other)
    assert c.get(path, headers={"X-21ID-Account": str(other)}).status_code == 409
    db = state.db
    db.auth_attempt.insert_one(
        dict(user_id=str(other), completed=False, status="pending", code_hash="private")
    )
    db.web_logins.insert_one(
        dict(
            nickname="other",
            expires_at=now() + timedelta(seconds=30),
            method="email",
            mac="private",
        )
    )
    path += "/" + str(other)
    assert "private" not in c.get(path).text
    assert c.post(
        path, json={"action": "cancel_auth", "reason": "student request"}
    ).is_success
    assert db.auth_attempt.find_one()["status"] == "locked"
    assert not db.web_logins.find_one()
    assert c.post(
        path,
        json={"action": "telegram", "telegram_id": 555, "reason": "confirmed update"},
    ).is_success
    assert db.user.find_one({"_id": other})["telegram_id"] == 555
    assert db.community_id_refresh.find_one({"_id": other})["status"] == "pending"
    assert db.admin_audit.find_one({"actor": me, "action": "student.telegram"})
    assert (
        c.post(
            "/api/admin/students/" + str(me),
            json={"action": "invalidate", "reason": "testing"},
        ).status_code
        == 403
    )


def test_community_boundaries_and_consent(portal):
    c, state, me, other = portal
    db = state.db
    base = "/api/admin/communities"
    invite = c.post(base, json={"title": "Test group"}).json()
    token = parse_qs(urlsplit(invite["url"]).query)["startgroup"][0]
    draft = db.community_attach.find_one({"_id": digest(token), "user_id": me})
    assert draft and draft["expires_at"] > now()
    key = draft["community_id"]
    path = base + "/" + key
    db.chat.insert_one(
        dict(community_id=key, owner_id=other, title="Test", is_configured=True)
    )
    assert c.get(path).status_code == 403
    db.chat.update_one({}, {"$set": {"manager_ids": [me]}})
    assert c.get(path).json()["role"] == "manager"
    assert c.post(path + "/manager", json={"nickname": "other"}).status_code == 403
    assert (
        c.post(
            path + "/moderate", json=dict(nickname="other", action="ban", reason="test")
        ).status_code
        == 403
    )
    assert c.post(
        path + "/settings", json=dict(title="Hijack", moderation={"anti_spam": True})
    ).is_success
    assert db.chat.find_one()["title"] == "Test"
    assert db.chat.find_one()["moderation"]["anti_spam"]
    db.community_membership.insert_one(
        dict(community_id=key, user_id=me, is_current=False)
    )
    assert c.get(path).json()["former"] == 0
    payload = dict(audience="former", text="Hello", confirmed_count=1)
    assert c.post(path + "/announce", json=payload).status_code == 409
    assert c.post(path + "/subscription", json={"enabled": True}).is_success
    assert c.get(path).json()["former"] == 1
    assert c.post(path + "/announce", json=payload).is_success
    assert db.community_announcement.find_one()["actor_is_admin"] is False
    db.chat.update_one({}, {"$set": {"owner_id": me, "manager_ids": []}})
    assert c.post(path + "/manager", json={"nickname": "@other_tg"}).is_success
    assert db.chat.find_one()["manager_ids"] == [other]
    assert c.post(
        path + "/manager", json={"nickname": "other", "remove": True}
    ).is_success
    assert db.chat.find_one()["manager_ids"] == []


def test_app_manager_cannot_approve_or_delegate(portal):
    c, state, me, other = portal
    key = str(uuid4())
    db = state.db
    db.web_apps.insert_one(
        dict(
            _id=key,
            owner=other,
            manager_ids=[me],
            status="pending",
            name="App",
            scopes=["openid"],
        )
    )
    path = "/api/admin/apps/" + key
    assert c.get("/api/admin/apps").json()["items"][0]["id"] == key
    assert c.post(path + "/manager", json={"nickname": "student"}).status_code == 403
    assert c.post(path + "/approve").status_code == 403
    state.settings.global_admin_ids = str(me)
    seen = {"revision": c.get(path).json()["revision"]}
    assert c.post(path + "/reject", json=seen).status_code == 422
    assert c.post(path + "/suspend", json={"reason": "not live"}).status_code == 409
    assert db.web_apps.find_one()["status"] == "pending"
    body = {**seen, "reason": "broken callback"}
    assert c.post(path + "/reject", json=body).is_success
    assert db.web_apps.find_one()["status"] == "rejected"
    assert db.web_apps.find_one()["review_reason"] == "broken callback"
    assert c.post(path + "/approve").status_code == 409


def test_physical_print_snapshot_and_lifecycle(portal, monkeypatch):
    c, state, me, _ = portal
    db = state.db
    store = Mock()
    store.get_object.return_value = {"Body": BytesIO(b"photo")}
    store.generate_presigned_url.return_value = "https://example.org/image"
    monkeypatch.setattr(state, "s3", store, raising=False)
    state.settings.s3_bucket = "test"
    db.web_profiles.insert_one(dict(_id=me, photo="first", name="A", surname="B"))
    db.web_cards.insert_one(
        dict(_id=me, student_id="01 001 001", document="STAS000001")
    )
    db.web_campuses.insert_one({"_id": "TAS", "number": 1, "code": "TAS"})
    path = "/api/physical"
    assert c.get("/api/admin/card-registry").status_code == 403
    payload = dict(
        version=c.get(path).json()["version"], approve=True, card_type="21ID Original"
    )
    assert c.post(path, json={**payload, "approve": False}).status_code == 422
    db.web_profiles.update_one({}, {"$set": {"photo": "new"}})
    assert c.post(path, json=payload).status_code == 409
    payload["version"] = c.get(path).json()["version"]
    assert c.post(path, json=payload).is_success
    assert c.post(path, json=payload).status_code == 409
    row = db.physical_cards.find_one()
    assert row["details"]["photo"].startswith("profiles/print/")
    assert "document" not in row and "document" not in row["details"]
    assert row["details"]["name"] == "A" and row["details"]["surname"] == "B"
    counters = list(db.web_counters.find())
    for _ in range(2):
        assert c.get(path).json()["rows"][0]["document"] is None
    assert db.physical_cards.find_one() == row
    assert list(db.web_counters.find()) == counters
    key = str(row["_id"])

    def act(action, **kw):
        row = db.physical_cards.find_one({"_id": ObjectId(key)})
        seen = revision(row, REVIEWED)
        body = dict(action=action, reason="synthetic reason", revision=seen, **kw)
        return c.post(path + "/" + key, json=body).status_code

    assert act("approve") == 403
    state.settings.global_admin_ids = str(me)
    assert act("activate") == 409
    assert act("approve") == 200
    unpaid = db.physical_cards.find_one({"_id": row["_id"]})
    assert act("produce", uid="0412345678ABCD") == 409
    assert act("provision") == 409
    assert db.physical_cards.find_one({"_id": row["_id"]}) == unpaid
    # A historical print number alone does not authorize new inventory.
    db.physical_cards.update_one(
        {"_id": row["_id"]},
        {"$set": {"document": "CTAS 000001", "details.document": "CTAS 000001"}},
    )
    number_only = db.physical_cards.find_one({"_id": row["_id"]})
    assert act("produce") == 409
    assert act("produce", uid="0412345678ABCD") == 409
    assert db.physical_cards.find_one({"_id": row["_id"]}) == number_only
    # Historical inventory already has a bound chip.
    db.physical_cards.update_one(
        {"_id": row["_id"]}, {"$set": {"uid": "0412345678ABCD"}}
    )
    assert act("produce", uid="0412345678ABCE") == 409
    assert act("produce", uid="0412345678ABCD") == 200
    assert act("issue") == 409
    assert act("provision") == 503
    db.physical_cards.update_one({}, {"$set": {"key_ref": "vault-private-reference"}})
    assert act("issue") == 200
    assert act("activate") == 200
    detail = c.get("/api/admin/card-registry/" + key)
    assert detail.json()["actions"] == ["revoke", "replace"]
    assert "vault-private-reference" not in detail.text
    assert act("replace") == 200
    assert db.physical_cards.find_one()["status"] == "revoked"
    assert "open_subject" not in db.physical_cards.find_one()
    payload["version"] = c.get(path).json()["version"]
    store.get_object.return_value = {"Body": BytesIO(b"photo")}
    assert c.post(path, json=payload).is_success
    replacement = db.physical_cards.find_one({"status": "submitted"})
    assert "document" not in replacement and "document" not in replacement["details"]


def test_hardware_browser_binding_and_revoked_session(portal, monkeypatch):
    c, state, me, _ = portal
    db = state.db
    assert c.post("/api/hardware/devices").status_code == 503
    db.auth_passkeys.insert_one(dict(_id="key", subject=str(me), revoked_at=None))

    def call(state, path, **params):
        if path == "passkey/login/options":
            return {"ceremony": "x" * 43, "publicKey": {}}
        if path == "passkey/login/verify":
            assert params["binding"] == digest(c.cookies.get("__Host-21hardware"))
            return {"proof": "unused-by-client"}
        assert path == "proof/consume" and params["proof"] == "unused-by-client"
        return dict(method="passkey", id="key", subject=str(me))

    monkeypatch.setattr("web21.hardware.call", call)
    path = "/api/hardware/login"
    body = {"ceremony": "x" * 43, "credential": {}}
    assert c.post(path + "/verify", json=body).status_code == 410
    assert c.post(path + "/options").is_success
    assert c.post(path + "/verify", json=body).json() == {"status": "approved"}
    assert c.get("/api/me").is_success
    db.auth_passkeys.update_one({}, {"$set": {"revoked_at": now()}})
    assert c.get("/api/me").status_code == 401


def test_a_new_passkey_needs_a_recent_sign_in(portal, monkeypatch):
    c, state, me, _ = portal
    asked = []

    def call(state, path, **params):
        asked.append(params["subject"])
        return {"ceremony": "x" * 43, "publicKey": {}}

    monkeypatch.setattr("web21.hardware.call", call)
    path = "/api/hardware/register/options"
    assert c.post(path).is_success
    state.db.web_devices.update_one(
        {}, {"$set": {"face_reauth.at": now() - timedelta(minutes=6)}}
    )
    stale = c.post(path)
    assert stale.status_code == 428
    assert stale.json()["code"] == "recent_sign_in_required"
    assert asked == [str(me)]


def test_card_sign_in_is_offered_only_with_a_reader(portal, monkeypatch):
    c, state, _, _ = portal
    assert c.get("/api/config").json()["hardware_cards"] is False
    state.settings.hardware_portal_token = "h" * 32
    answers = [{"passkey": True, "id_card": False}]
    monkeypatch.setattr("web21.hardware.call", lambda *a, **k: answers.pop())
    monkeypatch.setattr(state, "hardware_cards", (None, True), raising=False)
    for _ in range(2):  # Asked once, then remembered.
        config = c.get("/api/config").json()
        assert config["hardware"] is True and config["hardware_cards"] is False


def test_app_overview_does_not_disclose_private_management(portal):
    c, state, me, other = portal
    key = str(uuid4())
    state.db.web_apps.insert_one(
        dict(
            _id=key,
            name="Atlas",
            owner=other,
            status="pending",
            manager_ids=[],
            domain="example.org",
            description="Sign-in demo",
            test_client_id="private",
        )
    )
    path = "/api/apps/" + key + "/overview"
    assert c.get(path).status_code == 404
    state.db.web_apps.update_one({}, {"$set": {"status": "approved"}})
    assert c.get(path).json() == dict(
        name="Atlas",
        domain="example.org",
        description="Sign-in demo",
        accounts=[],
        icon_url="",
    )
    assert c.post("/api/apps/" + key + "/test-token").status_code == 404
    assert c.get("/api/me").json()["apps"] == []
    state.db.web_devices.update_one({}, {"$set": {"members." + str(other): 888}})
    assert c.get(path).json()["accounts"] == [{"id": str(other), "nickname": "other"}]


def test_hardware_qr_binds_account_and_scan(portal, monkeypatch):
    c, state, me, _ = portal
    token = "B" * 43
    state.db.auth_qr.insert_one(
        dict(
            scan=digest(token), state="pending", expires_at=now() + timedelta(minutes=1)
        )
    )
    calls = []

    def call(state, path, **params):
        calls.append((path, params))
        if path.endswith("/options"):
            return dict(ceremony="C" * 43, publicKey={})
        if path.endswith("/verify"):
            assert params["subject"] == str(me)
            if params["binding"] != calls[0][1]["binding"]:
                from fastapi import HTTPException

                raise HTTPException(403)
            return dict(subject=str(me), proof="private")
        assert (
            path == "qr/approve"
            and params["scan"] == token
            and params["proof"] == "private"
        )
        return {"ok": True}

    monkeypatch.setattr("web21.hardware.call", call)
    base = "/api/hardware/approve-qr/"
    assert c.post(base + "begin", json={"scan": token}).is_success
    data = dict(scan="A" * 43, credential={}, ceremony="C" * 43)
    assert c.post(base + "finish", json=data).status_code == 403
    assert c.post(base + "finish", json={**data, "scan": token}).json() == {"ok": True}
    assert c.post(base + "finish", json={**data, "scan": token}).status_code == 410


def test_reading_legacy_physical_cards_does_not_mint_numbers(portal):
    c, state, me, _ = portal
    db = state.db
    details = {"campus": "TAS", "document": "STAS000042", "photo": ""}
    key = db.physical_cards.insert_one(
        {"subject": me, "details": details, "status": "production"}
    ).inserted_id
    original = db.physical_cards.find_one({"_id": key})
    counters = list(db.web_counters.find())
    for _ in range(2):
        assert c.get("/api/physical").status_code == 200
    assert db.physical_cards.find_one({"_id": key}) == original
    assert list(db.web_counters.find()) == counters


def test_phone_passkey_qr_requires_proof_and_original_browser(portal):
    c, state, me, _ = portal
    started = c.post("/api/hardware/phone/start", json={})
    assert started.status_code == 200
    pair = started.json()
    record = state.db.auth_qr.find_one({"scan": digest(pair["scan"])})
    assert record["purpose"] == "portal_passkey"
    shown = c.post("/api/qr/preview", json={"token": pair["scan"]}).json()
    assert shown["device"] == "Browser" and shown["ip"] == "testclient"
    assert (
        c.post(
            "/api/qr/decision", json={"token": pair["scan"], "approve": True}
        ).status_code
        == 403
    )
    assert (
        c.post("/api/hardware/phone/poll", json={"poll": "A" * 43}).json()["status"]
        == "expired"
    )
    state.db.auth_passkeys.insert_one(
        {"_id": "phone-key", "subject": str(me), "revoked_at": None}
    )
    state.db.auth_qr.update_one(
        {"_id": record["_id"]},
        {
            "$set": {
                "state": "approved",
                "subject": str(me),
                "method": "passkey",
                "credential_id": "phone-key",
            }
        },
    )
    assert (
        c.post("/api/hardware/phone/poll", json={"poll": pair["poll"]}).json()["status"]
        == "approved"
    )
    assert (
        c.post("/api/hardware/phone/poll", json={"poll": pair["poll"]}).json()["status"]
        == "expired"
    )


def test_assigned_management_scope_and_global_authorization(portal):
    c, state, me, other = portal
    db = state.db
    apps = "/api/admin/apps"
    groups = "/api/admin/communities"
    managed_app, unrelated_app = str(uuid4()), str(uuid4())
    db.web_apps.insert_many(
        [
            dict(_id=managed_app, name="Assigned", owner=other, manager_ids=[me]),
            dict(_id=unrelated_app, name="Unrelated", owner=other),
        ]
    )
    db.chat.insert_many(
        [
            dict(community_id="assigned", owner_id=me),
            dict(community_id="unrelated", owner_id=other),
        ]
    )
    for path in (apps, groups, apps + "/" + managed_app, groups + "/assigned"):
        assert c.get(path + "?scope=global").status_code == 403

    def check_assigned():
        scope = "?scope=assigned"
        assert [a["id"] for a in c.get(apps + scope).json()["items"]] == [managed_app]
        assert c.get(apps + "/" + managed_app + scope).status_code == 200
        assert c.get(apps + "/" + unrelated_app + scope).status_code == 403
        assert [g["id"] for g in c.get(groups + scope).json()["rows"]] == ["assigned"]
        assert c.get(groups + "/assigned" + scope).json()["role"] == "owner"
        assert c.get(groups + "/unrelated" + scope).status_code == 403

    check_assigned()
    state.settings.global_admin_ids = str(me)
    check_assigned()
    assert c.get(apps + "?scope=global").json()["total"] == 2
    assert len(c.get(groups + "?scope=global").json()["rows"]) == 2
    assert c.get(apps + "/" + unrelated_app + "?scope=global").status_code == 200
    assert c.get(groups + "/unrelated?scope=global").json()["role"] == "admin"


def test_card_settings_require_admin_and_keep_issued_numbers(portal):
    from web21.cards import indexes

    c, state, me, _ = portal
    db = state.db
    indexes(db)
    db.user.update_one({"_id": me}, {"$set": {"wave_name": "26_01_TAS"}})
    path = "/api/admin/card-settings"
    settings = dict(campus="TAS", code="TAS", wave="26_01_TAS", number=1)
    assert c.get(path).status_code == 403
    assert c.post(path + "/waves", json=settings).status_code == 403
    state.settings.global_admin_ids = str(me)
    assert c.post(path + "/waves", json=settings).status_code == 200
    assert c.post(path + "/waves", json=settings).status_code == 200
    assert c.get(path).json() == dict(
        campuses=[dict(name="TAS", code="TAS", number=1)],
        waves=[dict(campus="TAS", wave="26_01_TAS", number=1, cards=0, editable=True)],
        missing=[],
        tribes=[],
    )
    card = dict(_id=me, student_id="01 001 001", document="DTAS 000001")
    db.web_cards.insert_one(card)
    for change in (dict(code="NEW"), dict(number=2)):
        assert c.post(path + "/waves", json={**settings, **change}).status_code == 409
    assert (
        c.post(path + "/waves", json={**settings, "wave": "unknown"}).status_code == 404
    )
    assert db.web_cards.find_one({"_id": me}) == card
    assert db.admin_audit.find_one({"actor": me, "action": "cards.configure_wave"})


def test_physical_application_edge_cases(portal, monkeypatch):
    c, state, me, _ = portal
    db = state.db
    store = Mock()
    store.get_object.side_effect = lambda **kw: {"Body": BytesIO(b"photo")}
    store.generate_presigned_url.return_value = "https://example.org/image"
    monkeypatch.setattr(state, "s3", store, raising=False)
    state.settings.s3_bucket = "test"
    db.web_profiles.insert_one(dict(_id=me, photo="first", name="A", surname="B"))
    db.web_cards.insert_one(
        dict(_id=me, student_id="01 001 001", document="DTAS 000001")
    )
    path = "/api/physical"
    payload = dict(
        version=c.get(path).json()["version"], approve=True, card_type="21ID Original"
    )
    # A verified name and photo suffice; applying does not require numbering setup.
    assert db.web_campuses.count_documents({}) == 0
    assert c.post(path, json={**payload, "card_type": "Other"}).status_code == 422
    assert c.post(path, json=payload).is_success
    key = str(db.physical_cards.find_one()["_id"])
    state.settings.global_admin_ids = str(me)

    def act(action, reason="synthetic reason", **kw):
        row = db.physical_cards.find_one({"_id": ObjectId(key)})
        seen = revision(row, REVIEWED)
        body = dict(action=action, reason=reason, revision=seen, **kw)
        return c.post(path + "/" + key, json=body).status_code

    assert act("reject", reason="") == 422
    assert act("replace") == 409  # nothing to revoke before approval
    assert act("reject") == 200
    assert act("approve") == 409  # terminal
    assert "open_subject" not in db.physical_cards.find_one()
    payload["version"] = c.get(path).json()["version"]
    assert c.post(path, json=payload).is_success  # may reapply after rejection
    row = db.physical_cards.find_one({"status": "submitted"})
    key = str(row["_id"])
    assert "document" not in row and "document" not in row["details"]
    assert act("approve") == 200
    unpaid = db.physical_cards.find_one({"_id": row["_id"]})
    assert act("produce", uid="0412345678ABCD") == 409
    assert act("provision") == 409
    assert db.physical_cards.find_one({"_id": row["_id"]}) == unpaid
    # A legacy number without a bound chip is still unpaid new inventory.
    db.physical_cards.update_one(
        {"_id": row["_id"]},
        {"$set": {"document": "CTAS 000002", "details.document": "CTAS 000002"}},
    )
    number_only = db.physical_cards.find_one({"_id": row["_id"]})
    assert act("produce") == 409
    assert act("produce", uid="0412345678ABCD") == 409
    assert db.physical_cards.find_one({"_id": row["_id"]}) == number_only
    db.physical_cards.update_one(
        {"_id": row["_id"]}, {"$set": {"uid": "0412345678ABCD"}}
    )
    assert act("produce", uid="05" + "0" * 12) == 422  # wrong prefix
    assert act("produce", uid="0412345678ABCE") == 409  # bound UID is immutable
    assert act("produce", uid="0412345678ABCD") == 200
