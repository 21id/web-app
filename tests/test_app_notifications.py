"""Synthetic notification validation and authorization coverage."""

from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import mongomock
import pytest
from bson import ObjectId
from fastapi import HTTPException
from pydantic import ValidationError

from web21 import app_notifications as notices


def test_literal_template_cannot_execute_or_access_attributes():
    for text in (
        "{{user.name}}",
        "{% for x in y %}x{% endfor %}",
        "{{__import__('os')}}",
        "{# hidden #}",
    ):
        with pytest.raises(ValidationError):
            notices.TemplateCreate(text=text, fields={})
    with pytest.raises(ValidationError):
        notices.TemplateCreate(text="Hello {{name}}", fields={})


def test_schema_is_exact_strict_and_bounded():
    template = notices.TemplateCreate(
        text="Hello {{name}}: {{count}}",
        fields={
            "name": {"type": "string", "max_length": 8},
            "count": {"type": "integer", "minimum": 1, "maximum": 3},
        },
    )
    assert (
        notices.render(template, {"name": "Student", "count": 2}) == "Hello Student: 2"
    )
    for values in (
        {"name": "Student"},
        {"name": "Student", "count": 2, "extra": 1},
        {"name": "Student", "count": True},
        {"name": "Student", "count": 4},
        {"name": "too long student", "count": 2},
        {"name": "a\nb", "count": 2},
    ):
        with pytest.raises(HTTPException) as error:
            notices.render(template, values)
        assert error.value.status_code == 422


@pytest.mark.parametrize(
    "value",
    [
        "https://example.org",
        "www.example.org",
        "example.org/path",
        "user@example.org",
        "javascript:alert(1)",
        "a\u200bb",
        "a\u202eb",
        "a\x7fb",
        "a\u2028b",
        "ｈｔｔｐｓ：／／example.org",
    ],
)
def test_pasted_values_cannot_inject_links_or_unicode_controls(value):
    template = notices.TemplateCreate(
        text="Visit https://reviewed.example {{value}}",
        fields={"value": {"type": "string"}},
    )
    with pytest.raises(HTTPException) as error:
        notices.render(template, {"value": value})
    assert error.value.status_code == 422
    assert (
        notices.render(template, {"value": "Student"})
        == "Visit https://reviewed.example Student"
    )


@pytest.mark.parametrize("value", [10**1000, -(10**1000), float("inf"), float("nan")])
def test_numeric_overflow_is_a_validation_error(value):
    template = notices.TemplateCreate(
        text="{{value}}", fields={"value": {"type": "number"}}
    )
    with pytest.raises(HTTPException) as error:
        notices.render(template, {"value": value})
    assert error.value.status_code == 422


def test_substitution_is_literal_not_recursive():
    template = notices.TemplateCreate(
        text="{{value}}", fields={"value": {"type": "string"}}
    )
    assert (
        notices.render(template, {"value": "{{other}} <b>plain</b>"})
        == "{{other}} <b>plain</b>"
    )


def test_active_introspection_requires_approved_client_and_owner():
    owner = ObjectId()
    state = SimpleNamespace(db=mongomock.MongoClient().db, hydra=Mock())
    app_id = str(uuid4())
    state.db.web_apps.insert_one(
        {"_id": app_id, "client_id": app_id, "owner": owner, "status": "approved"}
    )
    request = SimpleNamespace(headers={"Authorization": "Bearer synthetic-token"})
    response = state.hydra.post.return_value.raise_for_status.return_value
    response.json.return_value = {
        "active": True,
        "client_id": app_id,
        "sub": str(owner),
    }
    assert notices.bearer(state, request)["_id"] == app_id
    state.hydra.post.assert_called_with(
        "/admin/oauth2/introspect", data={"token": "synthetic-token"}
    )
    for claims in (
        {"active": False, "client_id": app_id, "sub": str(owner)},
        {"active": True, "client_id": app_id, "sub": str(ObjectId())},
        {"active": True, "client_id": "another-client", "sub": str(owner)},
    ):
        response.json.return_value = claims
        with pytest.raises(HTTPException):
            notices.bearer(state, request)
    response.json.return_value = {
        "active": True,
        "client_id": app_id,
        "sub": str(owner),
    }
    state.db.web_apps.update_one({"_id": app_id}, {"$set": {"status": "rejected"}})
    with pytest.raises(HTTPException):
        notices.bearer(state, request)


