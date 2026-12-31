"""Pictures of app messages and the card to everyone, on a real MongoDB."""

import base64
from io import BytesIO
from uuid import uuid4

import pytest
from bson import ObjectId
from PIL import Image

from web21 import account_deletion, developers
from web21.main import app
from web21.sessions import now

from .test_api import client as client
from .test_mini_apps import admin
from .test_moderated_messages import (
    SCOPE,
    SECRET,
    add_student,
    ask,
    body,
    moderated_app,
)
from .test_moderated_messages import pytestmark as pytestmark
from .test_moderated_messages import world as world

IMAGES = "messages:images"


def picture(size=(40, 50)):
    output = BytesIO()
    Image.new("RGB", size, "green").save(output, format="PNG")
    return base64.b64encode(output.getvalue()).decode()


@pytest.fixture
def sender(world, monkeypatch):
    rows = {
        key: {"id": key, "locked": key == "openid", "titles": {"en": key}}
        for key in ("openid", "messages:send", SCOPE)
    }
    monkeypatch.setattr(developers, "catalog", lambda state, lang="en": rows)
    return world


def sending_app(world, **extra):
    key = world.app("messages:send", **extra)
    world.consent(key, "messages:send")
    template = str(uuid4())
    world.db.web_app_notice_templates.insert_one(
        {
            "_id": template,
            "app_id": key,
            "status": "approved",
            "text": "Hi {{note}}",
            "fields": {"note": {"type": "string", "max_length": 1000}},
        }
    )
    return key, world.session(key), template


def send(world, key, session, template, image, note="there"):
    params = {
        "template_id": template,
        "recipient": SECRET,
        "values": {"note": note},
        "idempotency_key": str(uuid4()),
        "image": image,
    }
    return world.call(key, "21id", "messages.send", session, params)


def test_a_message_picture_needs_its_own_grant(sender):
    add_student(sender.db, SECRET)
    key, session, template = sending_app(sender)
    refused = send(sender, key, session, template, picture())
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "insufficient_scope"
    assert not sender.db.delegated_messages.count_documents({})
    assert not sender.db.message_images.count_documents({})


def test_message_pictures_are_checked_and_stored(sender):
    add_student(sender.db, SECRET)
    key, session, template = sending_app(sender, special_scopes=[IMAGES])
    for image, note, code in (
        ("not base64!", "x", "invalid_image"),
        (base64.b64encode(b"not an image").decode(), "x", "invalid_image"),
        ("A" * 700_004, "x", "invalid_params"),
        (picture(), "x" * 1000, "caption_too_long"),
    ):
        refused = send(sender, key, session, template, image, note)
        assert refused.status_code == 422, refused.text
        assert refused.json()["code"] == code
    assert not sender.db.message_images.count_documents({})
    sent = send(sender, key, session, template, picture())
    assert sent.status_code == 200, sent.text
    stored = sender.db.message_images.find_one({"_id": sent.json()["id"]})
    assert stored["app_id"] == key and stored["data"][:2] == b"\xff\xd8"
    message = sender.db.delegated_messages.find_one()
    assert message["image"] == {
        "sha256": stored["sha256"],
        "width": 40,
        "height": 50,
    }


def test_a_moderated_picture_needs_no_extra_grant_and_moderators_see_it(world):
    add_student(world.db, SECRET)
    key, session = moderated_app(world)
    for image, text, code in (
        ("!", "x", "invalid_image"),
        ("A" * 700_004, "x", "invalid_params"),
        # 600 characters fit alone, but emoji count twice under a picture.
        (picture(), "🎄" * 600, "caption_too_long"),
    ):
        refused = ask(world, key, session, "submit", body(image=image, text=text))
        assert refused.json()["code"] == code, refused.text
    first = body(image=picture())
    sent = ask(world, key, session, "submit", first)
    assert sent.status_code == 200, sent.text
    assert ask(world, key, session, "submit", first).json() == sent.json()
    changed = ask(world, key, session, "submit", {**first, "image": picture((9, 9))})
    assert changed.json()["code"] == "idempotency_conflict"
    assert world.db.message_images.count_documents({}) == 1
    admin(world)
    listed = ask(world, key, session, "admin_list").json()["items"][0]
    assert listed["has_image"] is True
    seen = ask(world, key, session, "admin_image", {"id": sent.json()["id"]})
    assert base64.b64decode(seen.json()["image"])[:2] == b"\xff\xd8"


def card(**changes):
    return {
        "idempotency_key": str(uuid4()),
        "from_name": "Santa",
        "texts": {"en": "Happy New Year", "ru": "S Novym godom"},
        "image": picture(),
        **changes,
    }


def received(world, key, session):
    return ask(world, key, session, "received").json()["official"]


def decide(world, message_id, status):
    """The moderator's button in Telegram, as the bot records it."""
    world.db.moderated_messages.update_one(
        {"_id": message_id},
        {"$set": {"status": status, "decided_at": now(), "decided_by": 500}},
    )


def start(world, message_id):
    """The moderator approves in Telegram and the bot takes the card."""
    decide(world, message_id, "sending")


def test_only_a_global_administrator_sends_to_everyone(world):
    key, session = moderated_app(world)
    app.state.settings.global_admin_ids = str(ObjectId())
    refused = ask(world, key, session, "admin_broadcast", card())
    assert refused.status_code == 403 and refused.json()["code"] == "admin_required"
    everyone = body(audience={"type": "all"})
    assert ask(world, key, session, "submit", everyone).status_code == 422
    assert not world.db.moderated_messages.count_documents({})


