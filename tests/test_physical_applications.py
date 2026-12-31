"""Synthetic-only physical applications; no provider, Vault or Telegram traffic."""

from datetime import timedelta
from io import BytesIO
from itertools import count
from unittest.mock import Mock
from uuid import uuid4

import pytest

from web21 import issuance
from web21.administration import revision
from web21.physical import REVIEWED, legacy_unpaid_numbers, unset_legacy_numbers
from web21.sessions import active_member, now

from .test_api import client as client
from .test_management import portal as portal


@pytest.fixture
def application(portal, monkeypatch):
    c, state, me, other = portal
    store = Mock()
    store.get_object.side_effect = lambda **kw: {"Body": BytesIO(b"portrait")}
    store.generate_presigned_url.return_value = "https://example.org/portrait"
    monkeypatch.setattr(state, "s3", store, raising=False)
    monkeypatch.setattr(issuance, "transaction", lambda db, operation: operation(None))
    state.settings.s3_bucket = "synthetic-private"
    state.db.web_profiles.insert_one(
        dict(_id=me, name="Ada", surname="Example", photo="profiles/source.jpg")
    )
    # No digital card, campus configuration, identifier or document is needed.
    state.db.user.update_one({"_id": me}, {"$unset": {"campus": "", "nickname": ""}})
    return c, state, me, other, store


def approval(c):
    return {
        "approve": True,
        "version": c.get("/api/physical").json()["version"],
        "card_type": "21ID Original",
    }


def submit(application):
    c, state, *_ = application
    assert c.post("/api/physical", json=approval(c)).status_code == 200
    return state.db.physical_cards.find_one()


def test_application_requires_only_verified_name_and_portrait(application):
    c, state, me, _, store = application
    row = submit(application)
    assert "document" not in row and "student_id" not in row
    assert "document" not in row["details"] and "student_id" not in row["details"]
    assert row["details"]["photo"].startswith("profiles/print/")
    assert row["details"]["photo"] != "profiles/source.jpg"
    assert store.put_object.call_args.kwargs["Bucket"] == "synthetic-private"
    assert store.put_object.call_args.kwargs["Body"] == b"portrait"
    assert state.db.web_counters.count_documents({}) == 0
    before = state.db.physical_cards.find_one()
    assert c.get("/api/physical").status_code == 200
    assert state.db.physical_cards.find_one() == before
    assert state.db.web_counters.count_documents({}) == 0


def test_reading_legacy_active_card_preserves_authentication_and_numbers(application):
    c, state, me, *_ = application
    key = state.db.physical_cards.insert_one(
        {
            "subject": me,
            "status": "active",
            "card_type": "21ID Original",
            "technology": "MIFARE Ultralight C",
            "uid": "0412345678ABCD",
            "key_ref": "synthetic-reference",
            "approved_details_at": now(),
            "details": {
                "name": "Ada",
                "surname": "Example",
                "photo": "private",
                "document": "STAS000042",
                "campus": "TAS",
            },
        }
    ).inserted_id
    before = state.db.physical_cards.find_one({"_id": key})
    assert active_member(state.db, {"_id": me}, f"id_card:{key}")
    assert c.get("/api/physical").status_code == 200
    assert state.db.physical_cards.find_one({"_id": key}) == before
    assert state.db.web_counters.count_documents({}) == 0
    assert active_member(state.db, {"_id": me}, f"id_card:{key}")


@pytest.mark.parametrize(
    "missing,value",
    [
        ("name", ""),
        ("name", " \n "),
        ("photo", ""),
        ("photo", " \n "),
    ],
)
def test_incomplete_application_cannot_be_submitted(application, missing, value):
    c, state, me, *_ = application
    state.db.user.update_one({"_id": me}, {"$unset": {missing: ""}})
    state.db.web_profiles.update_one({"_id": me}, {"$set": {missing: value}})
    assert c.post("/api/physical", json=approval(c)).status_code == 409
    assert not state.db.physical_cards.find_one()


