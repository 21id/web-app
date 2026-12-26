"""Signed-in directory, student profiles, contact sharing and blocks."""

from datetime import timedelta
from unittest.mock import Mock

import pytest
from bson import ObjectId

from web21.main import app
from web21.sessions import now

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

    def incr(self, key, by=1):
        value, expires = self.values.get(key, (0, float("inf")))
        value = (value if expires > self.clock else 0) + by
        self.values[key] = (value, expires)
        return value

    def decr(self, key):
        return self.incr(key, -1)

    def expire(self, key, seconds):
        self.values[key] = (self.values[key][0], self.clock + seconds)
        return True

    def pipeline(self):
        return Pipeline(self)


class Pipeline:
    def __init__(self, redis):
        self.redis, self.calls = redis, []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def incr(self, key):
        self.calls.append(lambda: self.redis.incr(key))
        return self

    def expire(self, key, seconds):
        self.calls.append(lambda: self.redis.expire(key, seconds))
        return self

    def execute(self):
        return [call() for call in self.calls]


@pytest.fixture
def redis(client, monkeypatch):
    redis = MemoryRedis()
    monkeypatch.setattr(app.state, "synthetic_demo", False, raising=False)
    monkeypatch.setattr(app.state, "redis", redis, raising=False)

    def advance_clock(request):
        # Each request in these tests happens after the previous limiter expired.
        redis.clock += 10

    client.event_hooks["request"].append(advance_clock)
    return redis


def student(db, nickname, *, searchable=True, **fields):
    uid = ObjectId()
    db.user.insert_one(
        {
            "_id": uid,
            "nickname": nickname,
            "is_verified": True,
            "telegram_id": int(str(uid)[-8:], 16),
            "telegram_username": nickname + "_tg",
            "campus": {"short_name": "TAS"},
            "wave_name": "Alpha",
            "parallel": "Core program",
            "search_enabled_at": now() + timedelta(days=-1 if searchable else 6),
            **fields,
        }
    )
    return uid


@pytest.fixture
def signed_in(client, redis, monkeypatch):
    s3 = Mock()
    s3.generate_presigned_url.return_value = "https://photos.invalid/short-lived"
    monkeypatch.setattr(app.state, "s3", s3, raising=False)
    app.state.settings.s3_bucket = "test"
    assert client.post("/api/login", json=signed()).is_success
    db = app.state.db
    return client, db, db.user.find_one()["_id"]


def nicknames(response):
    return [row["nickname"] for row in response.json()["items"]]


def test_anonymous_is_denied_everywhere(client, redis):
    student(app.state.db, "alice")
    for path in (
        "/api/directory",
        "/api/directory/facets",
        "/api/students/alice",
        "/api/me/contacts",
        "/api/me/blocks",
    ):
        assert client.get(path).status_code == 401
    assert (
        client.post("/api/students/alice/actions", json={"kind": "notify"}).status_code
        == 401
    )


def test_only_searchable_verified_students_are_listed(signed_in):
    c, db, uid = signed_in
    student(db, "alice")
    student(db, "bob", searchable=False)
    student(db, "carol", is_verified=False)
    assert nicknames(c.get("/api/directory")) == ["alice"]
    hidden = c.get("/api/students/bob")
    assert hidden.status_code == 404
    assert hidden.json()["code"] == "student_not_found"


def test_search_by_name_requires_publication_and_username_requires_sharing(signed_in):
    c, db, uid = signed_in
    other = student(db, "alice")
    db.web_profiles.insert_one({"_id": other, "name": "Zed", "surname": "Quill"})
    assert nicknames(c.get("/api/directory?q=quill")) == []
    db.web_public_profiles.insert_one(
        {"_id": other, "enabled": True, "show_name": True}
    )
    assert nicknames(c.get("/api/directory?q=zed qui")) == ["alice"]
    assert nicknames(c.get("/api/directory?q=ali")) == ["alice"]
    assert nicknames(c.get("/api/directory?q=@ALICE_tg")) == ["alice"]
    for probe in ("@a", "@alice", "@alice_t", "@lice_tg"):
        assert nicknames(c.get(f"/api/directory?q={probe}")) == []
    db.web_profiles.update_one(
        {"_id": other}, {"$set": {"contact_sharing": {"telegram": "nobody"}}}
    )
    assert nicknames(c.get("/api/directory?q=@alice_tg")) == []


def test_filters_facets_and_stable_paging(signed_in):
    c, db, uid = signed_in
    ids = [student(db, name) for name in ("bbb", "ccc", "ddd")]
    student(db, "eee", campus={"short_name": "SAM"}, parallel="I_TAS-1_010125")
    db.web_tribes.insert_one({"campus": "TAS", "name": "Blue", "members": ids[:1]})
    assert nicknames(c.get("/api/directory?tribe=Blue")) == ["bbb"]
    assert nicknames(c.get("/api/directory?campus=SAM")) == ["eee"]
    assert nicknames(c.get("/api/directory?parallel=intensive")) == ["eee"]
    assert c.get("/api/directory/facets").json()["campuses"] == [
        {"value": "SAM", "count": 1},
        {"value": "TAS", "count": 3},
    ]
    first = c.get("/api/directory?limit=2")
    assert nicknames(first) == ["bbb", "ccc"]
    student(db, "aaa")
    second = c.get("/api/directory", params={"limit": 2, "after": first.json()["next"]})
    assert nicknames(second) == ["ddd", "eee"]
    assert second.json()["next"] is None
    for query in ("after=broken", "limit=51", "parallel=other", "q=@.*"):
        assert c.get("/api/directory?" + query).status_code == 422


