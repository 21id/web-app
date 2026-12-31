from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import mongomock
import pytest
from bson import ObjectId
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from web21 import developers
from web21.apps import approve, grants
from web21.cards import configure, indexes, issue
from web21.keys import derive
from web21.main import app
from web21.photos import clean_photo

from .test_login import TOKEN, signed


@pytest.fixture
def catalog(monkeypatch):
    """The permission catalog normally served by auth-api."""
    rows = {
        key: {"id": key, "locked": key in ("openid", "profile")}
        for key in (
            "openid",
            "profile",
            "email",
            "directory:read",
            "contacts:read",
            "card:read",
            "messages:send",
            "apps:manage",
        )
    }
    monkeypatch.setattr(developers, "catalog", lambda state, lang="en": rows)


@pytest.fixture
def client():
    db = app.state.db = mongomock.MongoClient(tz_aware=True).test
    indexes(db)
    app.state.settings = SimpleNamespace(
        mini_key=derive(TOKEN.encode())[0].hex(),
        widget_key=derive(TOKEN.encode())[1].hex(),
        bot_username="example",
        face_enabled=False,
    )
    app.state.hydra = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[])),
        base_url="https://hydra",
    )
    db.user.insert_one(
        {
            "_id": ObjectId(),
            "is_verified": True,
            "nickname": "student",
            "telegram_id": 123,
            "campus": {"short_name": "TAS"},
            "wave_name": "Alpha",
        }
    )
    return TestClient(app, base_url="https://test", headers={"X-21ID": "1"})


def test_session(client):
    db = app.state.db
    assert client.get("/api/me").status_code == 401
    data = signed(True)
    assert client.post("/api/login", json=data).status_code == 200
    assert client.post("/api/login", json=data).status_code == 401
    fields = {
        "name": "Alex",
        "surname": "Test",
        "phone_number": "+998123456789",
        "isic": "123",
    }
    assert client.patch("/api/me", json=fields).is_success
    me = client.get("/api/me").json()
    assert me["name"] == "Alex" and "name" not in db.user.find_one()
    assert client.get("/api/p/" + me["id"]).status_code == 404
    configure(db, "TAS", "TSH", "Alpha", 2)
    card = issue(db, db.user.find_one(), None)
    assert card == issue(db, db.user.find_one(), None)
    assert card["student_id"] == "01 002 001" and card["document"] == "DTSH 000001"
    assert len(card["spic"]) == 5
    assert client.get("/api/p/" + me["id"]).status_code == 404
    db.user.update_one({}, {"$set": {"telegram_id": 456}})
    assert client.get("/api/me").status_code == 401


def test_language_shared_with_bot(client):
    db = app.state.db
    client.post("/api/login", json=signed(True))
    # Not chosen: the portal follows the browser, and nothing is stored for the guess.
    assert client.get("/api/me").json()["language"] is None
    assert "language" not in db.user.find_one()
    assert client.patch("/api/me/language", json={"language": "uz"}).is_success
    assert db.user.find_one()["language"] == "uz"
    assert client.get("/api/me").json()["language"] == "uz"
    assert "language" not in (db.web_profiles.find_one() or {})
    for bad in ({"language": "de"}, {"language": "ru", "x": 1}, {}):
        assert client.patch("/api/me/language", json=bad).status_code == 422
    db.user.update_one({}, {"$set": {"language": "ru"}})
    assert client.get("/api/me").json()["language"] == "ru"
    client.cookies.clear()
    assert client.patch("/api/me/language", json={"language": "en"}).status_code == 401
    assert db.user.find_one()["language"] == "ru"


def test_devices(client):
    client.post("/api/login", json=signed(True))
    db = app.state.db
    first = client.get("/api/me").json()
    second = ObjectId()
    db.user.insert_one(
        {
            "_id": second,
            "is_verified": True,
            "nickname": "other",
            "telegram_id": 222,
            "campus": {"short_name": "TAS"},
        }
    )
    assert client.post(f"/api/accounts/{second}/main").status_code == 404
    db.web_devices.update_one({}, {"$set": {"members." + str(second): 222}})
    assert client.post(f"/api/accounts/{second}/main").is_success
    assert client.get("/api/me").json()["nickname"] == "other"
    client.delete("/api/accounts/" + str(second))
    assert client.get("/api/me").json()["nickname"] == "student"
    client.delete("/api/accounts/" + first["id"])
    assert client.get("/api/me").status_code == 401