def test_send_is_private_idempotent_and_revocable(monkeypatch):
    owner, recipient = ObjectId(), ObjectId()
    db = mongomock.MongoClient(tz_aware=True).db
    app_id, template_id = str(uuid4()), str(uuid4())
    state = SimpleNamespace(db=db, redis=Mock())
    state.redis.set.return_value = True
    state.redis.get.return_value = None
    request = SimpleNamespace(app=SimpleNamespace(state=state))
    application = {"_id": app_id, "owner": owner}
    monkeypatch.setattr(notices, "bearer", lambda state, request: application)
    monkeypatch.setattr(notices, "transaction", lambda db, operation: operation(None))
    db.user.insert_one({"_id": recipient, "nickname": "student", "is_verified": True})
    db.user_blocks.insert_one(
        {"user_id": recipient, "blocked_kind": "app", "blocked_id": app_id}
    )
    db.web_app_notice_templates.insert_one(
        {
            "_id": template_id,
            "app_id": app_id,
            "owner": owner,
            "status": "approved",
            "text": "Hello {{name}}",
            "fields": {"name": {"type": "string"}},
        }
    )
    payload = notices.Send(
        template_id=template_id,
        recipient="student",
        values={"name": "Student"},
        idempotency_key=uuid4(),
    )
    assert notices.send(payload, request).model_dump() == {"status": "accepted"}
    assert db.web_delivery_outbox.count_documents({}) == 0
    db.user_blocks.delete_many({})
    # Replaying an earlier request cannot silently start delivery after an unblock.
    notices.send(payload, request)
    assert db.web_delivery_outbox.count_documents({}) == 0
    payload = payload.model_copy(update={"idempotency_key": uuid4()})
    notices.send(payload, request)
    notices.send(payload, request)
    notice = db.web_delivery_outbox.find_one()
    assert notice["subject"] == recipient
    assert notice["kind"] == "app_notice"
    assert notice["app_id"] == app_id
    assert notice["owner"] == owner
    assert notice["template_id"] == template_id
    assert notice["status"] == "pending"
    assert notice["text"] == "Hello Student"
    assert db.web_delivery_outbox.count_documents({}) == 1
    record = db.web_app_notice_requests.find_one({"_id": notice["_id"]})
    assert record["expires_at"] - record["created_at"] == notices.REQUEST_RETENTION
    assert all(row.get("expires_at") for row in db.web_app_notice_quotas.find())
    # Simulate request TTL expiry without deleting the durable delivery job.
    db.web_app_notice_requests.delete_one({"_id": notice["_id"]})
    notices.send(payload, request)
    assert db.web_delivery_outbox.count_documents({}) == 1
    state.redis.set.return_value = False
    before = db.web_app_notice_requests.count_documents({})
    with pytest.raises(HTTPException) as throttled:
        notices.send(
            payload.model_copy(
                update={"idempotency_key": uuid4(), "recipient": "unknown"}
            ),
            request,
        )
    assert throttled.value.status_code == 429
    assert db.web_app_notice_requests.count_documents({}) == before
    state.redis.set.return_value = True
    with pytest.raises(HTTPException) as error:
        notices.send(payload.model_copy(update={"values": {"name": "Other"}}), request)
    assert error.value.status_code == 409
    db.web_app_notice_templates.update_one(
        {"_id": template_id}, {"$set": {"status": "revoked"}}
    )
    with pytest.raises(HTTPException) as error:
        notices.send(payload.model_copy(update={"idempotency_key": uuid4()}), request)
    assert error.value.status_code == 404


def test_owner_can_reload_templates_with_ids_and_review_status(monkeypatch):
    monkeypatch.setattr(notices, "transaction", lambda db, operation: operation(None))
    owner = ObjectId()
    state = SimpleNamespace(db=mongomock.MongoClient(tz_aware=True).db)
    app_id = uuid4()
    state.db.web_apps.insert_one(
        {"_id": str(app_id), "owner": owner, "status": "approved"}
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=state),
        state=SimpleNamespace(actor=owner),
        headers={},
        client=None,
    )
    submitted = notices.submit(
        app_id, notices.TemplateCreate(text="Hello", fields={}), request
    )
    assert notices.list_templates(app_id, request) == [submitted]
    for status in ("approved", "rejected", "revoked"):
        state.db.web_app_notice_templates.update_one(
            {"_id": str(submitted.id)}, {"$set": {"status": status}}
        )
        reloaded = notices.list_templates(app_id, request)
        assert len(reloaded) == 1
        assert reloaded[0].id == submitted.id
        assert reloaded[0].app_id == app_id
        assert reloaded[0].status == status
        assert reloaded[0].text == "Hello"
        assert reloaded[0].fields == {}


