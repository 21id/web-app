from datetime import UTC, datetime
from unittest.mock import Mock

import pytest

from web21.main import app

from .test_api import client as client
from .test_login import signed


@pytest.fixture
def peers(client, monkeypatch):
    monkeypatch.setattr(app.state, "synthetic_demo", False, raising=False)
    monkeypatch.setattr(app.state, "redis", Mock(), raising=False)
    app.state.redis.set.return_value = True
    assert client.post("/api/login", json=signed()).is_success
    db = app.state.db
    uid = db.user.find_one()["_id"]
    other = db.user.insert_one(
        {
            "nickname": "another",
            "telegram_username": "Other_Student",
            "telegram_id": 987654,
            "is_verified": True,
            "name": "Private name",
            "phone_number": "private phone",
            "email": "private@example.invalid",
            "communities": ["secret"],
        }
    ).inserted_id
    return client, db, uid, other


def test_peers_require_verified_session(client):
    for path in ("", "/visibility", "/chats", "/useful"):
        assert (
            client.get("/api/peers" + path, params={"q": "student"}).status_code == 401
        )
    assert (
        client.patch("/api/peers/visibility", json={"visible": True}).status_code == 401
    )


def test_search_requires_opt_in_and_exact_case_insensitive_query(peers):
    c, db, uid, other = peers
    assert c.get("/api/peers/visibility").json() == {"visible": False}
    assert c.get("/api/peers", params={"q": "ANOTHER"}).json() == []
    # Public profile publication alone is not directory consent.
    db.web_public_profiles.insert_one({"_id": other, "enabled": True})
    assert c.get("/api/peers", params={"q": "@other_student"}).json() == []
    db.web_peer_visibility.insert_one({"_id": other, "visible": True})
    expected = [{"nickname": "another", "profile_url": "/@another"}]
    assert c.get("/api/peers", params={"q": "ANOTHER"}).json() == expected
    assert c.get("/api/peers", params={"q": "@OTHER_student"}).json() == expected
    assert c.get("/api/peers", params={"q": "anoth"}).json() == []
    assert c.get("/api/peers", params={"q": "@other"}).json() == []
    assert c.get("/api/peers", params={"q": "unknown"}).json() == []
    assert c.get("/api/peers", params={"q": ".*"}).status_code == 422
    db.web_public_profiles.update_one({"_id": other}, {"$set": {"enabled": False}})
    assert c.get("/api/peers", params={"q": "another"}).json() == [
        {"nickname": "another", "profile_url": None}
    ]
    db.user.update_one({"_id": other}, {"$set": {"is_verified": False}})
    assert c.get("/api/peers", params={"q": "another"}).json() == []
    assert not db.web_peer_visibility.find_one({"_id": uid})


def test_visibility_only_changes_current_account_and_persists(peers):
    c, db, uid, other = peers
    path = "/api/peers/visibility"
    assert c.patch(path, json={"visible": True}).json() == {"visible": True}
    assert c.get(path).json() == {"visible": True}
    assert db.web_peer_visibility.find_one({"_id": uid})["visible"] is True
    assert not db.web_peer_visibility.find_one({"_id": other})
    assert (
        c.patch(
            path, json={"visible": False}, headers={"X-21ID-Account": str(other)}
        ).status_code
        == 409
    )
    assert c.patch(path, json={"visible": "true"}).status_code == 422
    assert (
        c.patch(path, json={"visible": True, "user_id": str(other)}).status_code == 422
    )
    assert c.patch(path, json={"visible": False}).is_success
    assert c.get(path).json() == {"visible": False}


def test_lookup_rate_limit_is_account_scoped(peers):
    c, db, uid, other = peers
    app.state.redis.set.return_value = False
    assert c.get("/api/peers", params={"q": "another"}).status_code == 429
    app.state.redis.set.assert_called_with(
        "rl:web:peer-search:" + str(uid), "1", nx=True, ex=2
    )