def test_requests(client, catalog):
    data = {
        "name": "Example",
        "url": "https://example.org",
        "domain": "example.org",
        "redirect_uri": "https://example.org/callback",
        "scopes": ["openid", "profile"],
        "description": "Login",
        "privacy_url": "https://example.org/privacy",
        "tos_url": "https://example.org/terms",
    }
    assert client.post("/api/apps", json=data).status_code == 401
    client.post("/api/login", json=signed(True))
    for bad in (
        "http://example.org/cb",
        "https://example.org.evil/cb",
        "https://example.org/@x#bad",
    ):
        assert (
            client.post("/api/apps", json={**data, "redirect_uri": bad}).status_code
            == 422
        )
    # A locked permission cannot be left out of a registration.
    without = {**data, "scopes": ["openid"]}
    assert client.post("/api/apps", json=without).status_code == 422
    assert client.post("/api/apps", json=data).is_success
    key = client.get("/api/me").json()["apps"][0]["id"]
    hydra = Mock()
    approve(app.state.db, hydra, key)
    assert hydra.post.call_args.kwargs["json"]["allowed_cors_origins"] == [
        "https://example.org"
    ]
    assert client.put("/api/apps/" + key, json=data).status_code == 409


def test_grants():
    def respond(request):
        assert request.url.host == "hydra"
        if "page_token" not in request.url.params:
            return httpx.Response(
                200,
                json=[{"grant_scope": ["openid"]}],
                headers={"Link": '<https://other/?page_token=2>; rel="next"'},
            )
        return httpx.Response(
            200,
            json=[
                {
                    "consent_request": {"client": {"client_id": "a"}},
                    "grant_scope": ["offline_access"],
                }
            ],
        )

    assert grants(
        httpx.Client(transport=httpx.MockTransport(respond), base_url="https://hydra"),
        "123",
    ) == [{"name": "a", "client_id": "a", "scopes": ["offline_access"]}]


def test_photos():
    image = BytesIO()
    Image.new("RGB", (2000, 100)).save(image, "PNG")
    assert Image.open(BytesIO(clean_photo(image.getvalue()))).size == (1600, 80)
    with pytest.raises(HTTPException):
        clean_photo(b"not a photo")


def test_mini_app_launch(client):
    from urllib.parse import parse_qs

    data = signed(True)
    assert client.post("/api/login", json=data).is_success
    proof = parse_qs(data["init_data"])["hash"][0]
    assert client.get("/api/me", headers={"X-21ID-Launch": proof}).is_success
    assert (
        client.get("/api/me", headers={"X-21ID-Launch": "different"}).status_code == 401
    )


def test_stale_account_and_cross_origin_write(client):
    client.post("/api/login", json=signed(True))
    data = {"name": "Unintended", "surname": "", "phone_number": "", "isic": ""}
    assert (
        client.patch(
            "/api/me", json=data, headers={"X-21ID-Account": str(ObjectId())}
        ).status_code
        == 409
    )
    client.headers.pop("X-21ID")
    assert client.patch("/api/me", json=data).status_code == 403
    assert not app.state.db.web_profiles.find_one()


def test_approval_devices_are_scoped_to_student(client):
    client.post("/api/login", json=signed(True))
    db = app.state.db
    key = str(db.user.find_one()["_id"])
    for owner, hint in [(key, "Firefox on macOS"), ("other", "Safari on iOS")]:
        db.audit.insert_one(
            {
                "event": "consent.granted",
                "user_id": owner,
                "client_id": "abc",
                "scopes": ["offline_access"],
                "device_hint": hint,
            }
        )

    def respond(request):
        assert request.url.params["subject"] == key
        if request.method == "DELETE":
            assert request.url.params["client"] == "abc"
            return httpx.Response(204)
        return httpx.Response(
            200,
            json=[
                {
                    "consent_request": {"client": {"client_id": "abc"}},
                    "grant_scope": ["offline_access"],
                }
            ],
        )

    app.state.hydra = httpx.Client(
        transport=httpx.MockTransport(respond), base_url="https://hydra"
    )
    assert client.get("/api/me").json()["grants"][0]["devices"] == ["Firefox on macOS"]
    assert client.get("/api/me").json()["signed_in"][0]["client_id"] == "abc"
    assert client.delete("/api/grants/abc").is_success
    assert client.get("/api/me").json()["signed_in"] == []