def test_application_normalizes_name_and_allows_missing_surname(application):
    c, state, me, *_ = application
    state.db.user.update_one({"_id": me}, {"$unset": {"surname": ""}})
    state.db.web_profiles.update_one(
        {"_id": me},
        {
            "$set": {"name": "  Ada \n Lovelace  "},
            "$unset": {"surname": ""},
        },
    )
    row = submit(application)
    assert row["details"]["name"] == "Ada Lovelace"
    assert row["details"]["surname"] == ""
    state.db.web_profiles.update_one({"_id": me}, {"$set": {"name": " \n "}})
    assert c.patch(f"/api/physical/{row['_id']}", json=approval(c)).status_code == 409


@pytest.mark.parametrize(
    "action,status", [("produce", "approved"), ("provision", "production")]
)
def test_new_application_cannot_bypass_paid_issuance(
    application, monkeypatch, action, status
):
    c, state, me, *_ = application
    row = submit(application)
    state.settings.global_admin_ids = str(me)
    state.db.physical_cards.update_one(
        {"_id": row["_id"]}, {"$set": {"status": status}}
    )
    before = state.db.physical_cards.find_one()
    hardware = Mock()
    monkeypatch.setattr("web21.physical.call", hardware)
    assert (
        c.post(
            f"/api/physical/{row['_id']}",
            json={
                "action": action,
                "uid": "0412345678ABCD",
            },
        ).status_code
        == 409
    )
    assert state.db.physical_cards.find_one() == before
    hardware.assert_not_called()


@pytest.mark.parametrize(
    "action,status",
    [
        ("produce", "approved"),
        ("provision", "production"),
        ("issue", "production"),
        ("activate", "issued"),
    ],
)
def test_linked_order_cannot_bypass_fulfillment(
    application, monkeypatch, action, status
):
    c, state, me, *_ = application
    row = submit(application)
    state.settings.global_admin_ids = str(me)
    state.db.physical_cards.update_one(
        {"_id": row["_id"]},
        {
            "$set": {
                "status": status,
                "uid": "0412345678ABCD",
                "key_ref": "synthetic-reference",
            }
        },
    )
    state.db.web_card_orders.insert_one(
        {
            "application_id": str(row["_id"]),
            "status": "printed",
        }
    )
    before = state.db.physical_cards.find_one()
    hardware = Mock()
    monkeypatch.setattr("web21.physical.call", hardware)
    path = f"/api/physical/{row['_id']}"
    assert (
        c.post(
            path,
            json={
                "action": action,
                "reason": "synthetic reason",
                "revision": revision(row, REVIEWED),
            },
        ).status_code
        == 409
    )
    assert state.db.physical_cards.find_one() == before
    hardware.assert_not_called()
    state.db.web_card_orders.update_one({}, {"$set": {"status": "delivered"}})
    if action in ("issue", "activate"):
        assert (
            c.post(path, json={"action": action, "uid": "04FFFFFFFFFFFF"}).status_code
            == 409
        )
        assert state.db.physical_cards.find_one() == before
        assert (
            c.post(
                path,
                json={
                    "action": action,
                    "reason": "synthetic reason",
                    "revision": revision(row, REVIEWED),
                },
            ).status_code
            == 200
        )
        assert state.db.physical_cards.find_one()["uid"] == "0412345678ABCD"
    else:
        assert (
            c.post(
                path,
                json={
                    "action": action,
                    "reason": "synthetic reason",
                    "revision": revision(row, REVIEWED),
                },
            ).status_code
            == 409
        )