def test_template_list_denies_nonowner_and_unapproved_apps():
    owner, stranger = ObjectId(), ObjectId()
    state = SimpleNamespace(db=mongomock.MongoClient().db)
    app_id = uuid4()
    state.db.web_apps.insert_one(
        {"_id": str(app_id), "owner": owner, "status": "approved"}
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=state), state=SimpleNamespace(actor=stranger)
    )
    with pytest.raises(HTTPException) as error:
        notices.list_templates(app_id, request)
    assert error.value.status_code == 404
    request.state.actor = owner
    for status in ("pending", "rejected", "revoked"):
        state.db.web_apps.update_one({"_id": str(app_id)}, {"$set": {"status": status}})
        with pytest.raises(HTTPException) as error:
            notices.list_templates(app_id, request)
        assert error.value.status_code == 404


def test_template_list_is_bounded_and_scoped():
    owner = ObjectId()
    state = SimpleNamespace(db=mongomock.MongoClient().db)
    app_id = uuid4()
    state.db.web_apps.insert_one(
        {"_id": str(app_id), "owner": owner, "status": "approved"}
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=state), state=SimpleNamespace(actor=owner)
    )
    rows = [
        {
            "_id": str(uuid4()),
            "app_id": str(app_id),
            "owner": owner,
            "text": str(index),
            "fields": {},
            "status": "pending",
            "created_at": index,
        }
        for index in range(101)
    ]
    state.db.web_app_notice_templates.insert_many(rows)
    state.db.web_app_notice_templates.insert_one(
        {
            "_id": str(uuid4()),
            "app_id": str(uuid4()),
            "owner": owner,
            "text": "Other application",
            "fields": {},
            "status": "pending",
            "created_at": 102,
        }
    )
    state.db.web_app_notice_templates.insert_one(
        {
            "_id": str(uuid4()),
            "app_id": str(app_id),
            "owner": ObjectId(),
            "text": "Other owner",
            "fields": {},
            "status": "pending",
            "created_at": 103,
        }
    )
    result = notices.list_templates(app_id, request)
    assert [row.text for row in result] == [str(index) for index in range(100, 0, -1)]


def test_review_queue_keeps_approved_templates_reachable(monkeypatch):
    state = SimpleNamespace(db=mongomock.MongoClient().db)
    monkeypatch.setattr(notices, "operator", lambda request: (state, ObjectId()))
    app_id = str(uuid4())
    for status in ("pending", "approved", "revoked", "rejected"):
        state.db.web_app_notice_templates.insert_many(
            [
                {
                    "_id": str(uuid4()),
                    "app_id": app_id,
                    "text": str(index),
                    "fields": {},
                    "status": status,
                    "created_at": index,
                }
                for index in range(101)
            ]
        )
    result = notices.review_queue(SimpleNamespace())
    assert [row.status for row in result] == ["pending"] * 100 + ["approved"] * 100
    for status in ("pending", "approved", "revoked", "rejected"):
        filtered = notices.review_queue(SimpleNamespace(), status=status)
        assert [row.status for row in filtered] == [status] * 100


def test_ingress_fails_closed_before_database_access(monkeypatch):
    from redis.exceptions import RedisError

    state = SimpleNamespace(db=Mock(), redis=Mock())
    state.redis.set.side_effect = RedisError("unavailable")
    monkeypatch.setattr(notices, "bearer", lambda state, request: {"_id": "app"})
    payload = notices.Send(
        template_id=uuid4(), recipient="unknown", values={}, idempotency_key=uuid4()
    )
    with pytest.raises(HTTPException) as error:
        notices.send(payload, SimpleNamespace(app=SimpleNamespace(state=state)))
    assert error.value.status_code == 503
    assert not state.db.mock_calls


def test_preference_defaults_on_and_requires_boolean(monkeypatch):
    actor = ObjectId()
    state = SimpleNamespace(db=mongomock.MongoClient().db)
    state.db.user.insert_one({"_id": actor})
    monkeypatch.setattr(
        notices, "operator", lambda request, required=False: (state, actor)
    )
    request = SimpleNamespace()
    assert notices.preference(request).app_messages is True
    with pytest.raises(ValidationError):
        notices.Preference(app_messages="true")
    notices.set_preference(notices.Preference(app_messages=False), request)
    assert notices.preference(request).app_messages is False
    notices.set_preference(notices.Preference(app_messages=True), request)
    assert notices.preference(request).app_messages is True