def test_private_photo_replacement(client):
    client.post("/api/login", json=signed(True))
    state = app.state
    state.settings.s3_bucket = "private"
    state.s3 = Mock()
    state.s3.generate_presigned_url.return_value = "https://photos.example/temporary"
    image = BytesIO()
    Image.new("RGB", (50, 50)).save(image, "PNG")
    for _ in range(2):
        assert client.post(
            "/api/photo", files={"file": ("photo.png", image.getvalue(), "image/png")}
        ).is_success
    first, second = [call.kwargs for call in state.s3.put_object.call_args_list]
    assert first["Key"] != second["Key"]
    assert first["Bucket"] == "private" and "ACL" not in first
    assert Image.open(BytesIO(first["Body"])).format == "JPEG"
    state.s3.delete_object.assert_called_once_with(Bucket="private", Key=first["Key"])
    assert (
        client.get("/api/me").json()["photo_url"] == "https://photos.example/temporary"
    )
    state.s3.generate_presigned_url.assert_called_once_with(
        "get_object", Params={"Bucket": "private", "Key": second["Key"]}, ExpiresIn=600
    )
    assert "photo" not in state.db.user.find_one()


def test_wave_limits_and_adm(client):
    db = app.state.db
    user = db.user.find_one()
    configure(db, "TAS", "TAS", "Alpha", 12)
    db.web_adm.insert_one({"_id": user["_id"]})
    assert issue(db, user, None)["document"] == "DTAS 000001"
    wave = db.web_waves.find_one()
    db.web_counters.update_one({"_id": f"wave:{wave['_id']}"}, {"$set": {"value": 999}})
    with pytest.raises(HTTPException) as exc:
        issue(db, {**user, "_id": ObjectId()}, None)
    assert exc.value.status_code == 409
    assert db.web_cards.count_documents({}) == 1


def test_scanner_requires_session_and_rejects_replay(client):
    from datetime import timedelta
    from hashlib import sha256

    from web21.sessions import now

    token = "a" * 43
    db = app.state.db
    entry = {
        "scan": sha256(token.encode()).hexdigest(),
        "state": "pending",
        "challenge": "confidential",
        "browser": "not-shared",
        "expires_at": now() + timedelta(minutes=1),
        "name": "Atlas",
        "domain": "example.org",
        "scopes": ["openid"],
        "secure": False,
    }
    db.auth_qr.insert_one(entry)
    assert client.post("/api/qr/preview", json={"token": token}).status_code == 401
    client.post("/api/login", json=signed(True))
    info = client.post("/api/qr/preview", json={"token": token}).json()
    assert set(info) == {"name", "domain", "scopes", "secure", "expires_at"}
    assert (
        client.post(
            "/api/qr/decision", json={"token": token, "approve": "true"}
        ).status_code
        == 422
    )
    data = {"token": token, "approve": True, "subject": "forged"}
    assert client.post("/api/qr/decision", json=data).is_success
    assert db.auth_qr.find_one()["subject"] == str(db.user.find_one()["_id"])
    assert client.post("/api/qr/decision", json=data).status_code == 409
    db.auth_qr.update_one(
        {}, {"$set": {"state": "pending", "expires_at": now() - timedelta(seconds=1)}}
    )
    assert client.post("/api/qr/decision", json=data).status_code == 410


def test_review_flag_preserves_existing_metadata():
    from web21.apps import set_security_review

    hydra = Mock()
    hydra.get.return_value.raise_for_status.return_value.json.return_value = {
        "metadata": {"room": "Lab"}
    }
    for state in (True, False):
        set_security_review(hydra, "client", state)
        change = hydra.patch.call_args.kwargs["json"][0]
        assert change["path"] == "/metadata"
        assert change["value"] == {"room": "Lab", "security_reviewed": state}


@pytest.fixture
def demo(client, monkeypatch):
    monkeypatch.setattr(app.state, "synthetic_demo", True, raising=False)
    monkeypatch.setattr(app.state, "otp_secret", b"x" * 32, raising=False)
    return client


