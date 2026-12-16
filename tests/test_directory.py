"""Synthetic directory privacy and owned provider-refresh checks."""

from unittest.mock import Mock

import pytest

from web21 import directory
from web21.main import app

from .test_api import client as client
from .test_login import signed


class MemoryRedis:
    def __init__(self):
        self.clock = 0
        self.values = {}

    def set(self, key, value, *, nx=False, ex):
        if nx and key in self.values and self.values[key][1] > self.clock:
            return False
        self.values[key] = (value, self.clock + ex)
        return True


@pytest.fixture(autouse=True)
def directory_redis(client, monkeypatch):
    redis = MemoryRedis()
    monkeypatch.setattr(app.state, "synthetic_demo", False, raising=False)
    monkeypatch.setattr(app.state, "redis", redis, raising=False)

    def advance_clock(request):
        # Independent requests in these privacy tests occur after limiter expiry.
        redis.clock += 10

    client.event_hooks["request"].append(advance_clock)
    return redis


@pytest.fixture
def directory_client(client, directory_redis):
    assert client.post("/api/login", json=signed()).is_success
    db = app.state.db
    uid = db.user.find_one()["_id"]
    return client, db, uid


def test_public_directory_defaults_to_empty_without_creating_visibility(client):
    assert client.get("/api/directory").json() == {
        "items": [],
        "limit": 20,
        "offset": 0,
        "has_more": False,
    }
    assert app.state.db.web_directory.count_documents({}) == 0
    assert client.get("/api/directory/visibility").status_code == 401
    assert (
        client.patch("/api/directory/visibility", json={"visible": True}).status_code
        == 401
    )
    assert client.post("/api/directory/refresh").status_code == 401


def test_owned_refresh_allowlists_provider_data_and_requires_field_opt_in(
    directory_client, monkeypatch
):
    c, db, uid = directory_client
    login = db.user.find_one({"_id": uid})["nickname"]
    provider = Mock(
        return_value={
            "level": 4,
            "expValue": 1234,
            "campus": {"shortName": "KZN"},
            "email": "private@example.invalid",
            "phone": "secret",
        }
    )
    monkeypatch.setattr(directory.school, "call", provider)
    assert c.post("/api/directory/refresh").json()["xp"] == 1234
    provider.assert_called_once_with(
        provider.call_args.args[0], f"/v1/participants/{login}", None
    )
    assert c.get("/api/directory").json()["items"] == []
    assert c.patch(
        "/api/directory/visibility", json={"visible": True, "fields": ["level"]}
    ).is_success
    row = c.get("/api/directory").json()["items"][0]
    assert row == {
        "nickname": login,
        "tribe": None,
        "campus": None,
        "wave": None,
        "intensive": None,
        "level": 4,
        "xp": None,
        "projects": None,
    }
    assert "email" not in str(db.web_directory.find_one({"_id": uid}))
    assert c.get("/api/directory?campus=KZN").json()["items"] == []
    assert c.patch("/api/directory/visibility", json={"visible": False}).is_success
    assert c.get("/api/directory").json()["items"] == []


