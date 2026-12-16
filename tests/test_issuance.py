"""Synthetic behavior coverage; Mongo transaction semantics require replica-set integration."""

import sys
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import mongomock
import pytest
from bson import ObjectId
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import web21
from web21 import issuance
from web21.sessions import now


@pytest.fixture
def portal(monkeypatch):
    app = FastAPI()
    app.include_router(issuance.router)
    state = app.state
    state.db = mongomock.MongoClient(tz_aware=True).test
    issuance.indexes(state.db)
    actor = ObjectId()
    other = ObjectId()
    state.db.user.insert_many(
        [
            {"_id": actor, "is_verified": True, "telegram_id": 123},
            {"_id": other, "is_verified": True, "telegram_id": 456},
        ]
    )
    state.db.web_campuses.insert_one({"_id": "TAS", "code": "TAS"})
    application = state.db.physical_cards.insert_one(
        {
            "subject": actor,
            "status": "submitted",
            "details": {
                "name": "Synthetic",
                "surname": "Student",
                "photo": "synthetic.jpg",
            },
        }
    ).inserted_id
    state.multicard = Mock()
    state.multicard.create.return_value = {
        "uuid": "synthetic-payment",
        "checkout_url": "https://www.apelsin.uz/synthetic",
    }
    state.multicard.status.return_value = {
        "status": "success",
        "receipt_url": "https://checkout.multicard.uz/check/synthetic-payment",
    }
    state.issuance_ofd = {
        "name": "Synthetic card",
        "mxik": "12345678901234567",
        "package_code": "1",
    }
    keys = SimpleNamespace(prepare=Mock(), bind=Mock())
    monkeypatch.setitem(sys.modules, "web21.issuance_keys", keys)
    monkeypatch.setattr(web21, "issuance_keys", keys, raising=False)
    monkeypatch.setattr(issuance, "transaction", lambda db, operation: operation(None))

    def operator(request, *, required=True):
        uid = other if request.headers.get("X-Synthetic-Other") else actor
        if required and request.headers.get("X-Synthetic-Admin") != "yes":
            raise HTTPException(403, "Administrator required")
        return state, uid

    monkeypatch.setattr(issuance, "operator", operator)
    return TestClient(app), state, actor, other, str(application), keys


def make_series(c, **changes):
    payload = dict(
        name="Synthetic series",
        limit=1,
        price_tiyin=10000,
        pickup_campuses=["TAS"],
        details_deadline=(now() + timedelta(days=2)).isoformat(),
        offer_url="https://app.21id.uz/offers/v1/offer.pdf",
        offer_version="v1",
    )
    response = c.post(
        "/api/admin/issuance/series",
        json={**payload, **changes},
        headers={"X-Synthetic-Admin": "yes"},
    )
    assert response.status_code == 200, response.text
    series = response.json()
    assert (
        c.post(
            f"/api/admin/issuance/series/{series['id']}/announce",
            headers={"X-Synthetic-Admin": "yes"},
        ).status_code
        == 200
    )
    return series


def buy(c, series, application, **changes):
    return c.post(
        "/api/issuance/checkout",
        json={
            "series_id": series["id"],
            "application_id": application,
            "pickup_campus": "TAS",
            "offer_version": "v1",
            "agree": True,
            "method": "uzum",
            **changes,
        },
    )


