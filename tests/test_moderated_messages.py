"""Moderated messages, admin grants and Wrapped school data, on a real MongoDB."""

import asyncio
import json
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from bson import ObjectId
from fastapi import HTTPException
from pymongo import MongoClient

from web21 import (
    account_deletion,
    data_export,
    developers,
    mini_apps,
    moderated_messages,
    school,
)
from web21.main import app
from web21.sessions import now

from .test_api import client as client
from .test_login import signed
from .test_mini_apps import World, admin

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_MONGO_URI"), reason="Requires a real MongoDB"
)
SCOPE = "messages:moderated"
SECRET = "secretauthor"


@pytest.fixture
def world(client, monkeypatch):
    name = "test_moderated_" + uuid4().hex[:10]
    with MongoClient(os.environ["TEST_MONGO_URI"], tz_aware=True) as mongo:
        db = mongo[name]
        db.user.insert_many(list(app.state.db.user.find()))
        app.state.db = db
        rows = {
            key: {"id": key, "locked": key == "openid", "titles": {"en": key}}
            for key in ("openid", "school:read", "school:logtime:read", SCOPE)
        }
        monkeypatch.setattr(developers, "catalog", lambda state, lang="en": rows)
        for module in (mini_apps, moderated_messages):
            asyncio.run(module.indexes(db))
        result = World(client)
        assert client.post("/api/login", json=signed(True)).status_code == 200
        yield result
        mongo.drop_database(name)


def add_student(db, nickname, **fields):
    uid = ObjectId()
    db.user.insert_one(
        {
            "_id": uid,
            "nickname": nickname,
            "is_verified": True,
            "campus": {"short_name": "SKD"},
            "wave_name": "Beta",
            **fields,
        }
    )
    return uid


def moderated_app(world, **extra):
    key = world.app(special_scopes=[SCOPE], **extra)
    return key, world.session(key)


def body(**changes):
    return {
        "idempotency_key": str(uuid4()),
        "audience": {"type": "user", "value": SECRET},
        "text": "Thank you",
        "signed": False,
        **changes,
    }


def ask(world, key, session, method, params=None):
    return world.call(key, "21id", "moderated." + method, session, params)


def deliver(world, app_id, author, *, signed_=False):
    """What the bot leaves after an approved message reached the signed-in student."""
    message = str(uuid4())
    world.db.moderated_messages.insert_one(
        {
            "_id": message,
            "app_id": app_id,
            "author_id": author,
            "author_nickname": SECRET,
            "idempotency_key": str(uuid4()),
            "audience": {"type": "wave", "value": "Alpha"},
            "text": "Guess me",
            "signed": signed_,
            "status": "sent",
            "created_at": now(),
        }
    )
    world.db.moderated_deliveries.insert_one(
        {
            "message_id": message,
            "user_id": world.me,
            "status": "sent",
            "guesses": 0,
            "finished_at": now(),
        }
    )
    return message


def test_submit_is_idempotent_limited_and_needs_an_audience(world):
    add_student(world.db, SECRET)
    key, session = moderated_app(world)
    first = body()
    answer = ask(world, key, session, "submit", first)
    assert answer.status_code == 200, answer.text
    assert answer.json()["status"] == "pending"
    assert ask(world, key, session, "submit", first).json() == answer.json()
    changed = ask(world, key, session, "submit", {**first, "text": "Other"})
    assert changed.status_code == 409
    assert changed.json()["code"] == "idempotency_conflict"
    for audience in (
        {"type": "user", "value": "nobody"},
        {"type": "user", "value": "student"},  # the author alone
        {"type": "wave", "value": "Nowhere"},
        {"type": "tribe", "value": "Nobody"},
    ):
        empty = ask(world, key, session, "submit", body(audience=audience))
        assert empty.status_code == 404
        assert empty.json()["code"] == "audience_empty"
    for text in ("", "  ", "x" * 601):
        assert ask(world, key, session, "submit", body(text=text)).status_code == 422
    for _ in range(4):
        assert ask(world, key, session, "submit", body()).status_code == 200
    refused = ask(world, key, session, "submit", body())
    assert refused.status_code == 429 and refused.json()["code"] == "limit_per_sender"
    assert ask(world, key, session, "submit", first).status_code == 200
    assert world.db.moderated_messages.count_documents({}) == 5
    mine = ask(world, key, session, "mine").json()
    assert len(mine["items"]) == 5 and mine["next"] is None
    assert mine["items"][0]["audience"] == {"type": "user", "value": SECRET}
    assert str(world.me) not in json.dumps(mine)