def test_directory_current_verified_owner_and_bounded_queries(directory_client):
    c, db, uid = directory_client
    nickname = db.user.find_one({"_id": uid})["nickname"]
    assert c.patch("/api/directory/visibility", json={"visible": True}).is_success
    db.user.insert_one(
        {"_id": "directory-test-stale", "nickname": "changed", "is_verified": True}
    )
    db.web_directory.insert_one(
        {
            "_id": "directory-test-stale",
            "nickname": nickname,
            "nickname_key": "aaa",
            "visible": True,
            "fields": [],
        }
    )
    db.user.insert_one(
        {"_id": "directory-test-invalid", "nickname": "invalid9", "is_verified": True}
    )
    db.web_directory.insert_one(
        {
            "_id": "directory-test-invalid",
            "nickname": "invalid9",
            "nickname_key": "aab",
            "visible": True,
            "fields": [],
        }
    )
    page = c.get("/api/directory", params={"limit": 1}).json()
    assert page["items"][0]["nickname"] == nickname
    assert page["has_more"] is False
    assert (
        c.get("/api/directory", params={"q": nickname[:2].upper(), "limit": 1}).json()[
            "items"
        ][0]["nickname"]
        == nickname
    )
    for query in (
        {"q": ".*"},
        {"q": "@contact"},
        {"limit": 51},
        {"offset": 10001},
        {"sort": "email"},
    ):
        assert c.get("/api/directory", params=query).status_code == 422
    assert (
        c.patch(
            "/api/directory/visibility", json={"visible": True, "fields": ["email"]}
        ).status_code
        == 422
    )
    db.user.update_one({"_id": uid}, {"$set": {"nickname": "changed"}})
    assert c.get("/api/directory").json()["items"] == []
    db.user.update_one(
        {"_id": uid}, {"$set": {"nickname": nickname, "is_verified": False}}
    )
    assert c.get("/api/directory").json()["items"] == []


def test_projects_are_bounded_and_safely_projected(directory_client, monkeypatch):
    c, db, uid = directory_client
    monkeypatch.setattr(
        directory.school,
        "call",
        Mock(
            return_value={
                "projects": [
                    {
                        "id": 7,
                        "name": "Safe project",
                        "status": "ACCEPTED",
                        "finalPercentage": 100,
                        "participants": [{"email": "private@example.invalid"}],
                        "reviewer": "secret",
                    },
                ]
            }
        ),
    )
    result = c.post("/api/directory/refresh?resource=projects")
    assert result.is_success
    assert result.json()["projects"] == [
        {"id": 7, "name": "Safe project", "status": "ACCEPTED", "final_percentage": 100}
    ]
    c.patch("/api/directory/visibility", json={"visible": True, "fields": ["projects"]})
    assert (
        c.get("/api/directory").json()["items"][0]["projects"]
        == result.json()["projects"]
    )


@pytest.mark.parametrize("first_action", ["visibility", "refresh"])
def test_renamed_identity_discards_old_snapshot_and_requires_new_opt_in(
    directory_client, monkeypatch, first_action
):
    c, db, uid = directory_client
    monkeypatch.setattr(directory.school, "call", Mock(return_value={"level": 4}))
    assert c.post("/api/directory/refresh").is_success
    assert c.patch(
        "/api/directory/visibility", json={"visible": True, "fields": ["level"]}
    ).is_success
    db.user.update_one({"_id": uid}, {"$set": {"nickname": "renamed"}})
    if first_action == "visibility":
        response = c.patch(
            "/api/directory/visibility", json={"visible": True, "fields": ["level"]}
        )
        assert response.json() == {"visible": False, "fields": []}
        record = db.web_directory.find_one({"_id": uid})
        assert "stats" not in record and "refreshed_at" not in record
    else:
        assert c.post("/api/directory/refresh").is_success
        assert c.get("/api/directory/visibility").json() == {
            "visible": False,
            "fields": [],
        }
    assert c.get("/api/directory").json()["items"] == []
    monkeypatch.setattr(directory.school, "call", Mock(return_value={"level": 8}))
    assert c.post("/api/directory/refresh").is_success
    assert c.get("/api/directory").json()["items"] == []
    assert c.patch(
        "/api/directory/visibility", json={"visible": True, "fields": ["level"]}
    ).is_success
    assert c.get("/api/directory").json()["items"][0]["level"] == 8


def test_public_directory_rate_limit_fails_closed(directory_client, directory_redis):
    c, _, _ = directory_client
    directory_redis.set("rl:web:directory:testclient", "1", nx=True, ex=60)
    assert c.get("/api/directory").status_code == 429
    directory_redis.clock += 60
    assert c.get("/api/directory").is_success