def test_email_identity_and_link(demo):
    from web21.onboarding import digest

    start = demo.post("/api/email/start", json={"nickname": "Fresh"}).json()
    body = {"id": start["id"], "code": start["demo_code"]}
    other = TestClient(app, base_url="https://test", headers={"X-21ID": "1"})
    assert other.post("/api/email/verify", json=body).status_code == 400
    assert demo.post("/api/email/verify", json=body).json() == {"status": "ready"}
    assert demo.post("/api/email/verify", json=body).status_code == 400
    me = demo.get("/api/me").json()
    assert me["nickname"] == "fresh" and not me["telegram_linked"]
    link = demo.post("/api/telegram-link").json()
    assert link["url"].startswith("https://t.me/example?start=link_")
    secret = link["url"].split("link_")[1]
    assert app.state.db.web_links.find_one({"_id": digest(secret)})[
        "subject"
    ] == ObjectId(me["id"])


def test_email_limit(demo):
    start = demo.post("/api/email/start", json={"nickname": "student"}).json()
    body = {
        "id": start["id"],
        "code": str((int(start["demo_code"]) + 1) % 1000000).zfill(6),
    }
    for _ in range(5):
        assert demo.post("/api/email/verify", json=body).status_code == 400
    body["code"] = start["demo_code"]
    assert demo.post("/api/email/verify", json=body).status_code == 410


def test_face_requires_local_verifier_and_fresh_proof(demo, monkeypatch):
    from web21 import face_engine

    demo.post("/api/login", json=signed(True))
    body = {"nickname": "student", "consent": True, "enroll": True}
    assert demo.post("/api/face/start", json=body).status_code == 503
    monkeypatch.setattr(face_engine, "available", lambda cfg: True)
    monkeypatch.setattr(face_engine, "inspect", lambda *args: [1.0, 0.0])
    monkeypatch.setattr(face_engine, "encrypt", lambda cfg, value: "encrypted")
    monkeypatch.setattr(face_engine, "decrypt", lambda cfg, value: [1.0, 0.0])
    app.state.settings.face_enabled = True
    app.state.settings.face_threshold = 0.9
    app.state.settings.face_encryption_key = "test-key"
    start = demo.post("/api/face/start", json=body)
    assert start.status_code == 200
    capture = {
        "data": {"id": start.json()["id"]},
        "files": {"frames": ("a.jpg", b"capture", "image/jpeg")},
    }
    assert demo.post("/api/face/finish", **capture).status_code == 200
    assert demo.post("/api/face/finish", **capture).status_code == 410
    assert demo.get("/api/me").json()["face_enrolled"]
    assert demo.post("/api/face/start", json=body).status_code == 428
    body["enroll"] = False
    login = demo.post("/api/face/start", json=body)
    assert login.status_code == 200
    capture["data"] = {"id": login.json()["id"]}
    assert demo.post("/api/face/finish", **capture).status_code == 403
    login = demo.post("/api/face/start", json=body)
    capture["data"] = {"id": login.json()["id"]}
    capture["files"] = {"frames": ("a.jpg", b"new capture", "image/jpeg")}
    assert demo.post("/api/face/finish", **capture).status_code == 200
    assert demo.delete("/api/face").is_success


def test_face_rate_limit_preserves_enrollment_proof(demo, monkeypatch):
    from web21 import face, face_engine

    demo.post("/api/login", json=signed(True))
    monkeypatch.setattr(face_engine, "available", lambda cfg: True)
    body = {"nickname": "student", "consent": True, "enroll": True}

    def blocked(*args):
        raise HTTPException(429, "Please wait")

    with monkeypatch.context() as patch:
        patch.setattr(face, "limited", blocked)
        assert demo.post("/api/face/start", json=body).status_code == 429
    assert demo.post("/api/face/start", json=body).status_code == 200


def test_face_revocation_invalidates_inflight_enrollment(demo, monkeypatch):
    from web21 import face_engine

    demo.post("/api/login", json=signed(True))
    monkeypatch.setattr(face_engine, "available", lambda cfg: True)
    monkeypatch.setattr(face_engine, "encrypt", lambda cfg, value: "encrypted")
    app.state.settings.face_encryption_key = "test-key"
    start = demo.post(
        "/api/face/start", json={"nickname": "student", "enroll": True, "consent": True}
    ).json()

    def inspect(*args):
        app.state.db.web_profiles.update_one({}, {"$inc": {"face_generation": 1}})
        return [1.0, 0.0]

    monkeypatch.setattr(face_engine, "inspect", inspect)
    response = demo.post(
        "/api/face/finish",
        data={"id": start["id"]},
        files={"frames": ("a.jpg", b"video", "image/jpeg")},
    )
    assert response.status_code == 410
    assert not app.state.db.web_profiles.find_one().get("face_reference")