def test_directory_is_rate_limited_per_student(signed_in, redis):
    c, db, uid = signed_in
    redis.set(f"rl:web:directory:{uid}", "1", nx=True, ex=60)
    response = c.get("/api/directory")
    assert response.status_code == 429
    assert response.json()["code"] == "rate_limited"


def test_contacts_follow_sharing_rules(signed_in):
    c, db, uid = signed_in
    other = student(db, "alice", phone_number="+998901112233")
    db.web_profiles.insert_one(
        {"_id": other, "contacts": {"other": [{"label": "Site", "value": "private"}]}}
    )
    card = c.get("/api/students/alice").json()
    assert card["contacts"] == {"telegram": "alice_tg", "phone": None, "other": []}
    assert card["name"] is None
    assert "+998901112233" not in c.get("/api/students/alice").text
    db.web_profiles.update_one(
        {"_id": other},
        {"$set": {"contact_sharing": {"telegram": "nobody", "phone": "students"}}},
    )
    assert c.get("/api/students/alice").json()["contacts"] == {
        "telegram": None,
        "phone": "+998901112233",
        "other": [],
    }


def test_owner_edits_contacts_partially(signed_in):
    c, db, uid = signed_in
    saved = c.patch(
        "/api/me/contacts",
        json={"phone": "+998 90 000 00 00", "sharing": {"telegram": "nobody"}},
    ).json()
    assert saved["sharing"] == {
        "telegram": "nobody",
        "phone": "nobody",
        "other": "nobody",
    }
    assert db.web_profiles.find_one({"_id": uid})["phone_number"] == saved["phone"]
    event = db.security_events.find_one({"action": "profile.contacts.update"})
    assert saved["phone"] not in str(event)
    for body in (
        {"phone": "call me"},
        {"other": [{"label": "a", "value": "b"}] * 6},
        {"sharing": {"phone": "everyone"}},
        {"telegram": "someone"},
    ):
        assert c.patch("/api/me/contacts", json=body).status_code == 422


def test_blocked_student_sees_no_contacts_and_cannot_act(signed_in):
    c, db, uid = signed_in
    other = student(db, "alice")
    db.user_blocks.insert_one(
        {"_id": "b1", "user_id": other, "blocked_kind": "user", "blocked_id": uid}
    )
    card = c.get("/api/students/alice").json()
    assert card["contacts"]["telegram"] is None
    assert card["can_notify"] is False and card["can_request_contact"] is False
    response = c.post("/api/students/alice/actions", json={"kind": "notify"})
    assert response.status_code == 403
    assert db.peer_actions.count_documents({}) == 0


def test_actions_are_recorded_and_limited(signed_in):
    c, db, uid = signed_in
    other = student(db, "alice")
    path = "/api/students/alice/actions"
    response = c.post(path, json={"kind": "notify"})
    assert response.status_code == 202
    row = db.peer_actions.find_one({"_id": response.json()["id"]})
    assert (row["from_user_id"], row["to_user_id"], row["status"]) == (
        uid,
        other,
        "pending",
    )
    again = c.post(path, json={"kind": "notify"})
    assert again.status_code == 429 and again.json()["code"] == "limit_reached"
    assert c.post(path, json={"kind": "spam"}).status_code == 422
    assert (
        c.post(path, json={"kind": "request_contact", "community_id": "x"}).json()[
            "code"
        ]
        == "not_member"
    )
    db.peer_actions.insert_many(
        [{"_id": str(n), "from_user_id": uid, "created_at": now()} for n in range(19)]
    )
    assert c.post(path, json={"kind": "request_contact"}).status_code == 429
    db.peer_actions.delete_many({})
    db.notification_pauses.insert_one({"_id": uid, "until": None, "resolved_by": None})
    assert c.post(path, json={"kind": "notify"}).json()["code"] == "sender_paused"
    for lifted in ({"resolved_by": other}, {"until": now() - timedelta(hours=1)}):
        db.peer_actions.delete_many({})
        db.notification_pauses.replace_one(
            {"_id": uid}, {"until": None, "resolved_by": None, **lifted}
        )
        assert c.post(path, json={"kind": "notify"}).status_code == 202