def test_payment_is_owner_bound_idempotent_and_allocates_once(portal):
    c, state, actor, other, application, keys = portal
    series = make_series(c)
    created = buy(c, series, application)
    assert created.status_code == 200, created.text
    order = created.json()
    assert order["status"] == "reserved"
    assert order["payment_view_url"] is None
    assert "document" not in state.db.physical_cards.find_one()
    assert state.db.web_counters.count_documents({}) == 0
    assert buy(c, series, application).json()["id"] == order["id"]
    state.multicard.create.assert_called_once()
    assert state.db.web_card_orders.find_one()["agreed_by"] == actor
    path = f"/api/issuance/orders/{order['id']}"
    assert c.get(path, headers={"X-Synthetic-Other": "yes"}).status_code == 404
    assert (
        c.post(path + "/refresh", headers={"X-Synthetic-Other": "yes"}).status_code
        == 404
    )
    paid = c.post(path + "/refresh")
    assert paid.status_code == 200, paid.text
    assert paid.json()["status"] == "paid"
    assert (
        paid.json()["payment_view_url"]
        == "https://checkout.multicard.uz/check/synthetic-payment"
    )
    assert c.post(path + "/refresh").json()["status"] == "paid"
    counters = state.db.web_issuance_series.find_one()
    assert (counters["reserved"], counters["paid"]) == (0, 1)
    assert state.db.web_delivery_outbox.count_documents({"kind": "issuance_paid"}) == 1
    assert (
        state.db.web_delivery_outbox.find_one({"kind": "issuance_paid"})["subject"]
        == actor
    )
    assert (
        state.db.web_delivery_outbox.count_documents({"kind": "issuance.keys.prepare"})
        == 1
    )
    assert state.db.web_card_orders.find_one()["paid_application"] == application
    keys.prepare.assert_called_once_with(state, application)
    physical = state.db.physical_cards.find_one({"_id": ObjectId(application)})
    assert physical["document"] == physical["details"]["document"] == "DTAS 000001"
    assert state.db.web_counters.find_one({"_id": "document:TAS"})["value"] == 1


def test_fiscal_line_uses_series_price_and_frozen_campus(portal):
    c, state, actor, other, application, keys = portal
    series = make_series(c, price_tiyin=27500)
    order = buy(c, series, application).json()
    state.multicard.create.assert_called_once_with(
        27500, "uzum", [{**state.issuance_ofd, "price": 27500, "qty": 1}]
    )
    assert "price" not in state.issuance_ofd and "qty" not in state.issuance_ofd
    state.db.web_campuses.update_one({"_id": "TAS"}, {"$set": {"code": "NEW"}})
    assert c.post(f"/api/issuance/orders/{order['id']}/refresh").status_code == 200
    assert state.db.physical_cards.find_one()["document"] == "DTAS 000001"


@pytest.mark.parametrize("nested", [False, True])
def test_payment_retains_legacy_document_without_allocating(portal, nested):
    c, state, actor, other, application, keys = portal
    field = "details.document" if nested else "document"
    state.db.physical_cards.update_one(
        {"_id": ObjectId(application)},
        {"$set": {field: "ATAS000123", "key_ref": "synthetic-existing"}},
    )
    order = buy(c, make_series(c), application).json()
    assert c.post(f"/api/issuance/orders/{order['id']}/refresh").status_code == 200
    physical = state.db.physical_cards.find_one()
    assert physical["document"] == physical["details"]["document"] == "ATAS000123"
    assert state.db.web_counters.count_documents({}) == 0


def test_key_failure_keeps_paid_order_and_retries_once_per_pass(portal):
    c, state, actor, other, application, keys = portal
    order = buy(c, make_series(c), application).json()
    keys.prepare.side_effect = HTTPException(503, "Synthetic vault unavailable")
    issuance.reconcile_pending(state)
    assert keys.prepare.call_count == 1
    assert state.db.web_card_orders.find_one()["payment_status"] == "paid"
    assert (
        state.db.web_delivery_outbox.find_one({"kind": "issuance.keys.prepare"})[
            "status"
        ]
        == "pending"
    )
    issuance.reconcile_pending(state)
    assert keys.prepare.call_count == 2
    keys.prepare.side_effect = None
    response = c.post(f"/api/issuance/orders/{order['id']}/refresh")
    assert response.status_code == 200 and response.json()["payment_status"] == "paid"
    assert keys.prepare.call_count == 3
    assert (
        state.db.web_delivery_outbox.find_one({"kind": "issuance.keys.prepare"})[
            "status"
        ]
        == "done"
    )
    assert state.db.web_counters.find_one()["value"] == 1