@pytest.mark.parametrize(
    "action,status",
    [
        ("reject", "submitted"),
        ("revoke", "approved"),
        ("replace", "production"),
    ],
)
@pytest.mark.parametrize("order_status", ["reserved", "paid", "bought", "printed"])
def test_undelivered_order_blocks_destructive_card_transition(
    application, action, status, order_status
):
    c, state, me, *_ = application
    row = submit(application)
    state.settings.global_admin_ids = str(me)
    state.db.physical_cards.update_one(
        {"_id": row["_id"]},
        {
            "$set": {
                "status": status,
                "issuance_order_id": "synthetic-order",
            }
        },
    )
    state.db.web_card_orders.insert_one(
        {
            "_id": "synthetic-order",
            "application_id": str(row["_id"]),
            "status": order_status,
        }
    )
    before = state.db.physical_cards.find_one()
    order_before = state.db.web_card_orders.find_one()
    assert (
        c.post(
            f"/api/physical/{row['_id']}",
            json={
                "action": action,
                "reason": "synthetic reason",
                "revision": revision(row, REVIEWED),
            },
        ).status_code
        == 409
    )
    assert state.db.physical_cards.find_one() == before
    assert state.db.web_card_orders.find_one() == order_before


@pytest.mark.parametrize(
    "action,status",
    [
        ("reject", "submitted"),
        ("revoke", "approved"),
        ("replace", "production"),
    ],
)
@pytest.mark.parametrize("previous_order", [None, "synthetic-previous-order"])
def test_reservation_race_blocks_stale_destructive_transition(
    application, monkeypatch, action, status, previous_order
):
    c, state, me, *_ = application
    row = submit(application)
    state.settings.global_admin_ids = str(me)
    collection = state.db.physical_cards
    values = {"status": status}
    if previous_order is not None:
        values["issuance_order_id"] = previous_order
    collection.update_one({"_id": row["_id"]}, {"$set": values})
    update = collection.update_one

    def reserve_before_transition(query, values, **kwargs):
        update({"_id": row["_id"]}, {"$set": {"issuance_order_id": "synthetic-order"}})
        return update(query, values, **kwargs)

    monkeypatch.setattr(collection, "update_one", reserve_before_transition)
    assert (
        c.post(
            f"/api/physical/{row['_id']}",
            json={
                "action": action,
                "reason": "synthetic reason",
                "revision": revision(row, REVIEWED),
            },
        ).status_code
        == 409
    )
    current = collection.find_one({"_id": row["_id"]})
    assert current["status"] == status
    assert current["open_subject"] == me
    assert current["issuance_order_id"] == "synthetic-order"


def test_uid_bound_historical_card_keeps_legacy_production_path(
    application, monkeypatch
):
    c, state, me, *_ = application
    row = submit(application)
    state.settings.global_admin_ids = str(me)
    state.db.physical_cards.update_one(
        {"_id": row["_id"]},
        {
            "$set": {
                "status": "approved",
                "uid": "0412345678ABCD",
                "document": "CTAS 000123",
            }
        },
    )
    hardware = Mock()
    monkeypatch.setattr("web21.physical.call", hardware)
    path = f"/api/physical/{row['_id']}"
    assert (
        c.post(path, json={"action": "produce", "uid": "04FFFFFFFFFFFF"}).status_code
        == 409
    )
    assert c.post(path, json={"action": "produce"}).status_code == 200
    assert c.post(path, json={"action": "provision"}).status_code == 200
    hardware.assert_called_once_with(
        state,
        "card/issue",
        subject=str(me),
        card_id=str(row["_id"]),
        uid="0412345678ABCD",
    )
    assert state.db.physical_cards.find_one()["document"] == "CTAS 000123"


def test_unverified_identity_cannot_apply(application):
    c, state, me, *_ = application
    payload = approval(c)
    state.db.user.update_one({"_id": me}, {"$set": {"is_verified": False}})
    assert c.post("/api/physical", json=payload).status_code == 401
    assert not state.db.physical_cards.find_one()


