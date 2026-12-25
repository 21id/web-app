from datetime import UTC, datetime

import pytest

from web21.main import app

from .test_api import client as client
from .test_login import signed


@pytest.fixture
def peers(client):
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


def test_community_projections_require_verified_session(client):
    for path in ("/chats", "/useful"):
        assert client.get("/api/peers" + path).status_code == 401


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
    expected_other = {
        "category": "Other communities",
        "group_id": "other-communities",
        "kind": "other",
        "names": {
            "en": "Other communities",
            "ru": "Другие сообщества",
            "uz": "Boshqa hamjamiyatlar",
        },
        "chats": [
            {"id": "own", "title": "Private group"},
            {"id": "uncategorized", "title": "Hidden"},
        ],
    }
    result = c.get("/api/peers/useful").json()
    assert result == [
        {"category": "Campus", "chats": [{"id": "listed", "title": "Useful"}]},
        expected_other,
    ]
    # Former, non-member, explicitly unlisted and invite links stay suppressed.
    text = str(result)
    for hidden in ("left", "Former group", "Other account group", "unlisted", "secret"):
        assert hidden not in text
    db.chat.update_one({"community_id": "listed"}, {"$set": {"listed": False}})
    assert c.get("/api/peers/useful").json() == [expected_other]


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
        {
            "category": "Campus",
            "group_id": "synthetic-a",
            "kind": "campus",
            "chats": [chat],
        },
        {"category": "Fallback", "chats": [{"id": "legacy", "title": "Legacy"}]},
        {
            "category": "Projects",
            "group_id": "synthetic-b",
            "kind": "project",
            "chats": [chat],
        },
        {
            "category": "Second campus",
            "group_id": "synthetic-c",
            "kind": "campus",
            "chats": [chat],
        },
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


def test_useful_other_defaults_translations_and_duplicate_labels(peers):
    c, db, uid, other = peers
    db.chat.insert_many(
        [
            {"community_id": "u1", "title": "Unclassified", "listed": True},
            {"community_id": "u2", "title": "Empty", "listed": True, "category": " "},
            {
                "community_id": "d1",
                "title": "Default public",
                "public_url": "https://t.me/default_public",
            },
            {
                "community_id": "d2",
                "title": "Default private",
                "invite_link": "https://t.me/+secret",
            },
            {
                "community_id": "d3",
                "title": "Default legacy invite",
                "public_url": "https://t.me/+secret",
            },
            {
                "community_id": "x",
                "title": "Hidden",
                "listed": False,
                "public_url": "https://t.me/hidden_group",
            },
            {"community_id": "g1", "title": "G1", "listed": True},
            {"community_id": "g2", "title": "G2", "listed": True},
        ]
    )
    db.web_community_groups.insert_many(
        [
            {
                "_id": "a",
                "name": "Same",
                "kind": "project",
                "names": {"ru": "Одинаково", "uz": 5},
                "community_ids": ["g1", "x"],
            },
            {"_id": "b", "name": "Same", "kind": "tribe", "community_ids": ["g2"]},
        ]
    )
    result = c.get("/api/peers/useful").json()
    by_id = {r.get("group_id"): r for r in result}
    assert by_id["a"] == {
        "category": "Same",
        "group_id": "a",
        "kind": "project",
        "names": {"ru": "Одинаково"},
        "chats": [{"id": "g1", "title": "G1"}],
    }
    assert by_id["b"]["chats"] == [{"id": "g2", "title": "G2"}]
    other_group = by_id["other-communities"]
    assert other_group["category"] == "Other communities"
    assert other_group["names"]["ru"] and other_group["kind"] == "other"
    assert other_group["chats"] == [
        {"id": "u1", "title": "Unclassified"},
        {"id": "u2", "title": "Empty"},
        {
            "id": "d1",
            "title": "Default public",
            "url": "https://t.me/default_public",
        },
    ]
    assert "hidden" not in str(result).lower() and "secret" not in str(result)


def test_useful_unset_listed_visible_only_to_current_members(peers):
    c, db, uid, other = peers
    db.chat.insert_many(
        [
            {"community_id": "m", "title": "Mine", "public_url": None},
            {"community_id": "f", "title": "Former"},
            {"community_id": "n", "title": "Nonmember"},
            {"community_id": "e", "title": "Opted out", "listed": False},
        ]
    )
    db.community_membership.insert_many(
        [
            {"user_id": uid, "community_id": "m", "is_current": True},
            {"user_id": uid, "community_id": "f", "is_current": False},
            {"user_id": uid, "community_id": "e", "is_current": True},
            {"user_id": other, "community_id": "n", "is_current": True},
        ]
    )
    result = c.get("/api/peers/useful").json()
    assert [ch for g in result for ch in g["chats"]] == [{"id": "m", "title": "Mine"}]