def test_resume_is_owner_scoped_and_public_series_only_active(portal):
    c, state, actor, other, application, keys = portal
    series = make_series(c)
    assert [row["id"] for row in c.get("/api/issuance/series").json()] == [series["id"]]
    order = buy(c, series, application).json()
    assert c.get("/api/issuance/orders").json() == [order]
    assert (
        c.get("/api/issuance/orders", headers={"X-Synthetic-Other": "yes"}).json() == []
    )
    assert c.get("/api/issuance/series").json() == []
    state.db.web_issuance_series.update_one(
        {},
        {
            "$set": {
                "reserved": 0,
                "details_deadline": now() - timedelta(seconds=1),
            }
        },
    )
    assert c.get("/api/issuance/series").json() == []


def test_checkout_requires_valid_pickup_code_before_reserving(portal):
    c, state, actor, other, application, keys = portal
    series = make_series(c)
    state.db.web_campuses.update_one({}, {"$set": {"code": "invalid"}})
    assert buy(c, series, application).status_code == 409
    assert state.db.web_card_orders.count_documents({}) == 0
    assert state.db.web_counters.count_documents({}) == 0
    state.multicard.create.assert_not_called()


def test_unconfirmed_payment_keeps_inventory_and_timer_settles(portal):
    c, state, actor, other, application, keys = portal
    series = make_series(c)
    order = buy(c, series, application).json()
    state.multicard.status.return_value = {"status": "draft", "receipt_url": None}
    assert (
        c.post(f"/api/issuance/orders/{order['id']}/refresh").json()["status"]
        == "reserved"
    )
    assert state.db.web_issuance_series.find_one()["reserved"] == 1
    second = state.db.physical_cards.insert_one(
        {
            "subject": actor,
            "status": "submitted",
            "details": {"name": "S", "surname": "T", "photo": "p"},
        }
    ).inserted_id
    assert buy(c, series, str(second)).status_code == 409
    state.multicard.status.return_value = {"status": "success", "receipt_url": None}
    issuance.reconcile_pending(state)
    assert state.db.web_card_orders.find_one()["status"] == "paid"
    assert state.db.web_issuance_series.find_one()["paid"] == 1


def test_fulfillment_requires_uid_and_vault_and_never_activates(portal):
    c, state, actor, other, application, keys = portal
    series = make_series(c)
    order = buy(c, series, application).json()
    c.post(f"/api/issuance/orders/{order['id']}/refresh")
    path = f"/api/admin/issuance/orders/{order['id']}"
    admin = {"X-Synthetic-Admin": "yes"}
    assert c.post(path + "/fulfillment", json={"status": "bought"}).status_code == 403
    assert (
        c.post(
            path + "/fulfillment", json={"status": "printed"}, headers=admin
        ).status_code
        == 409
    )
    assert (
        c.post(
            path + "/fulfillment", json={"status": "bought"}, headers=admin
        ).status_code
        == 200
    )
    assert (
        c.post(
            path + "/fulfillment", json={"status": "printed"}, headers=admin
        ).status_code
        == 409
    )
    uid = "04112233445566"
    staged = c.post(path + "/prepare", json={"uid": uid}, headers=admin)
    assert staged.status_code == 200
    assert staged.json()["uid"] is None
    assert staged.json()["ready_to_print"] is True
    assert not state.db.physical_cards.find_one({"_id": ObjectId(application)}).get(
        "uid"
    )
    assert state.db.web_card_orders.find_one()["pending_uid"] == uid
    keys.bind.assert_called_once_with(state, application, uid)
    assert (
        c.post(
            path + "/fulfillment", json={"status": "printed"}, headers=admin
        ).status_code
        == 409
    )
    state.db.physical_cards.update_one(
        {"_id": ObjectId(application)},
        {"$set": {"key_ref": "synthetic-vault-reference"}},
    )
    assert (
        c.post(
            path + "/fulfillment", json={"status": "printed"}, headers=admin
        ).status_code
        == 409
    )
    state.db.web_issuance_series.update_one(
        {"_id": series["id"]},
        {"$set": {"details_deadline": now() - timedelta(seconds=1)}},
    )
    printed = c.post(path + "/fulfillment", json={"status": "printed"}, headers=admin)
    assert printed.json()["status"] == "printed"
    assert printed.json()["ready_to_print"] is False
    assert printed.json()["uid"] == uid
    assert (
        c.post(
            path + "/fulfillment", json={"status": "delivered"}, headers=admin
        ).json()["status"]
        == "delivered"
    )
    physical = state.db.physical_cards.find_one({"_id": ObjectId(application)})
    assert physical["status"] == "production"
    assert physical["printed_at"] == state.db.web_card_orders.find_one()["printed_at"]
    assert physical["uid"] == uid
    assert "activated_at" not in physical
    assert state.db.web_cards.count_documents({}) == 0


