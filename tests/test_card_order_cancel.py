"""Cancelling and expiring unpaid card orders, and money that arrives late."""

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from bson import ObjectId
from pymongo import MongoClient

from web21 import issuance
from web21.multicard import MulticardError
from web21.sessions import now

from .test_issuance import buy, make_series
from .test_issuance import portal as portal
from .test_management import client as client
from .test_management import portal as session  # noqa: F401

ADMIN = {"X-Synthetic-Admin": "yes"}
DRAFT = {"status": "draft", "receipt_url": None}
PAID = {"status": "success", "receipt_url": None}


@pytest.fixture
def shop(portal):
    """One reserved, unpaid order in a series of one card."""
    c, state, actor, _, card, _ = portal
    state.multicard.status.return_value = DRAFT
    series = make_series(c)
    order = buy(c, series).json()
    return SimpleNamespace(
        c=c,
        state=state,
        db=state.db,
        actor=actor,
        card=card,
        series=series,
        order=order,
    )


def cancel(shop, **kw):
    return shop.c.post(f"/api/issuance/orders/{shop.order['id']}/cancel", **kw)


def admin_cancel(shop, headers=ADMIN, **body):
    return shop.c.post(
        f"/api/admin/card-orders/{shop.order['id']}/cancel",
        json={"reason": "student asked", **body},
        headers=headers,
    )


def stored(shop):
    return shop.db.web_card_orders.find_one({"_id": shop.order["id"]})


def held(shop):
    """Whether the order still keeps its slot, its card and its unique keys."""
    row = stored(shop)
    series = shop.db.web_issuance_series.find_one()
    card = shop.db.physical_cards.find_one({"_id": ObjectId(shop.card)})
    signs = {
        row["status"] == "reserved",
        series["reserved"] == 1,
        card.get("issuance_order_id") == row["_id"],
        "active_key" in row,
        "owner_series" in row,
    }
    assert len(signs) == 1, "partly released"
    return signs.pop()


def age(shop, **passed):
    field = "cancelled_at" if stored(shop)["status"] == "cancelled" else "created_at"
    shop.db.web_card_orders.update_one(
        {}, {"$set": {field: now() - timedelta(**passed)}}
    )


def test_a_student_cancels_and_can_order_again(shop):
    assert shop.order["can_cancel"] is True and shop.order["needs_refund"] is False
    assert shop.order["expires_at"]
    other = cancel(shop, headers={"X-Synthetic-Other": "yes"})
    assert other.status_code == 404 and held(shop)
    done = cancel(shop).json()
    assert (done["status"], done["can_cancel"]) == ("cancelled", False)
    assert done["checkout_url"] is None and done["expires_at"] is None
    assert not held(shop)
    assert stored(shop)["payment_id"] == "synthetic-payment"
    # Repeating it returns the slot only once.
    assert cancel(shop).json()["status"] == "cancelled"
    assert shop.db.web_issuance_series.find_one()["reserved"] == 0
    shop.state.multicard.create.return_value = {
        "uuid": "second-payment",
        "checkout_url": "https://www.apelsin.uz/second",
    }
    again = buy(shop.c, shop.series)
    assert again.status_code == 200 and again.json()["id"] != shop.order["id"]


def test_a_paid_order_is_settled_not_cancelled(shop):
    shop.state.multicard.status.return_value = PAID
    answer = cancel(shop)
    assert answer.status_code == 409
    assert answer.json()["detail"]["code"] == "order_already_paid"
    assert stored(shop)["status"] == "paid"
    series = shop.db.web_issuance_series.find_one()
    assert (series["reserved"], series["paid"]) == (0, 1)
    assert cancel(shop).status_code == 409