def test_an_unsigned_tree_ball_never_names_its_author(world):
    author = add_student(world.db, SECRET)
    key, session = moderated_app(world)
    tree = {"type": "tree"}
    for refused in (
        body(audience=tree, text="x" * 201),
        body(audience={"type": "tree", "value": "x"}),
        body(audience={"type": "wave"}),
    ):
        assert ask(world, key, session, "submit", refused).status_code == 422
    own = ask(world, key, session, "submit", body(audience=tree, text="x" * 200))
    assert own.status_code == 200, own.text
    assert ask(world, key, session, "mine").json()["items"][0]["audience"] == tree
    assert ask(world, key, session, "wall").json()["items"] == []  # still pending

    ball = deliver(world, key, author)
    world.db.moderated_messages.update_one(
        {"_id": ball}, {"$set": {"audience": tree, "decided_at": now()}}
    )
    wall = ask(world, key, session, "wall")
    assert [set(i) for i in wall.json()["items"]] == [
        {"id", "text", "signed", "approved_at"}
    ]
    assert SECRET not in wall.text and str(author) not in wall.text
    # Even with a delivery row there is nothing to receive and nothing to guess.
    assert ask(world, key, session, "received").json()["items"] == []
    refused = ask(world, key, session, "guess", {"id": ball, "nickname": SECRET})
    assert refused.status_code == 404 and SECRET not in refused.text
    world.db.moderated_messages.update_one({"_id": ball}, {"$set": {"signed": True}})
    shown = ask(world, key, session, "wall").json()["items"][0]
    assert shown["author"] == {"nickname": SECRET, "photo_url": None}
    other, token = moderated_app(world)
    assert ask(world, other, token, "wall").json()["items"] == []


def test_parallel_submits_keep_the_daily_limit(world):
    add_student(world.db, SECRET)
    key = str(uuid4())
    user = world.db.user.find_one({"_id": world.me})

    def one(_):
        try:
            moderated_messages.submit(
                app.state, key, user, moderated_messages.Submit(**body())
            )
            return 200
        except developers.Problem as problem:
            return problem.status_code

    with ThreadPoolExecutor(16) as pool:
        statuses = list(pool.map(one, range(16)))
    assert sorted(statuses) == [200] * 5 + [429] * 11


def test_a_secret_author_stays_secret_until_guessed(world):
    author = add_student(world.db, SECRET)
    key, session = moderated_app(world)
    message = deliver(world, key, author)

    def hidden(response):
        assert SECRET not in response.text and str(author) not in response.text
        return response.json()

    item = hidden(ask(world, key, session, "received"))["items"][0]
    assert item["guesses_left"] == 3 and "author" not in item and "hint" not in item
    wrong = {"id": message, "nickname": "someone"}
    assert hidden(ask(world, key, session, "guess", wrong)) == {
        "correct": False,
        "guesses_left": 2,
        "hint": "SKD",
    }
    assert hidden(ask(world, key, session, "guess", wrong))["hint"] == "Beta"
    assert hidden(ask(world, key, session, "received"))["items"][0]["hint"] == "Beta"
    right = ask(world, key, session, "guess", {"id": message, "nickname": SECRET})
    assert right.json() == {
        "correct": True,
        "guesses_left": 0,
        "author": {"nickname": SECRET, "photo_url": None},
    }
    revealed = ask(world, key, session, "received").json()["items"][0]
    assert revealed["author"]["nickname"] == SECRET
    # Three wrong answers end the game for good.
    second = deliver(world, key, author)
    for _ in range(3):
        hidden(ask(world, key, session, "guess", {**wrong, "id": second}))
    late = ask(world, key, session, "guess", {"id": second, "nickname": SECRET})
    assert hidden(late) == {"correct": False, "guesses_left": 0, "hint": "Beta"}
    signed_message = deliver(world, key, author, signed_=True)
    shown = ask(world, key, session, "received").json()["items"]
    assert [i["author"]["nickname"] for i in shown if i["id"] == signed_message] == [
        SECRET
    ]