def test_refresh_copies_snapshot_and_preserves_provisioned_credentials(application):
    c, state, me, *_ = application
    row = submit(application)
    key = row["_id"]
    state.db.physical_cards.update_one(
        {"_id": key},
        {
            "$set": {
                "status": "production",
                "uid": "0412345678ABCD",
                "key_ref": "synthetic-reference",
                "document": "CTAS 000123",
                "details.document": "CTAS 000123",
            }
        },
    )
    state.db.web_profiles.update_one(
        {"_id": me}, {"$set": {"name": "Grace", "photo": "profiles/refreshed.jpg"}}
    )
    state.db.web_issuance_series.insert_one(
        {"_id": "synthetic-series", "details_deadline": now() + timedelta(hours=1)}
    )
    state.db.web_card_orders.insert_one(
        {
            "_id": "synthetic-order",
            "application_id": str(key),
            "series_id": "synthetic-series",
            "status": "bought",
        }
    )
    assert c.patch(f"/api/physical/{key}", json=approval(c)).status_code == 200
    updated = state.db.physical_cards.find_one({"_id": key})
    assert updated["details"]["name"] == "Grace"
    assert updated["details"]["photo"] != row["details"]["photo"]
    assert updated["details"]["photo"].startswith("profiles/print/")
    assert updated["uid"] == "0412345678ABCD"
    assert updated["key_ref"] == "synthetic-reference"
    assert updated["document"] == updated["details"]["document"] == "CTAS 000123"
    assert state.db.web_card_orders.find_one()["details_updated_at"]


def test_unlinked_application_can_refresh_before_checkout(application):
    c, state, me, *_ = application
    row = submit(application)
    state.db.web_profiles.update_one({"_id": me}, {"$set": {"surname": "Updated"}})
    assert c.patch(f"/api/physical/{row['_id']}", json=approval(c)).status_code == 200
    assert state.db.physical_cards.find_one()["details"]["surname"] == "Updated"
    assert not state.db.web_card_orders.find_one()


@pytest.mark.parametrize("status", ["issued", "active", "revoked", "rejected"])
def test_terminal_or_issued_card_cannot_refresh(application, status):
    c, state, *_ = application
    row = submit(application)
    state.db.physical_cards.update_one(
        {"_id": row["_id"]},
        {
            "$set": {
                "status": status,
                "uid": "0412345678ABCD",
                "key_ref": "synthetic-reference",
            }
        },
    )
    before = state.db.physical_cards.find_one()
    assert c.patch(f"/api/physical/{row['_id']}", json=approval(c)).status_code == 409
    assert state.db.physical_cards.find_one() == before


@pytest.mark.parametrize("blocked", ["deadline", "printed", "delivered", "printed_at"])
def test_refresh_locks_after_deadline_or_printing(application, blocked):
    c, state, me, *_ = application
    row = submit(application)
    deadline = now() + timedelta(hours=1)
    if blocked == "deadline":
        deadline = now() - timedelta(seconds=1)
    state.db.web_issuance_series.insert_one(
        {"_id": "synthetic-series", "details_deadline": deadline}
    )
    order = {
        "_id": "synthetic-order",
        "application_id": str(row["_id"]),
        "series_id": "synthetic-series",
        "status": "bought",
    }
    if blocked in ("printed", "delivered"):
        order["status"] = blocked
    if blocked == "printed_at":
        order["printed_at"] = now()
    state.db.web_card_orders.insert_one(order)
    assert c.patch(f"/api/physical/{row['_id']}", json=approval(c)).status_code == 409
    assert state.db.physical_cards.find_one() == row


def test_refresh_is_owner_only_and_requires_current_review(application):
    c, state, me, other, _ = application
    row = submit(application)
    payload = approval(c)
    state.db.web_profiles.update_one({"_id": me}, {"$set": {"name": "Changed"}})
    path = f"/api/physical/{row['_id']}"
    assert c.patch(path, json=payload).status_code == 409
    state.db.physical_cards.update_one(
        {"_id": row["_id"]}, {"$set": {"subject": other}}
    )
    assert c.patch(path, json=approval(c)).status_code == 404