@pytest.mark.parametrize("state", ["processing", "error", "revert", "hold"])
def test_an_unknown_provider_state_releases_nothing(shop, state):
    shop.state.multicard.status.return_value = {"status": state, "receipt_url": None}
    for answer in (cancel(shop), admin_cancel(shop, confirm_unknown=True)):
        assert answer.status_code == 503
        assert answer.json()["detail"]["code"] == "payment_status_unknown"
    age(shop, days=3)
    issuance.reconcile_pending(shop.state)
    assert held(shop)


def test_an_unreachable_provider_releases_nothing(shop):
    shop.state.multicard.status.side_effect = MulticardError("down")
    assert cancel(shop).status_code == 503
    assert admin_cancel(shop, confirm_unknown=True).status_code == 503
    age(shop, days=3)
    issuance.reconcile_pending(shop.state)
    assert held(shop)
    shop.state.multicard = None
    assert cancel(shop).status_code == 503 and held(shop)


def test_only_an_administrator_cancels_an_unconfirmed_payment(shop):
    shop.db.web_card_orders.update_one(
        {}, {"$set": {"payment_status": "unknown"}, "$unset": {"payment_id": ""}}
    )
    assert shop.c.get("/api/issuance/orders").json()[0]["can_cancel"] is False
    assert cancel(shop).json()["detail"]["code"] == "payment_status_unknown"
    assert admin_cancel(shop).json()["detail"]["code"] == "payment_status_unknown"
    assert held(shop)
    assert admin_cancel(shop, headers={}, confirm_unknown=True).status_code == 403
    assert admin_cancel(shop, reason="no", confirm_unknown=True).status_code == 422
    assert held(shop)
    assert admin_cancel(shop, confirm_unknown=True).json()["status"] == "cancelled"
    assert not held(shop)
    entry = shop.db.admin_audit.find_one({"action": "issuance.cancel"})
    assert entry["target"] == shop.order["id"] and entry["actor"] == shop.actor
    assert entry["reason"] == "student asked" and entry["confirm_unknown"] is True


def test_a_payment_id_that_arrives_during_a_cancel_is_checked_first(shop, monkeypatch):
    """Checkout can attach its payment between the read and the transaction."""
    shop.db.web_card_orders.update_one(
        {}, {"$set": {"payment_status": "creating"}, "$unset": {"payment_id": ""}}
    )

    def attached(db, operation):
        db.web_card_orders.update_one(
            {}, {"$set": {"payment_id": "late-id", "payment_status": "pending"}}
        )
        return operation(None)

    monkeypatch.setattr(issuance, "transaction", attached)
    answer = admin_cancel(shop, confirm_unknown=True)
    assert answer.json()["detail"]["code"] == "payment_status_unknown"
    assert held(shop)


def test_unpaid_orders_expire_after_a_day(shop):
    age(shop, hours=23)
    issuance.reconcile_pending(shop.state)
    assert held(shop)
    age(shop, hours=25)
    issuance.reconcile_pending(shop.state)
    assert not held(shop)
    assert shop.db.admin_audit.find_one({"action": "issuance.expire"})["actor"] is None


def test_a_payment_at_the_last_minute_wins_over_expiry(shop):
    age(shop, hours=25)
    shop.state.multicard.status.return_value = PAID
    issuance.reconcile_pending(shop.state)
    assert stored(shop)["status"] == "paid"


def test_a_late_payment_asks_for_a_refund_and_revives_nothing(shop):
    cancel(shop)
    shop.state.multicard.status.return_value = PAID
    age(shop, days=6)
    issuance.reconcile_pending(shop.state)
    row = stored(shop)
    assert (row["status"], row["needs_refund"]) == ("cancelled", True)
    assert row["payment_status"] != "paid" and not held(shop)
    assert shop.db.web_issuance_series.find_one()["paid"] == 0
    assert shop.db.web_delivery_outbox.count_documents({"kind": "issuance_paid"}) == 0
    listed = shop.c.get(
        "/api/admin/issuance/orders",
        params={"series_id": shop.series["id"]},
        headers=ADMIN,
    ).json()[0]
    assert listed["needs_refund"] is True and listed["payment_view_url"]
    calls = shop.state.multicard.status.call_count
    issuance.reconcile_pending(shop.state)
    assert shop.state.multicard.status.call_count == calls
    late = {"action": "issuance.late_payment"}
    assert shop.db.admin_audit.count_documents(late) == 1