def test_single_use_verification(client):
    client.post("/api/login", json=signed(True))
    db = app.state.db
    assert client.post("/api/verification").status_code == 409
    configure(db, "TAS", "TSH", "Alpha", 2)
    issue(db, db.user.find_one(), None)

    def create():
        return {"token": client.post("/api/verification").json()["url"].split("#")[1]}

    first, second = create(), create()
    assert client.post("/api/verify", json=first).status_code == 410
    assert client.post("/api/verify", json=second).json()["nickname"] == "student"
    assert client.post("/api/verify", json=second).status_code == 410


def test_sandbox(demo, catalog):
    demo.post("/api/login", json=signed(True))
    data = dict(
        name="Atlas",
        url="https://example.org",
        domain="example.org",
        redirect_uri="https://example.org/callback",
        scopes=["openid", "profile"],
        description="Login",
        privacy_url="https://example.org/privacy",
        tos_url="https://example.org/terms",
    )
    app_data = demo.post("/api/apps", json=data).json()
    path = "/api/apps/" + app_data["id"]
    assert app_data["test_client_id"] and app_data["status"] == "pending"

    def issue_token():
        return {
            "Authorization": "Bearer " + demo.post(path + "/test-token").json()["token"]
        }

    old, new = issue_token(), issue_token()
    assert demo.post("/api/test/userinfo", headers=old).status_code == 401
    info = demo.post("/api/test/userinfo", headers=new).json()
    assert (
        info["sandbox"] and info["login"] == "testuser" and "personal_email" not in info
    )
    app.state.db.user.insert_one(
        dict(nickname="peer", telegram_id=999, is_verified=True)
    )
    assert demo.post(path + "/testers", json={"nickname": "peer"}).is_success
    assert demo.post(path + "/testers", json={"nickname": "peer"}).status_code == 409
    assert app.state.db.web_test_invites.find_one()["status"] == "pending"


def test_new_email_waits_for_school(client, monkeypatch):
    from web21 import onboarding

    cfg = app.state.settings
    cfg.smtp_host = cfg.smtp_sender = cfg.smtp_login = cfg.smtp_password = "test"
    cfg.otp_key = "a" * 32
    monkeypatch.setattr(app.state, "otp_secret", cfg.otp_key.encode(), raising=False)
    redis = Mock()
    redis.get.return_value = None
    monkeypatch.setattr(app.state, "redis", redis, raising=False)
    send = Mock()
    monkeypatch.setattr(onboarding, "send_email", send)
    start = client.post("/api/email/start", json={"nickname": "newbie"}).json()
    assert list(start) == ["id"]
    assert send.call_args.args[1] == "newbie"
    assert send.call_args.args[3] is None
    body = {**start, "code": send.call_args.args[2]}
    assert client.post("/api/email/verify", json=body).json() == {"status": "pending"}
    assert client.get("/api/me").status_code == 401
    db = app.state.db
    subject = db.user.insert_one(
        dict(nickname="newbie", is_verified=True, campus={"short_name": "TAS"})
    ).inserted_id
    db.web_onboarding.update_one(
        {"_id": start["id"]}, {"$set": {"subject": subject, "status": "ready"}}
    )
    assert client.post("/api/email/status", json=start).json() == {"status": "ready"}
    assert client.post("/api/email/status", json=start).status_code == 410
    assert client.get("/api/me").json()["id"] == str(subject)
    redis.set.return_value = False
    assert (
        client.post("/api/email/start", json={"nickname": "newbie"}).status_code == 429
    )
    send.assert_called_once()


def test_legacy_card_display_keeps_stored_serial(client):
    client.post("/api/login", json=signed(True))
    db = app.state.db
    user = db.user.find_one()
    db.web_cards.insert_one(
        dict(_id=user["_id"], student_id="01 001 001", document="ATAS000123")
    )
    assert client.get("/api/me").json()["card"]["document"] == "DTAS 000123"
    assert issue(db, user, None)["document"] == "DTAS 000123"
    assert db.web_cards.find_one()["document"] == "ATAS000123"