def test_legacy_selection_is_read_only_and_preserves_any_payment_or_key_proof(
    application,
):
    _, state, me, *_ = application
    db = state.db
    db.web_counters.insert_one({"_id": "physical:TAS", "value": 900})
    serial = count(1)

    def legacy(**extra):
        number = next(serial)
        return db.physical_cards.insert_one(
            {
                "subject": me,
                "status": "production",
                "document": f"CTAS {number:06d}",
                "details": {"document": f"STAS{number:06d}", "photo": "private"},
                **extra,
            }
        ).inserted_id

    eligible = legacy()
    for field in (
        "uid",
        "key_ref",
        "settled_at",
        "paid_at",
        "paid_application",
        "payment_id",
        "settlement_id",
        "order_id",
    ):
        proof = (
            "04" + uuid4().hex[:12] if field == "uid" else f"synthetic-proof-{field}"
        )
        legacy(**{field: proof})
    associated = legacy()
    db.web_card_orders.insert_one(
        {"application_id": str(associated), "payment_status": "paid"}
    )
    legacy(status="active")
    before = list(db.physical_cards.find())
    assert legacy_unpaid_numbers(db) == [
        {"id": str(eligible), "unset": ["document", "details.document"]}
    ]
    assert list(db.physical_cards.find()) == before
    assert db.web_counters.find_one()["value"] == 900


def test_explicit_legacy_cleanup_unsets_only_safe_number_fields(application):
    _, state, me, *_ = application
    db = state.db
    db.web_counters.insert_one({"_id": "physical:TAS", "value": 900})
    safe = db.physical_cards.insert_one(
        {
            "subject": me,
            "status": "production",
            "document": "CTAS 000900",
            "details": {"name": "Ada", "photo": "private", "document": "STAS000900"},
        }
    ).inserted_id
    unsafe = db.physical_cards.insert_one(
        {
            "subject": me,
            "status": "production",
            "document": "CTAS 000899",
            "uid": "0412345678ABCD",
            "key_ref": "synthetic-reference",
            "details": {"name": "Ada", "photo": "private", "document": "STAS000899"},
        }
    ).inserted_id
    linked = db.physical_cards.insert_one(
        {
            "subject": me,
            "status": "production",
            "document": "CTAS 000898",
            "details": {"photo": "private"},
        }
    ).inserted_id
    db.web_card_orders.insert_one(
        {"application_id": str(linked), "payment_status": "paid"}
    )
    unsafe_before = db.physical_cards.find_one({"_id": unsafe})
    linked_before = db.physical_cards.find_one({"_id": linked})
    ids = [str(safe), str(unsafe), str(linked)]
    assert unset_legacy_numbers(db, ids) == 1
    assert db.physical_cards.find_one({"_id": safe})["document"] == "CTAS 000900"
    assert unset_legacy_numbers(db, ids, dry_run=False) == 1
    assert db.physical_cards.find_one({"_id": safe}) == {
        "_id": safe,
        "subject": me,
        "status": "production",
        "details": {"name": "Ada", "photo": "private"},
    }
    assert db.physical_cards.find_one({"_id": unsafe}) == unsafe_before
    assert db.physical_cards.find_one({"_id": linked}) == linked_before
    assert db.web_counters.find_one()["value"] == 900
    assert unset_legacy_numbers(db, ids, dry_run=False) == 0


def test_a_cancelled_order_does_not_hold_the_application(application):
    c, state, me, _, _ = application
    row = submit(application)
    key = str(row["_id"])
    past = now() - timedelta(days=1)
    state.db.web_issuance_series.insert_one({"_id": "s", "details_deadline": past})
    state.db.web_card_orders.insert_one(
        {
            "_id": "old",
            "owner": me,
            "application_id": key,
            "series_id": "s",
            "status": "cancelled",
            "payment_status": "pending",
        }
    )
    # The deadline of a cancelled series order no longer freezes the details.
    assert c.patch("/api/physical/" + key, json=approval(c)).status_code == 200
    state.settings.global_admin_ids = str(me)
    state.db.web_card_orders.insert_one(
        {
            "_id": "new",
            "owner": me,
            "application_id": key,
            "status": "delivered",
            "payment_status": "paid",
        }
    )
    state.db.physical_cards.update_one(
        {"_id": row["_id"]}, {"$set": {"status": "production", "key_ref": "x"}}
    )
    issued = c.post("/api/physical/" + key, json={"action": "issue"})
    assert issued.status_code == 200, issued.text