@pytest.mark.parametrize("surname", [None, "", "absent"])
def test_checkout_accepts_name_and_photo_without_surname(portal, surname):
    c, state, actor, other, application, keys = portal
    update = (
        {"$unset": {"details.surname": ""}}
        if surname == "absent"
        else {"$set": {"details.surname": surname}}
    )
    state.db.physical_cards.update_one({"_id": ObjectId(application)}, update)
    assert buy(c, make_series(c), application).status_code == 200


@pytest.mark.parametrize("missing", ["name", "photo"])
def test_checkout_requires_name_and_photo(portal, missing):
    c, state, actor, other, application, keys = portal
    state.db.physical_cards.update_one(
        {"_id": ObjectId(application)}, {"$unset": {f"details.{missing}": ""}}
    )
    assert buy(c, make_series(c), application).status_code == 409
    state.multicard.create.assert_not_called()


@pytest.mark.parametrize(
    "physical_status,existing_uid,expected",
    [
        ("approved", False, "production"),
        ("active", True, "active"),
        ("submitted", True, "submitted"),
    ],
)
def test_print_preserves_preexisting_hardware_and_terminal_status(
    portal, physical_status, existing_uid, expected
):
    c, state, actor, other, application, keys = portal
    series = make_series(c)
    order = buy(c, series, application).json()
    assert c.post(f"/api/issuance/orders/{order['id']}/refresh").status_code == 200
    path = f"/api/admin/issuance/orders/{order['id']}"
    admin = {"X-Synthetic-Admin": "yes"}
    assert (
        c.post(
            path + "/fulfillment", json={"status": "bought"}, headers=admin
        ).status_code
        == 200
    )
    uid = "04112233445566"
    values = {"status": physical_status, "key_ref": "synthetic-existing"}
    if existing_uid:
        values["uid"] = uid
    state.db.physical_cards.update_one({"_id": ObjectId(application)}, {"$set": values})
    assert (
        c.post(path + "/prepare", json={"uid": uid}, headers=admin).status_code == 200
    )
    state.db.web_issuance_series.update_one(
        {"_id": series["id"]},
        {"$set": {"details_deadline": now() - timedelta(seconds=1)}},
    )
    assert (
        c.post(
            path + "/fulfillment",
            json={"status": "printed", "uid": "04665544332211"},
            headers=admin,
        ).status_code
        == 409
    )
    state.db.physical_cards.update_one(
        {"_id": ObjectId(application)}, {"$set": {"uid": "04665544332211"}}
    )
    assert (
        c.post(
            path + "/fulfillment", json={"status": "printed", "uid": uid}, headers=admin
        ).status_code
        == 409
    )
    restore_uid = {"$set": {"uid": uid}} if existing_uid else {"$unset": {"uid": ""}}
    state.db.physical_cards.update_one({"_id": ObjectId(application)}, restore_uid)
    assert (
        c.post(
            path + "/fulfillment", json={"status": "printed", "uid": uid}, headers=admin
        ).status_code
        == 200
    )
    physical = state.db.physical_cards.find_one({"_id": ObjectId(application)})
    assert physical["status"] == expected
    assert physical["uid"] == uid
    assert physical["printed_at"] == state.db.web_card_orders.find_one()["printed_at"]