def test_verified_student_issues_card_from_api(client, monkeypatch):
    client.post("/api/login", json=signed(True))
    db = app.state.db
    configure(db, "TAS", "TAS", "Alpha", 2)

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def with_transaction(self, callback):
            return callback(None)

    monkeypatch.setattr(db.client, "start_session", Session)
    assert client.post("/api/card").is_success
    assert client.post("/api/card").is_success
    assert client.get("/api/me").json()["card"]["document"] == "DTAS 000001"
    assert db.web_cards.count_documents({}) == 1


def test_email_only_student_issues_card(demo, monkeypatch):
    start = demo.post("/api/email/start", json={"nickname": "Fresh"}).json()
    assert demo.post(
        "/api/email/verify", json={"id": start["id"], "code": start["demo_code"]}
    ).json() == {"status": "ready"}
    db = app.state.db
    configure(db, "Tashkent", "TAS", "24_03_TAS", 3)

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def with_transaction(self, callback):
            return callback(None)

    monkeypatch.setattr(db.client, "start_session", Session)
    assert demo.get("/api/me").json()["card"] is None
    assert demo.post("/api/card").is_success
    me = demo.get("/api/me").json()
    assert not me["telegram_linked"]
    assert me["card"]["document"] == "DTAS 000001"


def test_face_oauth_handoff_pins_enrollment_generation(client, monkeypatch):
    db = app.state.db
    subject = db.user.find_one()["_id"]
    assert client.post("/api/login", json=signed(True)).is_success
    db.web_profiles.insert_one(
        {"_id": subject, "face_reference": "encrypted", "face_generation": 2}
    )
    db.web_devices.update_one({}, {"$set": {f"members.{subject}": "face:2"}})
    app.state.settings.face_enabled = True
    monkeypatch.setattr("web21.face_engine.available", lambda cfg: True)
    monkeypatch.setattr("web21.onboarding.login_info", lambda *args: None)
    response = client.post("/api/handoff", json={"challenge": "login-challenge"})
    assert response.is_success
    handoff = db.web_handoffs.find_one()
    assert handoff["method"] == "face"
    assert handoff["credential_id"] == "2"


def _enrolled_face(demo, monkeypatch):
    from web21 import face_engine

    demo.post("/api/login", json=signed(True))
    monkeypatch.setattr(face_engine, "available", lambda cfg: True)
    monkeypatch.setattr(face_engine, "inspect", lambda *args: [1.0, 0.0])
    monkeypatch.setattr(face_engine, "encrypt", lambda cfg, value: "encrypted")
    monkeypatch.setattr(face_engine, "decrypt", lambda cfg, value: [1.0, 0.0])
    app.state.settings.face_enabled = True
    app.state.settings.face_threshold = 0.9
    app.state.settings.face_encryption_key = "test-key"
    start = demo.post(
        "/api/face/start", json={"nickname": "student", "consent": True, "enroll": True}
    )
    files = {"frames": ("a.jpg", b"enroll", "image/jpeg")}
    assert (
        demo.post(
            "/api/face/finish", data={"id": start.json()["id"]}, files=files
        ).status_code
        == 200
    )


def _face_login(browser, payload=b"login"):
    start = browser.post(
        "/api/face/start",
        json={"nickname": "student", "consent": True, "enroll": False},
    )
    assert start.status_code == 200
    return browser.post(
        "/api/face/finish",
        data={"id": start.json()["id"]},
        files={"frames": ("a.jpg", payload, "image/jpeg")},
    )