def test_parallel_guesses_are_counted_once_each(world):
    author = add_student(world.db, SECRET)
    key = str(uuid4())
    message = deliver(world, key, author)
    user = world.db.user.find_one({"_id": world.me})
    params = moderated_messages.Guess(id=message, nickname="someone")

    def one(_):
        return moderated_messages.guess(app.state, key, user, params)

    with ThreadPoolExecutor(16) as pool:
        answers = list(pool.map(one, range(24)))
    assert world.db.moderated_deliveries.find_one()["guesses"] == 3
    assert not any("author" in a for a in answers)
    assert sorted({a["guesses_left"] for a in answers}) == [0, 1, 2]


def test_only_a_recipient_of_this_app_may_guess(world):
    author = add_student(world.db, SECRET)
    key, session = moderated_app(world)
    other, other_session = moderated_app(world)
    message = deliver(world, key, author)
    undelivered = deliver(world, key, author)
    world.db.moderated_deliveries.update_one(
        {"message_id": undelivered}, {"$set": {"status": "failed"}}
    )
    theirs = deliver(world, key, author)
    world.db.moderated_deliveries.update_one(
        {"message_id": theirs}, {"$set": {"user_id": ObjectId()}}
    )
    for app_id, token, target in (
        (other, other_session, message),
        (key, session, undelivered),
        (key, session, theirs),
        (key, session, str(uuid4())),
    ):
        params = {"id": target, "nickname": SECRET}
        denied = ask(world, app_id, token, "guess", params)
        assert denied.status_code == 404 and SECRET not in denied.text
    assert ask(world, other, other_session, "received").json()["items"] == []
    assert [i["id"] for i in ask(world, key, session, "received").json()["items"]] == [
        message
    ]


def test_without_the_grant_or_a_session_nothing_works(world):
    add_student(world.db, SECRET)
    plain = world.app()
    session = world.session(plain)
    # A grant for every student is not this grant, and the other way round.
    students = world.app(special_scopes=["school:students:read"])
    for key, token in ((plain, session), (students, world.session(students))):
        for method, params in (("submit", body()), ("mine", {}), ("received", {})):
            refused = ask(world, key, token, method, params)
            assert refused.status_code == 403, refused.text
            assert refused.json()["code"] == "insufficient_scope"
    key, token = moderated_app(world)
    assert ask(world, key, None, "mine").status_code == 401
    assert (
        world.call(key, "school21", "student", token, {"login": "x"}).status_code == 403
    )
    world.db.web_apps.update_one({"_id": key}, {"$set": {"special_scopes": []}})
    assert ask(world, key, token, "mine").status_code == 403


def test_the_admin_grants_each_scope_and_revoking_ends_sessions(world):
    app.state.settings.global_admin_ids = str(world.me)
    key = world.app()
    both = ["school:students:read", SCOPE]
    url = f"/api/admin/mini-apps/{key}/special-scopes"
    for scopes in (both, [SCOPE]):
        response = world.client.put(url, json={"scopes": scopes, "reason": "thanks"})
        assert response.status_code == 204, response.text
        assert world.db.web_apps.find_one({"_id": key})["special_scopes"] == scopes
        if scopes == both:
            world.session(key)
    assert not world.db.mini_sessions.count_documents({"app_id": key})
    with pytest.raises(Exception, match="Unknown permission"):
        developers.check_scopes(app.state, ["openid", SCOPE])