def test_cancelled_orders_are_checked_hourly_for_a_week(shop):
    cancel(shop)
    calls = shop.state.multicard.status.call_count
    for _ in range(2):
        issuance.reconcile_pending(shop.state)
    assert shop.state.multicard.status.call_count == calls + 1
    past = now() - timedelta(hours=2)
    shop.db.web_card_orders.update_one({}, {"$set": {"payment_checked_at": past}})
    age(shop, days=8)
    issuance.reconcile_pending(shop.state)
    assert shop.state.multicard.status.call_count == calls + 1


def test_public_profile_state_of_the_card(session):  # noqa: F811
    from web21.cards import public_profile

    _, state, me, _ = session
    user = state.db.user.find_one({"_id": me})
    assert public_profile(state, user) == {"enabled": False, "url": None}
    state.db.web_public_profiles.insert_one({"_id": me, "enabled": True})
    state.settings.mini_public_origin = "https://21id.test"
    assert public_profile(state, user) == {
        "enabled": True,
        "url": "https://21id.test/student",
    }


@pytest.mark.skipif(
    not os.getenv("TEST_MONGO_URI"), reason="Requires a Mongo replica set"
)
@pytest.mark.parametrize("round_", range(8))
def test_a_cancel_and_a_payment_at_once_have_one_winner(round_, monkeypatch):
    monkeypatch.setattr(issuance, "prepare_paid_keys", lambda state, row: None)
    with MongoClient(os.environ["TEST_MONGO_URI"], tz_aware=True) as mongo:
        db = mongo["cancel_test_" + uuid4().hex]
        try:
            issuance.indexes(db)
            card, owner = ObjectId(), ObjectId()
            order = {
                "_id": "order",
                "owner": owner,
                "series_id": "series",
                "application_id": str(card),
                "active_key": str(card),
                "owner_series": f"series:{owner}",
                "status": "reserved",
                "payment_status": "pending",
                "payment_id": "payment",
                "payment_method": "uzum",
                "price_tiyin": 100,
                "pickup_campus": "TAS",
                "pickup_campus_code": "TAS",
                "created_at": now(),
            }
            db.web_card_orders.insert_one(dict(order))
            db.web_issuance_series.insert_one(
                {"_id": "series", "reserved": 1, "paid": 0}
            )
            db.physical_cards.insert_one(
                {"_id": card, "status": "approved", "issuance_order_id": "order"}
            )
            # Created up front: a transaction cannot race an implicit collection.
            for name in ("admin_audit", "web_counters"):
                db.create_collection(name)
            state = SimpleNamespace(db=db)
            start = threading.Barrier(3)

            def run(action):
                start.wait()
                return action()

            with ThreadPoolExecutor(3) as pool:
                jobs = [
                    pool.submit(run, action)
                    for action in (
                        lambda: issuance.settle_payment(state, order, dict(PAID)),
                        lambda: issuance.release(
                            state, order, "issuance.cancel", owner
                        ),
                        lambda: issuance.release(state, order, "issuance.expire", None),
                    )
                ]
                for job in jobs:
                    job.result(timeout=30)
            row = db.web_card_orders.find_one()
            series = db.web_issuance_series.find_one()
            assert series["reserved"] == 0
            if row["status"] == "paid":
                assert series["paid"] == 1 and "needs_refund" not in row
                assert db.physical_cards.find_one()["issuance_order_id"] == "order"
            else:
                assert row["status"] == "cancelled" and row["needs_refund"] is True
                assert series["paid"] == 0 and "active_key" not in row
                assert "issuance_order_id" not in db.physical_cards.find_one()
        finally:
            mongo.drop_database(db.name)
