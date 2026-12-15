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

from web21.apps import approve, grants
from web21.cards import configure, indexes, issue
from web21.keys import derive
from web21.main import app
from web21.photos import clean_photo

from .test_login import TOKEN, signed


@pytest.fixture
def client():
    db = app.state.db = mongomock.MongoClient(tz_aware=True).test
    indexes(db)
    app.state.settings = SimpleNamespace(
        mini_key=derive(TOKEN.encode())[0].hex(),
        widget_key=derive(TOKEN.encode())[1].hex(),
        bot_username="example",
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
    data = signed()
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
    assert card["student_id"] == "01 002 001" and card["document"] == "STSH000001"
    assert len(card["spic"]) == 5
    assert client.get("/api/p/" + me["id"]).json() == {
        "nickname": "student",
        "campus": "TAS",
    }
    db.user.update_one({}, {"$set": {"telegram_id": 456}})
    assert client.get("/api/me").status_code == 401


def test_devices(client):
    client.post("/api/login", json=signed())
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
    client.delete("/api/devices/" + first["devices"][0]["id"])
    assert client.get("/api/me").json()["nickname"] == "student"
    client.delete("/api/accounts/" + first["id"])
    assert client.get("/api/me").status_code == 401


def test_requests(client):
    data = {
        "name": "Example",
        "url": "https://example.org",
        "domain": "example.org",
        "redirect_uri": "https://example.org/callback",
        "scopes": ["openid"],
        "description": "Login",
    }
    assert client.post("/api/apps", json=data).status_code == 401
    client.post("/api/login", json=signed())
    for bad in (
        "http://example.org/cb",
        "https://example.org.evil/cb",
        "https://example.org/@x#bad",
    ):
        assert (
            client.post("/api/apps", json={**data, "redirect_uri": bad}).status_code
            == 422
        )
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
    client.post("/api/login", json=signed())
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
    client.post("/api/login", json=signed())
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
    assert client.delete("/api/grants/abc").is_success


def test_private_photo_replacement(client):
    client.post("/api/login", json=signed())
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
    assert issue(db, user, None)["document"] == "ATAS000001"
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
    client.post("/api/login", json=signed())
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
    assert client.post("/api/qr/decision", json=data).status_code == 410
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