def test_logtime_and_feedback_need_consent_and_name_no_reviewer(world, monkeypatch):
    seen = []

    def fetch(state, path, params=None, **_):
        seen.append((path, params))
        if path.endswith("logtime"):
            return 6.5
        return {"averageVerifierInterest": 3.5, "reviewer": SECRET}

    monkeypatch.setattr(school, "fetch", fetch)
    world.db.user.update_one({"_id": world.me}, {"$set": {"nickname": "studentx"}})
    only_read = world.app("school:read")
    world.consent(only_read, "school:read")
    token = world.session(only_read)
    span = {"from": "2026-01-01", "to": "2026-01-07"}
    for method, params in (("logtime", span), ("feedback", {})):
        refused = world.call(only_read, "school21", method, token, params)
        assert refused.status_code == 403
    assert not seen
    scopes = ("school:logtime:read", "school:feedback:read")
    key = world.app(*scopes)
    world.consent(key, *scopes)
    token = world.session(key)
    week = world.call(key, "school21", "logtime", token, span)
    assert week.json() == {"week": "2025-12-29", "hours": 6.5, "next": "2026-01-05"}
    assert seen[-1] == ("/v1/participants/studentx/logtime", {"date": "2026-01-01"})
    backwards = {"from": "2026-02-01", "to": "2026-01-01"}
    assert world.call(key, "school21", "logtime", token, backwards).status_code == 422
    feedback = world.call(key, "school21", "feedback", token)
    assert SECRET not in feedback.text
    assert feedback.json() == {
        "averageVerifierPunctuality": None,
        "averageVerifierInterest": 3.5,
        "averageVerifierThoroughness": None,
        "averageVerifierFriendliness": None,
    }


def test_removing_an_app_and_an_author_removes_the_messages(world):
    author = add_student(world.db, SECRET)
    deliver(world, "gone-app", author)
    deliver(world, "kept-app", author)
    account_deletion.forget_messages(world.db, {"app_id": "gone-app"})
    assert world.db.moderated_messages.distinct("app_id") == ["kept-app"]
    assert world.db.moderated_deliveries.count_documents({}) == 1


def test_a_declared_scope_is_no_grant(world):
    add_student(world.db, SECRET)
    # As stored by a portal that did not know the scope yet.
    key = world.app(SCOPE)
    world.consent(key, SCOPE)
    session = world.session(key)
    refused = ask(world, key, session, "submit", body())
    assert refused.status_code == 403 and refused.json()["code"] == "insufficient_scope"
    world.db.mini_sessions.update_many({}, {"$set": {"scopes": ["openid", SCOPE]}})
    assert ask(world, key, session, "mine").status_code == 403


@pytest.mark.parametrize(
    "lost",
    [{"special_scopes": []}, {"mini.hidden": True}, {"status": "suspended"}],
)
def test_every_method_stops_when_the_app_loses_the_grant(world, lost):
    author = add_student(world.db, SECRET)
    key, session = moderated_app(world)
    message = deliver(world, key, author)
    world.db.web_apps.update_one({"_id": key}, {"$set": lost})
    for method, params in (
        ("submit", body()),
        ("mine", {}),
        ("received", {}),
        ("guess", {"id": message, "nickname": SECRET}),
        ("wall", {}),
    ):
        refused = ask(world, key, session, method, params)
        assert refused.status_code in (401, 403), (method, refused.text)
        assert SECRET not in refused.text
    assert world.db.moderated_messages.count_documents({}) == 1
    assert world.db.moderated_deliveries.find_one()["guesses"] == 0