def test_contact_can_be_shared_with_a_requester_not_yet_searchable(signed_in):
    c, db, uid = signed_in
    other = student(db, "alice", searchable=False)
    path = "/api/students/alice/actions"
    assert c.post(path, json={"kind": "share_contact"}).status_code == 404
    db.peer_actions.insert_one(
        {
            "_id": "request",
            "kind": "request_contact",
            "status": "done",
            "from_user_id": other,
            "to_user_id": uid,
            "created_at": now(),
        }
    )
    db.user.update_one({"_id": uid}, {"$set": {"telegram_username": "me_tg"}})
    assert c.post(path, json={"kind": "share_contact"}).status_code == 202


def test_block_list_add_and_remove(signed_in):
    c, db, uid = signed_in
    student(db, "alice")
    first = c.post("/api/me/blocks", json={"nickname": "Alice"})
    assert first.status_code == 201
    assert c.post("/api/me/blocks", json={"nickname": "alice"}).json() == first.json()
    assert c.get("/api/me/blocks").json()["items"] == [first.json()]
    assert c.post("/api/me/blocks", json={}).status_code == 422
    assert c.post("/api/me/blocks", json={"nickname": "nobody"}).status_code == 404
    assert c.post("/api/me/blocks", json={"nickname": "student"}).status_code == 422
    assert c.delete("/api/me/blocks/" + first.json()["id"]).status_code == 204
    assert c.delete("/api/me/blocks/" + first.json()["id"]).status_code == 404


def test_profile_update_without_phone_keeps_it(signed_in):
    c, db, uid = signed_in
    assert c.patch("/api/me/contacts", json={"phone": "+998900000000"}).is_success
    body = {"name": "Alex", "surname": "Test", "isic": ""}
    assert c.patch("/api/me", json=body).is_success
    assert db.web_profiles.find_one({"_id": uid})["phone_number"] == "+998900000000"


def test_only_the_asked_student_can_open_a_not_yet_searchable_requester(signed_in):
    c, db, uid = signed_in
    requester = student(db, "alice", searchable=False)
    stranger = student(db, "bob", searchable=False)
    db.peer_actions.insert_many(
        [
            {
                "_id": "to-me",
                "kind": "request_contact",
                "status": "done",
                "from_user_id": requester,
                "to_user_id": uid,
                "created_at": now(),
            },
            {
                "_id": "to-another",
                "kind": "request_contact",
                "status": "done",
                "from_user_id": stranger,
                "to_user_id": requester,
                "created_at": now(),
            },
        ]
    )
    card = c.get("/api/students/alice").json()
    assert card["nickname"] == "alice" and card["campus"] == "TAS"
    assert card["contacts"] == {"telegram": "alice_tg", "phone": None, "other": []}
    assert c.get("/api/students/bob").status_code == 404
    assert nicknames(c.get("/api/directory")) == []


def test_only_a_recent_delivered_request_opens_a_hidden_requester(signed_in):
    c, db, uid = signed_in
    other = student(db, "alice", searchable=False)
    db.peer_actions.insert_one(
        {
            "_id": "request",
            "kind": "request_contact",
            "from_user_id": other,
            "to_user_id": uid,
            "status": "failed",
            "created_at": now(),
        }
    )
    assert c.get("/api/students/alice").status_code == 404
    old = {"status": "done", "created_at": now() - timedelta(days=8)}
    db.peer_actions.update_one({}, {"$set": old})
    assert c.get("/api/students/alice").status_code == 404


@pytest.mark.parametrize("alice_blocks", [True, False])
def test_username_search_respects_blocks_either_way(signed_in, alice_blocks):
    c, db, uid = signed_in
    other = student(db, "alice")
    owner, target = (other, uid) if alice_blocks else (uid, other)
    db.user_blocks.insert_one(
        {"_id": "b", "user_id": owner, "blocked_kind": "user", "blocked_id": target}
    )
    assert nicknames(c.get("/api/directory?q=@alice_tg")) == []


def test_blocking_leaves_no_trace_in_the_blocked_students_history(signed_in):
    c, db, uid = signed_in
    other = student(db, "alice")
    added = c.post("/api/me/blocks", json={"nickname": "alice"})
    assert c.delete("/api/me/blocks/" + added.json()["id"]).status_code == 204
    events = list(db.security_events.find({"action": {"$regex": "^profile.block"}}))
    assert len(events) == 2
    assert all(row["actor_id"] == row["subject_id"] == uid for row in events)
    assert str(other) not in str(events)


def test_config_exposes_only_the_public_bot_id(client):
    app.state.settings.telegram_bot_id = 1000000
    config = client.get("/api/config").json()
    assert config["telegram_bot_id"] == 1000000
    assert app.state.settings.mini_key not in str(config)


def test_sandbox_client_id_blocks_the_application(signed_in):
    c, db, uid = signed_in
    db.web_apps.insert_one({"_id": "app", "name": "Rooms", "test_client_id": "test"})
    added = c.post("/api/me/blocks", json={"app_id": "test"})
    assert added.status_code == 201
    assert added.json()["blocked_id"] == "app"
    assert added.json()["test_client_id"] == "test"
    assert c.get("/api/me/blocks").json()["items"] == [added.json()]