def test_checkout_rejects_foreign_application_and_consent_tampering(portal):
    c, state, actor, other, application, keys = portal
    series = make_series(c)
    foreign = state.db.physical_cards.insert_one(
        {
            "subject": other,
            "status": "submitted",
            "details": {"name": "Synthetic", "surname": "Other", "photo": "other.jpg"},
        }
    ).inserted_id
    assert buy(c, series, str(foreign)).status_code == 409
    assert buy(c, series, application, agree=False).status_code == 422
    assert buy(c, series, application, offer_version="old").status_code == 409
    assert buy(c, series, application, pickup_campus="OTHER").status_code == 422
    assert buy(c, series, application, price_tiyin=1).status_code == 422
    assert buy(c, series, application, method="payme").status_code == 422
    state.multicard.create.assert_not_called()
    assert state.db.web_card_orders.count_documents({}) == 0
    assert state.db.web_issuance_series.find_one()["reserved"] == 0


def test_ambiguous_creation_holds_reservation_and_does_not_retry(portal):
    from web21.multicard import MulticardError

    c, state, actor, other, application, keys = portal
    series = make_series(c)
    state.multicard.create.side_effect = MulticardError("Synthetic unavailable")
    assert buy(c, series, application).status_code == 503
    existing = buy(c, series, application)
    assert existing.status_code == 200
    assert existing.json()["payment_status"] == "unknown"
    state.multicard.create.assert_called_once()
    assert state.db.web_issuance_series.find_one()["reserved"] == 1
    assert (
        c.post(f"/api/issuance/orders/{existing.json()['id']}/refresh").status_code
        == 409
    )


@pytest.mark.parametrize("terminal", ["rejected", "expired", "revoked"])
def test_terminal_cards_cannot_checkout_or_fulfill(portal, terminal):
    c, state, actor, other, application, keys = portal
    series = make_series(c)
    state.db.physical_cards.update_one({}, {"$set": {"status": terminal}})
    assert buy(c, series, application).status_code == 409
    state.multicard.create.assert_not_called()
    state.db.physical_cards.update_one({}, {"$set": {"status": "submitted"}})
    order = buy(c, series, application).json()
    physical = state.db.physical_cards.find_one()
    assert physical["issuance_order_id"] == order["id"]
    assert physical["status"] == "approved"
    assert not physical.get("uid")
    assert c.post(f"/api/issuance/orders/{order['id']}/refresh").status_code == 200
    path = f"/api/admin/issuance/orders/{order['id']}"
    admin = {"X-Synthetic-Admin": "yes"}
    state.db.web_card_orders.update_one({}, {"$set": {"status": "bought"}})
    state.db.physical_cards.update_one({}, {"$set": {"status": terminal}})
    assert (
        c.post(
            path + "/prepare", json={"uid": "04112233445566"}, headers=admin
        ).status_code
        == 409
    )
    assert (
        c.post(
            path + "/fulfillment", json={"status": "printed"}, headers=admin
        ).status_code
        == 409
    )
    state.db.web_card_orders.update_one({}, {"$set": {"status": "printed"}})
    assert (
        c.post(
            path + "/fulfillment", json={"status": "delivered"}, headers=admin
        ).status_code
        == 409
    )
    keys.bind.assert_not_called()
    assert not state.db.physical_cards.find_one().get("uid")


def ambiguous_order(portal):
    from web21.multicard import MulticardError

    c, state, actor, other, application, keys = portal
    state.multicard.create.side_effect = MulticardError("Synthetic unavailable")
    assert buy(c, make_series(c), application).status_code == 503
    return state.db.web_card_orders.find_one()