def test_counts_of_a_single_reader_are_not_reported(world):
    add_student(world.db, SECRET)
    key, session = moderated_app(world)
    for audience in (
        {"type": "user", "value": SECRET},
        {"type": "wave", "value": "Beta"},
    ):
        ask(world, key, session, "submit", body(audience=audience))
    world.db.moderated_messages.update_many(
        {}, {"$set": {"recipients": 0, "delivered": 0}}
    )
    items = {
        i["audience"]["type"]: i
        for i in ask(world, key, session, "mine").json()["items"]
    }
    assert not {"recipients", "delivered"} & set(items["user"])
    assert items["wave"]["recipients"] == 0 and items["wave"]["delivered"] == 0


def test_a_paused_sender_cannot_submit(world):
    add_student(world.db, SECRET)
    key, session = moderated_app(world)
    first = body()
    sent = ask(world, key, session, "submit", first)
    world.db.notification_pauses.insert_one({"_id": world.me, "resolved_by": None})
    refused = ask(world, key, session, "submit", body())
    assert refused.status_code == 403 and refused.json()["code"] == "sender_paused"
    assert ask(world, key, session, "submit", first).json() == sent.json()
    assert world.db.moderated_messages.count_documents({}) == 1


def test_empty_audiences_are_throttled(world):
    add_student(world.db, SECRET)
    key, session = moderated_app(world)
    world.redis.values.clear()

    def submit(value):
        params = body(audience={"type": "user", "value": value})
        return world.call(key, "21id", "moderated.submit", session, params, fresh=False)

    codes = [submit(f"nobody{i}").json()["code"] for i in range(60)]
    assert set(codes) == {"audience_empty"}
    # A real nickname answers the same as a missing one from here on.
    for value in ("nobody", SECRET):
        assert submit(value).json()["code"] == "rate_limited"


def test_registering_again_keeps_the_daily_count(world):
    add_student(world.db, SECRET)
    key, session = moderated_app(world)
    for _ in range(5):
        assert ask(world, key, session, "submit", body()).status_code == 200
    new = ObjectId()
    account_deletion.carry_quotas(
        world.db, {"new_id": new}, type("Target", (), {"uid": world.me})
    )
    user = {**world.db.user.find_one({"_id": world.me}), "_id": new}
    with pytest.raises(developers.Problem) as refused:
        moderated_messages.submit(
            app.state, key, user, moderated_messages.Submit(**body())
        )
    assert refused.value.status_code == 429


def test_the_export_holds_own_words_and_no_other_author(world):
    author = add_student(world.db, SECRET)
    key, session = moderated_app(world)
    ask(world, key, session, "submit", body(text="my own words"))
    deliver(world, key, author)
    exported = data_export.messages(world.db, world.me)
    text = repr(exported)
    assert "my own words" in text
    assert SECRET not in repr([r for r in exported if r["direction"] == "received"])
    assert str(author) not in text and "Guess me" not in text
    assert [r["type"] for r in exported] == [
        "moderated_messages",
        "moderated_deliveries",
    ]


def test_a_real_tribe_is_accepted_with_a_cold_cache(world, monkeypatch):
    key, session = moderated_app(world)
    world.db.user.update_one({"_id": world.me}, {"$set": {"campus.uuid": "c1"}})
    down = [True]

    def fetch(state, path, params=None, **_):
        assert path == "/v1/campuses/c1/coalitions"
        if down[0]:
            raise HTTPException(502, "School 21 API unavailable")
        return {"coalitions": [{"coalitionId": 7, "name": "Otters "}]}

    monkeypatch.setattr(school, "fetch", fetch)
    world.db.web_tribes.insert_one({"campus": "TAS", "name": "Drawn", "members": []})
    world.db.web_school_tribe_memberships.insert_one(
        {"_id": ObjectId(), "tribe_name": "Expired", "expires_at": now()}
    )

    def submit(name):
        audience = {"type": "tribe", "value": name}
        return ask(world, key, session, "submit", body(audience=audience))

    # Stored sources need no School 21; an unknown name is not "empty" while it is down.
    assert submit("Drawn").status_code == 200
    assert submit("Expired").status_code == 200
    assert submit("Otters").status_code == 502
    down[0] = False
    assert submit("Otters").status_code == 200
    unknown = submit("otters")
    assert unknown.status_code == 404 and unknown.json()["code"] == "audience_empty"