def test_chat_memberships_and_listings_do_not_leak_private_groups(peers):
    c, db, uid, other = peers
    joined = datetime.fromtimestamp(1_700_000_000, tz=UTC)
    db.chat.insert_many(
        [
            {"community_id": "own", "title": "Private group", "invite_link": "secret"},
            {"community_id": "left", "title": "Former group"},
            {"community_id": "other", "title": "Other account group"},
            {
                "community_id": "listed",
                "title": "Useful",
                "listed": True,
                "category": "Campus",
                "invite_link": "secret",
                "owner_id": other,
            },
            {"community_id": "uncategorized", "title": "Hidden", "listed": True},
            {
                "community_id": "unlisted",
                "title": "Hidden",
                "listed": False,
                "category": "Campus",
            },
        ]
    )
    db.community_membership.insert_many(
        [
            {
                "community_id": "own",
                "user_id": uid,
                "is_current": True,
                "joined_at": joined,
            },
            {"community_id": "left", "user_id": uid, "is_current": False},
            {"community_id": "other", "user_id": other, "is_current": True},
            {"community_id": "gone", "user_id": uid, "is_current": True},
        ]
    )
    memberships = c.get("/api/peers/chats").json()
    assert memberships == [
        {
            "id": "own",
            "title": "Private group",
            "joined_at": joined.isoformat().replace("+00:00", "Z"),
        }
    ]
    assert c.get("/api/peers/useful").json() == [
        {"category": "Campus", "chats": [{"id": "listed", "title": "Useful"}]}
    ]
    db.chat.update_one({"community_id": "listed"}, {"$set": {"listed": False}})
    assert c.get("/api/peers/useful").json() == []


def test_useful_groups_publish_only_listed_public_permalinks(peers):
    c, db, uid, other = peers
    db.chat.insert_many(
        [
            {
                "community_id": "grouped",
                "title": "Grouped",
                "listed": True,
                "category": "Old",
                "public_url": "https://t.me/synthetic_public",
                "invite_link": "https://t.me/+secret",
            },
            {
                "community_id": "legacy",
                "title": "Legacy",
                "listed": True,
                "category": "Fallback",
                "invite_link": "https://t.me/legacy_invite",
            },
            {
                "community_id": "private",
                "title": "Private",
                "listed": False,
                "public_url": "https://t.me/private_group",
            },
        ]
    )
    db.web_community_groups.insert_many(
        [
            {
                "_id": "synthetic-a",
                "name": "Campus",
                "kind": "campus",
                "community_ids": ["grouped", "private", "missing"],
            },
            {
                "_id": "synthetic-b",
                "name": "Projects",
                "kind": "project",
                "community_ids": ["grouped"],
            },
            {
                "_id": "synthetic-c",
                "name": "Second campus",
                "kind": "campus",
                "community_ids": ["grouped", "private"],
            },
        ]
    )
    chat = {
        "id": "grouped",
        "title": "Grouped",
        "url": "https://t.me/synthetic_public",
        "campuses": ["Campus", "Second campus"],
    }
    assert c.get("/api/peers/useful").json() == [
        {"category": "Campus", "chats": [chat]},
        {"category": "Fallback", "chats": [{"id": "legacy", "title": "Legacy"}]},
        {"category": "Projects", "chats": [chat]},
        {"category": "Second campus", "chats": [chat]},
    ]
    for unsafe in (
        "https://t.me/+secret",
        "https://t.me/joinchat",
        "https://t.me/joinchat/secret",
        "https://t.me/public_name?start=secret",
        "https://t.me/public_name/1",
        "http://t.me/public_name",
    ):
        db.chat.update_one(
            {"community_id": "grouped"}, {"$set": {"public_url": unsafe}}
        )
        result = c.get("/api/peers/useful").json()
        assert result[0]["chats"] == [
            {
                "id": "grouped",
                "title": "Grouped",
                "campuses": ["Campus", "Second campus"],
            }
        ]
        assert "private" not in str(result)