def test_manual_reconcile_requires_admin_evidence_verified_success_and_audit(portal):
    c, state, actor, other, application, keys = portal
    row = ambiguous_order(portal)
    payment_id = "12345678-1234-4234-8234-123456789012"
    path = f"/api/admin/issuance/orders/{row['_id']}/reconcile"
    payload = {
        "payment_uuid": payment_id,
        "merchant_match_reference": "synthetic-merchant-case",
        "merchant_match_confirmed": True,
    }
    admin = {"X-Synthetic-Admin": "yes"}
    assert c.post(path, json=payload).status_code == 403
    assert (
        c.post(path, json={"payment_uuid": payment_id}, headers=admin).status_code
        == 422
    )
    state.multicard.status.return_value = {
        "status": "success",
        "payment_time": (now() - timedelta(days=1)).isoformat(),
    }
    assert c.post(path, json=payload, headers=admin).status_code == 409
    state.multicard.status.return_value = {
        "status": "draft",
        "payment_time": now().isoformat(),
    }
    assert c.post(path, json=payload, headers=admin).status_code == 409
    assert not state.db.web_card_orders.find_one().get("payment_id")
    assert state.db.web_issuance_series.find_one()["reserved"] == 1
    keys.prepare.assert_not_called()
    state.multicard.status.return_value = {
        "status": "success",
        "payment_time": now().isoformat(),
        "receipt_url": None,
    }
    response = c.post(path, json=payload, headers=admin)
    assert response.status_code == 200, response.text
    assert response.json()["payment_status"] == "paid"
    state.multicard.status.assert_called_with(
        payment_id, row["price_tiyin"], row["payment_method"]
    )
    audit = state.db.admin_audit.find_one({"action": "issuance.reconcile"})
    assert audit["actor"] == actor
    assert audit["payment_id"] == payment_id
    assert audit["merchant_match_reference"] == payload["merchant_match_reference"]
    assert c.post(path, json=payload, headers=admin).status_code == 409


@pytest.mark.parametrize("failure", ["unavailable", "duplicate", "missing_time"])
def test_manual_reconcile_failure_never_attaches_or_releases(portal, failure):
    from web21.multicard import MulticardError

    c, state, actor, other, application, keys = portal
    row = ambiguous_order(portal)
    payment_id = "12345678-1234-4234-8234-123456789012"
    if failure == "unavailable":
        state.multicard.status.side_effect = MulticardError("Synthetic mismatch")
    elif failure == "duplicate":
        state.db.web_card_orders.insert_one({"payment_id": payment_id})
        state.multicard.status.return_value = {
            "status": "success",
            "payment_time": now().isoformat(),
        }
    else:
        state.multicard.status.return_value = {"status": "success"}
    response = c.post(
        f"/api/admin/issuance/orders/{row['_id']}/reconcile",
        json={
            "payment_uuid": payment_id,
            "merchant_match_reference": "synthetic-case",
            "merchant_match_confirmed": True,
        },
        headers={"X-Synthetic-Admin": "yes"},
    )
    assert response.status_code == (503 if failure == "unavailable" else 409)
    assert not state.db.web_card_orders.find_one({"_id": row["_id"]}).get("payment_id")
    assert state.db.web_issuance_series.find_one()["reserved"] == 1
    assert state.db.admin_audit.count_documents({"action": "issuance.reconcile"}) == 0
    keys.prepare.assert_not_called()


def test_admin_terms_audience_and_deadline_controls(portal):
    c, state, actor, other, application, keys = portal
    state.db.user.insert_one({"is_verified": True})
    unverified = state.db.user.insert_one(
        {"is_verified": False, "telegram_id": 789}
    ).inserted_id
    state.db.physical_cards.insert_one({"subject": unverified, "status": "submitted"})
    series = make_series(c)
    assert (
        state.db.web_delivery_outbox.count_documents({"kind": "issuance_notice"}) == 2
    )
    repeat = c.post(
        f"/api/admin/issuance/series/{series['id']}/announce",
        headers={"X-Synthetic-Admin": "yes"},
    )
    assert repeat.json() == {"queued": 0}
    assert c.get("/api/admin/issuance/series").status_code == 403
    payload = {
        k: v for k, v in series.items() if k in issuance.SeriesCreate.model_fields
    }
    for changes in (
        {"offer_url": "http://app.21id.uz/offers/v1/offer.pdf"},
        {"offer_url": "https://app.21id.uz/offers/latest.pdf"},
        {"pickup_campuses": ["UNKNOWN"]},
        {"price_tiyin": True},
    ):
        assert (
            c.post(
                "/api/admin/issuance/series",
                json={**payload, **changes},
                headers={"X-Synthetic-Admin": "yes"},
            ).status_code
            == 422
        )
    state.db.web_issuance_series.update_one(
        {}, {"$set": {"details_deadline": now() - timedelta(seconds=1)}}
    )
    assert buy(c, series, application).status_code == 409
    state.multicard.create.assert_not_called()