def admin_ask(world, key, session, method, params=None):
    return ask(world, key, session, "admin_" + method, params)


def admin_calls(message):
    return (
        ("list", {}),
        ("update", {"id": message, "text": "Changed", "revision": 0}),
        ("delete", {"id": message, "revision": 0}),
        ("decide", {"id": message, "decision": "approved", "revision": 0}),
    )


def test_only_a_global_administrator_of_a_granted_app_moderates(world):
    author = add_student(world.db, SECRET)
    key, session = moderated_app(world)
    message = deliver(world, key, author)

    def refused(app_id, token, code):
        for method, params in admin_calls(message):
            answer = admin_ask(world, app_id, token, method, params)
            assert answer.status_code == 403 and answer.json()["code"] == code
            assert SECRET not in answer.text and "Guess me" not in answer.text

    # An ordinary student, and the app's own administrator, are not enough.
    app.state.settings.global_admin_ids = str(ObjectId())
    refused(key, session, "admin_required")
    world.db.web_apps.update_one(
        {"_id": key}, {"$set": {"owner": world.me, "manager_ids": [world.me]}}
    )
    refused(key, session, "admin_required")
    admin(world)
    world.db.web_apps.update_one({"_id": key}, {"$set": {"special_scopes": []}})
    refused(key, session, "insufficient_scope")
    assert world.db.moderated_messages.find_one()["text"] == "Guess me"
    assert not world.db.admin_audit.count_documents({})


def test_a_moderator_edits_and_removes_only_its_apps_items(world):
    admin(world)
    author = add_student(world.db, SECRET)
    key, session = moderated_app(world)
    other, other_session = moderated_app(world)
    message = deliver(world, key, author)
    for method, params in admin_calls(message)[1:]:
        missing = admin_ask(world, other, other_session, method, params)
        assert missing.status_code == 404 and "Guess me" not in missing.text
    assert admin_ask(world, other, other_session, "list").json()["items"] == []

    listed = admin_ask(world, key, session, "list", {"q": "guess"}).json()["items"]
    assert [(i["id"], i["author"], i["revision"]) for i in listed] == [
        (message, {"nickname": SECRET}, 0)
    ]
    assert admin_ask(world, key, session, "list", {"q": ".*"}).json()["items"] == []
    change = {"id": message, "text": "Kinder words", "revision": 0}
    item = admin_ask(world, key, session, "update", change).json()
    assert (item["text"], item["edited"], item["revision"]) == ("Kinder words", True, 1)
    for method, params in (("update", change), ("delete", {**change, "text": None})):
        params = {k: v for k, v in params.items() if v is not None}
        stale = admin_ask(world, key, session, method, params)
        assert stale.status_code == 409 and stale.json()["code"] == "revision_changed"
    seen = ask(world, key, session, "received").json()["items"][0]
    assert seen["text"] == "Kinder words" and seen["edited"] is True
    assert "author" not in seen

    for status in ("approved", "sending"):
        world.db.moderated_messages.update_one(
            {"_id": message}, {"$set": {"status": status}}
        )
        for method, params in admin_calls(message)[1:]:
            if method == "decide":
                continue
            busy = admin_ask(world, key, session, method, {**params, "revision": 1})
            assert busy.status_code == 409 and busy.json()["code"] == "busy"
    world.db.moderated_messages.update_one(
        {"_id": message}, {"$set": {"status": "sent"}}
    )
    removal = {"id": message, "revision": 1}
    assert admin_ask(world, key, session, "delete", removal).json() == {"ok": True}
    assert ask(world, key, session, "received").json()["items"] == []
    guess = {"id": message, "nickname": SECRET}
    assert ask(world, key, session, "guess", guess).status_code == 404
    row = world.db.moderated_messages.find_one({"_id": message})
    assert (row["status"], row["text"]) == ("removed", "")
    again = admin_ask(world, key, session, "update", {**change, "revision": 2})
    assert again.json()["code"] == "not_editable"
    trail = repr(list(world.db.admin_audit.find())) + repr(
        list(world.db.security_events.find())
    )
    for word in ("moderated.list", "moderated.update", "moderated.delete"):
        assert word in trail
    assert "Kinder words" not in trail and "Guess me" not in trail