def test_face_match_alone_never_signs_in(demo, monkeypatch):
    _enrolled_face(demo, monkeypatch)
    app.state.settings.face_email_code = True
    browser = TestClient(app, base_url="https://test", headers={"X-21ID": "1"})
    result = _face_login(browser).json()
    assert result["status"] == "second_factor" and result["demo_code"]
    assert browser.get("/api/me").status_code == 401
    assert (
        browser.post("/api/email/status", json={"id": result["id"]}).status_code == 410
    )
    # a face row cannot be finished through the plain email endpoint
    assert (
        browser.post(
            "/api/email/verify", json={"id": result["id"], "code": result["demo_code"]}
        ).status_code
        == 400
    )
    assert browser.get("/api/me").status_code == 401
    wrong = "000000" if result["demo_code"] != "000000" else "111111"
    assert (
        browser.post(
            "/api/face/verify", json={"id": result["id"], "code": wrong}
        ).status_code
        == 400
    )
    # the code is bound to the browser that did the face match
    other = TestClient(app, base_url="https://test", headers={"X-21ID": "1"})
    assert (
        other.post(
            "/api/face/verify", json={"id": result["id"], "code": result["demo_code"]}
        ).status_code
        == 400
    )
    ok = browser.post(
        "/api/face/verify", json={"id": result["id"], "code": result["demo_code"]}
    )
    assert ok.json() == {"status": "ready"}
    assert browser.get("/api/me").status_code == 200
    assert (
        browser.post(
            "/api/face/verify", json={"id": result["id"], "code": result["demo_code"]}
        ).status_code
        == 400
    )


def test_face_second_factor_attempts_are_limited(demo, monkeypatch):
    _enrolled_face(demo, monkeypatch)
    app.state.settings.face_email_code = True
    browser = TestClient(app, base_url="https://test", headers={"X-21ID": "1"})
    result = _face_login(browser, b"limits").json()
    wrong = "000000" if result["demo_code"] != "000000" else "111111"
    for _ in range(5):
        assert (
            browser.post(
                "/api/face/verify", json={"id": result["id"], "code": wrong}
            ).status_code
            == 400
        )
    assert (
        browser.post(
            "/api/face/verify", json={"id": result["id"], "code": result["demo_code"]}
        ).status_code
        == 400
    )
    assert browser.get("/api/me").status_code == 401


def test_face_sign_in_fails_closed_without_school_email(demo, monkeypatch):
    _enrolled_face(demo, monkeypatch)
    app.state.settings.face_email_code = True
    app.state.synthetic_demo = False
    browser = TestClient(app, base_url="https://test", headers={"X-21ID": "1"})
    start = browser.post(
        "/api/face/start",
        json={"nickname": "student", "consent": True, "enroll": False},
    )
    assert start.status_code == 503
    assert browser.get("/api/me").status_code == 401


def test_an_intensive_student_card_carries_no_wave_number():
    db = mongomock.MongoClient().db
    configure(db, "TAS", "TAS", "Alpha", 2)
    campus = {"short_name": "TAS"}
    cards = {}
    for uid, parallel in ((1, "I_TAS_1"), (2, "Core program")):
        user = {"_id": uid, "campus": campus, "wave_name": "Alpha"}
        cards[uid] = issue(db, {**user, "parallel": parallel}, None)["student_id"]
    assert cards == {1: "01 000 001", 2: "01 002 001"}


def test_sign_in_email_uses_the_account_language(client, monkeypatch):
    from web21 import onboarding

    sent = []
    monkeypatch.setattr(onboarding, "deliver", lambda *a: sent.append(a[1:]))
    db = app.state.db
    db.user.insert_one({"nickname": "ruslan", "language": "ru"})
    for nickname in ("ruslan", "stranger"):
        language = onboarding.language_of(db, nickname)
        onboarding.send_email(app.state.settings, nickname, "123456", language)
    assert [subject for _, subject, _ in sent] == [
        "Код входа 21ID",
        "21ID sign-in code",
    ]
    assert all("123456" in body for _, _, body in sent)
    assert set(onboarding.CODE_EMAIL) == {"en", "ru", "uz", "uz_new", "tg"}


def test_app_name_cannot_imitate_other_text():
    from pydantic import ValidationError

    from web21.apps import Application

    data = {
        "name": "CoinPay",
        "description": "Demo",
        "url": "https://example.org",
        "domain": "example.org",
        "redirect_uri": "https://example.org/callback",
        "privacy_url": "https://example.org/privacy",
        "tos_url": "https://example.org/terms",
        "scopes": ["openid"],
    }
    assert Application(**{**data, "name": "Кампус · Atlas 🎓"}).name
    for name in ("CoinPay\nDevice: iPhone", "Coin\u202ePay"):
        with pytest.raises(ValidationError):
            Application(**{**data, "name": name})