def official_app(world, monkeypatch):
    admin(world)
    monkeypatch.setattr(app.state.settings, "moderation_admin_id", "500", raising=False)
    return moderated_app(world)


def test_one_card_at_a_time_and_it_never_names_its_administrator(world, monkeypatch):
    key, session = official_app(world, monkeypatch)
    nickname = world.db.user.find_one({"_id": world.me})["nickname"]
    first = card()
    sent = ask(world, key, session, "admin_broadcast", first)
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "pending" and nickname not in sent.text
    again = ask(world, key, session, "admin_broadcast", first)
    assert again.json()["id"] == sent.json()["id"]
    changed = {**first, "from_name": "Other"}
    refused = ask(world, key, session, "admin_broadcast", changed)
    assert refused.json()["code"] == "idempotency_conflict"
    refused = ask(world, key, session, "admin_broadcast", card())
    assert refused.status_code == 409 and refused.json()["code"] == "already_sending"
    assert world.db.message_images.count_documents({}) == 1
    start(world, sent.json()["id"])
    answer = ask(world, key, session, "received")
    assert nickname not in answer.text and str(world.me) not in answer.text
    official = answer.json()["official"][0]
    assert official["from_name"] == "Santa" and official["official"] is True
    assert official["text"] == "Happy New Year"
    # A delivery of it is not listed a second time, with its author.
    world.db.moderated_deliveries.insert_one(
        {
            "message_id": sent.json()["id"],
            "user_id": world.me,
            "status": "sent",
            "finished_at": official["received_at"],
        }
    )
    assert ask(world, key, session, "received").json()["items"] == []


def test_a_test_send_stays_out_of_the_inbox(world, monkeypatch):
    key, session = official_app(world, monkeypatch)
    sent = ask(world, key, session, "admin_broadcast", card(test=True))
    assert sent.status_code == 200, sent.text
    start(world, sent.json()["id"])
    assert received(world, key, session) == []


def test_deleting_the_card_stops_it(world, monkeypatch):
    key, session = official_app(world, monkeypatch)
    message = ask(world, key, session, "admin_broadcast", card()).json()["id"]
    start(world, message)
    removed = ask(world, key, session, "admin_delete", {"id": message, "revision": 0})
    assert removed.status_code == 200, removed.text
    row = world.db.moderated_messages.find_one({"_id": message})
    assert row["status"] == "removed" and row["text"] == ""
    assert "texts" not in row and "image" not in row
    assert not world.db.message_images.count_documents({})
    assert received(world, key, session) == []


def test_deleting_the_administrator_keeps_the_card_without_the_author(
    world, monkeypatch
):
    key, session = official_app(world, monkeypatch)
    message = ask(world, key, session, "admin_broadcast", card()).json()["id"]
    start(world, message)
    nickname = world.db.user.find_one({"_id": world.me})["nickname"]
    job = {
        "_id": "job",
        "subject": world.me,
        "nickname": nickname,
        "tombstone": ObjectId(),
        "alias": "deleted_x",
    }
    account_deletion.erase_records(app.state, job, account_deletion.Target(job))
    row = world.db.moderated_messages.find_one({"_id": message})
    assert row["from_name"] == "Santa" and row["texts"]["en"] == "Happy New Year"
    assert "author_id" not in row and "author_nickname" not in row
    assert row["decided_by"] != world.me


def test_only_telegram_releases_a_card(world, monkeypatch):
    key, session = official_app(world, monkeypatch)
    message = ask(world, key, session, "admin_broadcast", card()).json()["id"]
    params = {"id": message, "revision": 0, "decision": "approved"}
    refused = ask(world, key, session, "admin_decide", params)
    assert refused.status_code == 409 and refused.json()["code"] == "telegram_only"
    assert world.db.moderated_messages.find_one()["status"] == "pending"
    assert received(world, key, session) == []


def test_nothing_is_accepted_without_a_moderator(world, monkeypatch):
    key, session = official_app(world, monkeypatch)
    monkeypatch.setattr(app.state.settings, "moderation_admin_id", "", raising=False)
    refused = ask(world, key, session, "admin_broadcast", card())
    assert refused.json()["code"] == "moderation_unavailable"
    assert not world.db.moderated_messages.count_documents({})


def test_the_same_card_is_not_sent_twice_by_accident(world, monkeypatch):
    key, session = official_app(world, monkeypatch)
    first = card()
    message = ask(world, key, session, "admin_broadcast", first).json()["id"]
    decide(world, message, "sent")
    again = {**first, "idempotency_key": str(uuid4())}
    refused = ask(world, key, session, "admin_broadcast", again)
    assert refused.status_code == 409 and refused.json()["code"] == "already_sent"
    sent = ask(world, key, session, "admin_broadcast", {**again, "repeat": True})
    assert sent.status_code == 200, sent.text


def test_a_huge_picture_is_refused_and_costs_no_quota(world):
    key, session = moderated_app(world)
    add_student(world.db, SECRET)
    refused = ask(world, key, session, "submit", body(image=picture((4000, 3001))))
    assert refused.json()["code"] == "invalid_image", refused.text
    assert world.db.moderated_quotas.find_one()["count"] == 0