def test_a_pending_item_is_decided_once_and_on_the_revision_seen(world):
    admin(world)
    author = add_student(world.db, SECRET)
    key, session = moderated_app(world)
    other, other_session = moderated_app(world)
    message = deliver(world, key, author)
    world.db.moderated_messages.update_one(
        {"_id": message}, {"$set": {"status": "pending"}, "$unset": {"decided_at": ""}}
    )
    verdict = {"id": message, "decision": "rejected", "revision": 0}
    missing = admin_ask(world, other, other_session, "decide", verdict)
    assert missing.status_code == 404
    stale = admin_ask(world, key, session, "decide", {**verdict, "revision": 3})
    assert stale.status_code == 409 and stale.json()["code"] == "revision_changed"

    def one(decision):
        params = {**verdict, "decision": decision, "reason": " Not kind "}
        return admin_ask(world, key, session, "decide", params)

    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(one, ("approved", "rejected")))
    won, lost = sorted(answers, key=lambda a: a.status_code)
    assert (won.status_code, lost.status_code) == (200, 409)
    assert lost.json()["code"] == "already_decided"
    row = world.db.moderated_messages.find_one({"_id": message})
    assert row["status"] == won.json()["status"] and row["revision"] == 1
    assert row["decided_by"] == world.me and row["decided_at"]
    assert row.get("reason") == ("Not kind" if row["status"] == "rejected" else None)
    trail = repr(list(world.db.admin_audit.find())) + repr(
        list(world.db.security_events.find())
    )
    assert "moderated." in trail
    assert "Not kind" not in trail and "Guess me" not in trail


def test_a_removed_tree_item_leaves_the_wall_and_the_author_sees_why(world):
    admin(world)
    add_student(world.db, SECRET)
    key, session = moderated_app(world)
    first = body(audience={"type": "tree"}, text="A wish")
    message = ask(world, key, session, "submit", first).json()["id"]
    long = {"id": message, "text": "x" * 201, "revision": 0}
    assert admin_ask(world, key, session, "update", long).status_code == 422
    change = {**long, "text": "A better wish"}
    assert admin_ask(world, key, session, "update", change).status_code == 200
    # The author's retry is still the same submission.
    assert ask(world, key, session, "submit", first).json()["id"] == message
    mine = ask(world, key, session, "mine").json()["items"][0]
    assert mine["edited"] is True and mine["text"] == "A better wish"
    world.db.moderated_messages.update_one(
        {"_id": message}, {"$set": {"status": "sent", "decided_at": now()}}
    )
    assert ask(world, key, session, "wall").json()["items"][0]["edited"] is True
    removal = {"id": message, "revision": 1}
    assert admin_ask(world, key, session, "delete", removal).status_code == 200
    assert ask(world, key, session, "wall").json()["items"] == []
    mine = ask(world, key, session, "mine").json()["items"][0]
    assert (mine["status"], mine["text"]) == ("removed", "")
    assert ask(world, key, session, "submit", first).json()["id"] == message
