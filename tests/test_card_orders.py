"""Ordering a physical card from one link, its photo review and the print batch."""

import csv
import io
import os
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from botocore.exceptions import ClientError
from fastapi import HTTPException
from PIL import Image
from pymongo import MongoClient

from web21 import cards, issuance
from web21.photos import card_photo
from web21.sessions import now

from .test_management import client as client
from .test_management import portal as portal

BASE = "/api/admin/issuance"
PRICE = 6500000


def picture(width=900, height=1200, color="navy"):
    data = io.BytesIO()
    Image.new("RGB", (width, height), color).save(data, "PNG")
    return data.getvalue()


@pytest.fixture
def desk(portal, monkeypatch):
    """The signed-in student `me` on the real app, with fake storage and payments."""
    c, state, me, other = portal
    files = {}
    store = Mock()
    store.put_object.side_effect = lambda **kw: files.update({kw["Key"]: kw["Body"]})

    def get_object(**kw):
        if kw["Key"] not in files:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return {"Body": io.BytesIO(files[kw["Key"]])}

    store.get_object.side_effect = get_object
    store.delete_object.side_effect = lambda **kw: files.pop(kw["Key"], None)
    store.generate_presigned_url.side_effect = lambda _, Params, ExpiresIn: (
        "https://files.test/" + Params["Key"]
    )
    monkeypatch.setattr(state, "s3", store, raising=False)
    state.settings.s3_bucket = "bucket"
    state.settings.portal_origin = "https://portal.test"
    pay = Mock()
    pay.create.side_effect = lambda *a: {
        "uuid": str(uuid4()),
        "checkout_url": "https://www.apelsin.uz/x",
    }
    pay.status.return_value = {"status": "draft", "receipt_url": None}
    monkeypatch.setattr(state, "multicard", pay, raising=False)
    ofd = {"name": "Card", "mxik": "1", "package_code": "1"}
    monkeypatch.setattr(state, "issuance_ofd", ofd, raising=False)
    monkeypatch.setattr(issuance, "transaction", lambda db, operation: operation(None))
    monkeypatch.setattr(issuance, "prepare_paid_keys", lambda state, row: None)
    state.db.web_campuses.insert_one({"_id": "TAS", "code": "TAS", "number": 1})
    state.db.user.update_one(
        {"_id": me},
        {
            "$set": {
                "name": "Ada",
                "surname": "L",
                "campus": {"short_name": "TAS"},
                "wave_name": "24_03",
            }
        },
    )
    state.db.web_waves.insert_one({"campus": "TAS", "wave": "24_03", "number": 3})
    d = SimpleNamespace(c=c, state=state, db=state.db, me=me, other=other, files=files)
    d.pay = pay
    d.series = series(d)
    return d


def admin(d, on=True):
    d.state.settings.global_admin_ids = str(d.me) if on else ""


def series(d, opened=True, **changes):
    admin(d)
    body = dict(
        name="Spring",
        limit=2,
        price_tiyin=PRICE,
        pickup_campuses=["TAS"],
        details_deadline=(now() + timedelta(days=2)).isoformat(),
        offer_url="https://docs.test/offers/v1/offer.pdf",
        offer_version="v1",
    )
    made = d.c.post(BASE + "/series", json={**body, **changes})
    assert made.status_code == 200, made.text
    key = made.json()["id"]
    if opened:
        assert d.c.post(f"{BASE}/series/{key}/open").status_code == 200
    admin(d, False)
    return key


def upload(d, data=None):
    return d.c.put(
        "/api/issuance/photo", files={"file": ("a.png", data or picture(), "image/png")}
    )


def order(d, **changes):
    body = dict(
        series_id=d.series,
        pickup_campus="TAS",
        offer_version="v1",
        details_version=d.c.get("/api/issuance/card").json()["version"],
        agree_offer=True,
        agree_print=True,
    )
    return d.c.post("/api/issuance/orders", json={**body, **changes})


def bought(d):
    """A paid order with a photo that waits for review."""
    assert upload(d).status_code == 200
    made = order(d).json()
    d.pay.status.return_value = {"status": "success", "receipt_url": None}
    paid = d.c.post(f"/api/issuance/orders/{made['id']}/refresh").json()
    assert paid["status"] == "paid"
    return paid


def shown(d, key):
    return d.c.get(f"/api/issuance/orders/{key}").json()


def steps(view):
    return {s["step"]: s["state"] for s in view["timeline"]}


def review(d, key, decision, reason=""):
    admin(d)
    row = managed(d)[key]
    body = {"decision": decision, "revision": row["revision"], "reason": reason}
    answer = d.c.post(f"{BASE}/orders/{key}/photo", json=body)
    admin(d, False)
    return answer


def managed(d):
    rows = d.c.get(f"{BASE}/orders", params={"series_id": d.series}).json()
    return {row["id"]: row for row in rows}


def pass_deadline(d):
    past = now() - timedelta(minutes=1)
    d.db.web_issuance_series.update_many({}, {"$set": {"details_deadline": past}})


# The link


def test_the_link_shows_the_series_before_sign_in(desk):
    desk.c.cookies.clear()
    path = "/api/issuance/series/" + desk.series
    view = desk.c.get(path).json()
    assert (view["state"], view["left"], view["price_tiyin"]) == ("open", 2, PRICE)
    assert view["offer_url"].endswith("/v1/offer.pdf")
    assert not {"reserved", "paid", "counts", "link", "audience"} & set(view)
    change = desk.db.web_issuance_series.update_one
    change({}, {"$set": {"reserved": 1, "paid": 1}})
    full = desk.c.get(path).json()
    assert (full["state"], full["left"]) == ("full", 0)
    pass_deadline(desk)
    assert desk.c.get(path).json()["state"] == "closed"
    assert desk.c.get("/api/issuance/series/none").json()["code"] == "series_not_found"


def test_a_series_opens_and_closes_without_a_message(desk):
    key = series(desk, opened=False)
    path = "/api/issuance/series/" + key
    assert desk.c.get(path).status_code == 404
    upload(desk)
    assert order(desk, series_id=key).json()["code"] == "series_not_found"
    assert desk.c.post(f"{BASE}/series/{key}/open").status_code == 403
    admin(desk)
    opened = desk.c.post(f"{BASE}/series/{key}/open").json()
    assert opened["state"] == "open"
    assert opened["link"] == "https://portal.test/physical?series=" + key
    assert desk.db.web_delivery_outbox.count_documents({}) == 0
    assert desk.c.get(path).json()["state"] == "open"
    assert key in [row["id"] for row in desk.c.get("/api/issuance/series").json()]
    assert desk.c.post(f"{BASE}/series/{key}/close").json()["state"] == "closed"
    assert key not in [row["id"] for row in desk.c.get("/api/issuance/series").json()]
    assert order(desk, series_id=key).json()["code"] == "series_closed"
    assert desk.c.post(f"{BASE}/series/{key}/announce").status_code == 409


def test_the_audience_is_known_before_anybody_is_messaged(desk):
    db = desk.db
    db.user.insert_many(
        [
            {"nickname": "nophone", "is_verified": True},
            {"nickname": "new", "is_verified": False, "telegram_id": 5},
        ]
    )
    key = series(desk, opened=False)
    path = f"{BASE}/series/{key}"
    assert desk.c.get(path + "/audience").status_code == 403
    admin(desk)
    assert desk.c.get(BASE + "/series/none/audience").status_code == 404
    assert desk.c.get(path + "/audience").json() == {"count": 2}
    db.user.update_one({"_id": desk.other}, {"$set": {"is_verified": False}})
    refused = desk.c.post(path + "/announce", json={"expected": 2})
    assert (refused.status_code, refused.json()["code"], refused.json()["count"]) == (
        409,
        "audience_changed",
        1,
    )
    assert db.web_delivery_outbox.count_documents({}) == 0
    assert desk.c.get(path + "/audience").json() == {"count": 1}
    sent = desk.c.post(path + "/announce", json={"expected": 1})
    assert sent.json() == {"queued": 1}
    assert desk.c.post(path + "/announce", json={"expected": 9}).json() == {"queued": 0}
    applicants = series(desk, opened=False, audience="submitted")
    admin(desk)
    counted = desk.c.get(f"{BASE}/series/{applicants}/audience")
    assert counted.json() == {"count": 0}


# The photo


@pytest.mark.parametrize(
    "size,code",
    [
        ((40, 40), "photo_too_small"),
        ((599, 799), "photo_too_small"),
        ((1200, 900), "photo_wrong_shape"),
        ((1000, 1000), "photo_wrong_shape"),
    ],
)
def test_a_photo_that_cannot_be_printed_is_refused(desk, size, code):
    answer = upload(desk, picture(*size))
    assert (answer.status_code, answer.json()["code"]) == (422, code)
    assert not desk.files
    assert order(desk).json()["code"] == "photo_required"


def test_the_smallest_allowed_photo_keeps_its_size():
    with Image.open(io.BytesIO(card_photo(picture(600, 800)))) as image:
        assert image.size == (600, 800)


def test_the_card_photo_is_not_the_profile_photo(desk):
    desk.db.web_profiles.update_one(
        {"_id": desk.me}, {"$set": {"photo": "profiles/me.jpg"}}, upsert=True
    )
    before = desk.c.get("/api/issuance/card").json()
    assert before["missing"] == ["photo"] and before["photo_url"] is None
    after = upload(desk).json()
    assert after["missing"] == [] and after["version"] != before["version"]
    assert (after["name"], after["photo_rules"]["min_width"]) == ("Ada", 600)
    assert desk.db.web_profiles.find_one({"_id": desk.me})["photo"] == "profiles/me.jpg"
    first = list(desk.files)
    upload(desk)
    assert len(desk.files) == 1 and list(desk.files) != first


# The order


def test_one_request_applies_reserves_and_opens_the_payment(desk):
    upload(desk)
    made = order(desk)
    assert made.status_code == 200, made.text
    view = made.json()
    assert (view["status"], view["photo_status"]) == ("reserved", "pending")
    assert view["checkout_url"] and view["series_name"] == "Spring"
    assert view["card"]["name"] == "Ada" and view["card"]["document"] is None
    assert steps(view) == {
        "ordered": "done",
        "paid": "current",
        "photo": "todo",
        "printed": "todo",
        "handed_over": "todo",
    }
    row = desk.db.web_card_orders.find_one()
    assert (row["offer_url"], row["offer_version"], row["agreed_by"]) == (
        "https://docs.test/offers/v1/offer.pdf",
        "v1",
        desk.me,
    )
    assert abs(row["agreed_at"] - now()) < timedelta(minutes=1)
    card = desk.db.physical_cards.find_one()
    assert card["issuance_order_id"] == view["id"] and card["approved_details_at"]
    # Sending it again opens the same order and payment.
    assert order(desk).json()["id"] == view["id"]
    assert desk.pay.create.call_count == 1
    assert desk.db.web_issuance_series.find_one()["reserved"] == 1


@pytest.mark.parametrize(
    "changes,status,code",
    [
        ({"offer_version": "v0"}, 409, "offer_changed"),
        ({"details_version": "old"}, 409, "details_changed"),
        ({"pickup_campus": "SAM"}, 422, "pickup_not_available"),
        ({"series_id": "none"}, 404, "series_not_found"),
        ({"agree_offer": False}, 422, None),
        ({"agree_print": False}, 422, None),
    ],
)
def test_a_refused_order_leaves_nothing_behind(desk, changes, status, code):
    upload(desk)
    before = set(desk.files)
    answer = order(desk, **changes)
    assert answer.status_code == status and answer.json().get("code") == code
    assert set(desk.files) == before
    for name in ("web_card_orders", "physical_cards"):
        assert desk.db[name].count_documents({}) == 0
    assert desk.db.web_issuance_series.find_one()["reserved"] == 0
    desk.pay.create.assert_not_called()


def test_a_full_series_and_a_second_card_are_explained(desk):
    upload(desk)
    desk.db.web_issuance_series.update_one({}, {"$set": {"reserved": 2}})
    assert order(desk).json()["code"] == "series_full"
    desk.db.web_issuance_series.update_one({}, {"$set": {"reserved": 0}})
    first = order(desk).json()
    second = series(desk)
    other = order(desk, series_id=second)
    assert other.json()["code"] == "order_exists"
    assert other.json()["order_id"] == first["id"]
    desk.db.web_card_orders.update_one({}, {"$set": {"status": "delivered"}})
    desk.db.physical_cards.update_one({}, {"$set": {"status": "active"}})
    assert order(desk, series_id=second).json()["code"] == "card_exists"


def test_after_a_cancel_the_same_application_orders_again(desk):
    upload(desk)
    first = order(desk).json()
    done = desk.c.post(f"/api/issuance/orders/{first['id']}/cancel").json()
    assert steps(done) == {"ordered": "done", "cancelled": "done"}
    assert done["can_change_details"] is False
    second = order(desk).json()
    assert second["id"] != first["id"]
    assert second["application_id"] == first["application_id"]
    assert desk.db.web_issuance_series.find_one()["reserved"] == 1


def test_a_late_payment_still_asks_for_a_refund(desk):
    upload(desk)
    made = order(desk).json()
    desk.c.post(f"/api/issuance/orders/{made['id']}/cancel")
    desk.pay.status.return_value = {"status": "success", "receipt_url": None}
    issuance.reconcile_pending(desk.state)
    view = shown(desk, made["id"])
    assert (view["status"], view["needs_refund"]) == ("cancelled", True)
    admin(desk)
    listed = desk.c.get(BASE + "/series").json()[0]
    assert listed["counts"]["needs_refund"] == 1


def test_starting_many_orders_a_day_is_limited(desk):
    upload(desk)
    keys = set()
    for _ in range(issuance.DAILY_ORDERS):
        made = order(desk)
        assert made.status_code == 200, made.text
        # Asking again reuses the unpaid order and its payment.
        assert order(desk).json()["id"] == made.json()["id"]
        keys.add(made.json()["id"])
        desk.c.post(f"/api/issuance/orders/{made.json()['id']}/cancel")
    assert desk.pay.create.call_count == len(keys) == issuance.DAILY_ORDERS
    refused = order(desk)
    assert (refused.status_code, refused.json()["code"]) == (429, "order_limit")
    assert 86000 < refused.json()["retry_after"] <= 86400
    assert refused.headers["Retry-After"] == str(refused.json()["retry_after"])
    assert desk.pay.create.call_count == issuance.DAILY_ORDERS
    first = desk.db.web_card_orders.find_one(sort=[("created_at", 1)])
    desk.db.web_card_orders.update_one(
        {"_id": first["_id"]}, {"$set": {"created_at": now() - timedelta(days=1)}}
    )
    assert order(desk).status_code == 200


# The review


def test_a_rejected_photo_keeps_the_order_and_can_be_replaced_late(desk):
    paid = bought(desk)
    assert steps(paid)["photo"] == "current"
    assert review(desk, paid["id"], "reject").status_code == 422  # say why
    assert review(desk, paid["id"], "reject", "Face not visible").status_code == 200
    view = shown(desk, paid["id"])
    assert (view["status"], view["payment_status"]) == ("paid", "paid")
    assert (view["photo_status"], view["photo_reason"]) == (
        "rejected",
        "Face not visible",
    )
    assert steps(view)["photo"] == "problem"
    # The bot words it in the student's language and reads the reason from the order.
    told = desk.db.web_delivery_outbox.find_one({"kind": "card_order"})
    assert (told["subject"], told["order_id"], told["event"], told["status"]) == (
        desk.me,
        paid["id"],
        "photo_rejected",
        "pending",
    )
    assert "Face not visible" not in str(told)

    pass_deadline(desk)
    assert shown(desk, paid["id"])["can_change_details"] is True
    upload(desk, picture(color="green"))
    replace(desk, paid)
    view = shown(desk, paid["id"])
    assert (view["photo_status"], view["photo_reason"]) == ("pending", None)
    assert view["can_change_details"] is False


def replace(d, view, status=200):
    version = d.c.get("/api/issuance/card").json()["version"]
    body = {"approve": True, "version": version, "card_type": "21ID Original"}
    path = "/api/physical/" + view["application_id"]
    assert d.c.patch(path, json=body).status_code == status


def test_a_photo_changed_after_approval_is_reviewed_again(desk):
    paid = bought(desk)
    assert review(desk, paid["id"], "approve").status_code == 200
    assert steps(shown(desk, paid["id"]))["printed"] == "current"
    admin(desk)
    seen = managed(desk)[paid["id"]]["revision"]
    upload(desk, picture(color="green"))
    replace(desk, paid)
    stale = desk.c.post(
        f"{BASE}/orders/{paid['id']}/photo",
        json={"decision": "approve", "revision": seen},
    )
    assert (stale.status_code, stale.json()["code"]) == (409, "revision_changed")
    assert shown(desk, paid["id"])["photo_status"] == "pending"


def test_an_unpaid_order_has_no_photo_review(desk):
    upload(desk)
    made = order(desk).json()
    answer = review(desk, made["id"], "approve")
    assert (answer.status_code, answer.json()["code"]) == (409, "action_unavailable")


# Printing and handing over


def ready(d, key, uid="04112233445566"):
    """What the vault and the chip reader do before a card is printed."""
    d.db.web_card_orders.update_one(
        {"_id": key}, {"$set": {"pending_uid": uid, "bound_uid": uid}}
    )
    d.db.physical_cards.update_one({}, {"$set": {"key_ref": "vault"}})


def bulk(d, ids, status):
    body = {"order_ids": ids, "status": status}
    return d.c.post(BASE + "/orders/bulk", json=body).json()["results"]


def test_only_an_approved_photo_is_printed(desk):
    paid = bought(desk)
    key = paid["id"]
    pass_deadline(desk)
    admin(desk)
    assert [r["ok"] for r in bulk(desk, [key], "bought")] == [True]
    ready(desk, key)
    assert bulk(desk, [key], "printed")[0]["code"] == "photo_not_approved"
    review(desk, key, "approve")
    admin(desk)
    results = bulk(desk, [key, "unknown"], "printed")
    assert [(r["id"], r["ok"]) for r in results] == [(key, True), ("unknown", False)]
    told = desk.db.web_delivery_outbox.find_one({"_id": "printed:" + key})
    assert (told["kind"], told["event"], told["order_id"]) == (
        "card_order",
        "printed",
        key,
    )
    assert bulk(desk, [key], "delivered")[0]["ok"] is True
    assert bulk(desk, [key], "delivered")[0]["ok"] is False
    assert set(steps(shown(desk, key)).values()) == {"done"}
    admin(desk, False)
    body = {"order_ids": [key], "status": "delivered"}
    assert desk.c.post(BASE + "/orders/bulk", json=body).status_code == 403


def export(d, **params):
    return d.c.post(f"{BASE}/series/{d.series}/print-export", params=params)


def test_the_print_export_holds_only_frozen_approved_cards(desk):
    paid = bought(desk)
    assert export(desk).status_code == 403
    admin(desk)
    assert export(desk).json()["code"] == "details_still_open"
    pass_deadline(desk)
    empty = zipfile.ZipFile(io.BytesIO(export(desk).content))
    assert empty.namelist() == ["cards.csv"]
    desk.db.user.update_one({"_id": desk.me}, {"$set": {"nickname": "ada"}})
    desk.db.physical_cards.update_one({}, {"$set": {"details.name": "=1+1"}})
    review(desk, paid["id"], "approve")
    admin(desk)
    answer = export(desk)
    assert answer.headers["content-type"] == "application/zip"
    assert "X-Next-After" not in answer.headers
    pack = zipfile.ZipFile(io.BytesIO(answer.content))
    rows = list(csv.DictReader(io.StringIO(pack.read("cards.csv").decode("utf-8-sig"))))
    assert len(rows) == 1 and rows[0]["order_id"] == paid["id"]
    assert rows[0]["name"] == "'=1+1"  # a spreadsheet must not run it
    assert rows[0]["photo"] == f"photos/{rows[0]['document'].replace(' ', '-')}.jpg"
    assert pack.read(rows[0]["photo"])[:2] == b"\xff\xd8"
    entries = desk.db.admin_audit.find({"action": "issuance.export"})
    assert [entry["count"] for entry in entries] == [0, 1]
    # Without a recent sign-in nobody gets the photos.
    desk.db.web_devices.update_many({}, {"$unset": {"face_reauth": ""}})
    assert export(desk).status_code in (403, 428)


def test_a_long_export_continues_where_it_stopped(desk, monkeypatch):
    monkeypatch.setattr(issuance, "EXPORT_SIZE", 1)
    paid = bought(desk)
    review(desk, paid["id"], "approve")
    row = desk.db.web_card_orders.find_one()
    clone = {**row, "_id": "zz", "payment_id": "other"}
    for unique in ("active_key", "owner_series", "paid_application"):
        clone.pop(unique, None)
    desk.db.web_card_orders.insert_one(clone)
    pass_deadline(desk)
    admin(desk)
    first = export(desk)
    assert first.headers["X-Next-After"] == paid["id"]
    second = export(desk, after=paid["id"])
    assert "X-Next-After" not in second.headers
    assert b"zz" in zipfile.ZipFile(io.BytesIO(second.content)).read("cards.csv")


def unnumber(d):
    """The student has no digital card and their wave has no number."""
    d.db.web_cards.delete_many({})
    d.db.web_waves.delete_many({})


def test_no_payment_is_opened_for_a_card_without_a_personal_number(desk):
    unnumber(desk)
    upload(desk)
    answer = order(desk)
    assert (answer.status_code, answer.json()["code"]) == (409, "card_not_configured")
    assert desk.db.web_card_orders.count_documents({}) == 0
    assert desk.db.physical_cards.count_documents({}) == 0
    desk.pay.create.assert_not_called()


def test_a_card_without_a_personal_number_is_not_printed(desk):
    paid = bought(desk)
    review(desk, paid["id"], "approve")
    unnumber(desk)
    pass_deadline(desk)
    admin(desk)
    bulk(desk, [paid["id"]], "bought")
    ready(desk, paid["id"])
    assert bulk(desk, [paid["id"]], "printed")[0]["code"] == "student_number_missing"
    refused = export(desk)
    assert refused.status_code == 409
    assert refused.json()["code"] == "student_number_missing"
    assert refused.json()["orders"] == [{"id": paid["id"], "nickname": "student"}]
    # Once the wave has its number, the export issues it and prints it.
    desk.db.web_waves.insert_one({"campus": "TAS", "wave": "24_03", "number": 3})
    pack = zipfile.ZipFile(io.BytesIO(export(desk).content))
    [row] = csv.DictReader(io.StringIO(pack.read("cards.csv").decode("utf-8-sig")))
    assert row["student_id"] == desk.db.web_cards.find_one()["student_id"] != ""


def test_a_missing_photo_stops_the_export_and_names_the_order(desk):
    paid = bought(desk)
    review(desk, paid["id"], "approve")
    pass_deadline(desk)
    del desk.files[desk.db.physical_cards.find_one()["details"]["photo"]]
    admin(desk)
    answer = export(desk)
    assert answer.status_code == 409
    assert answer.json()["code"] == "print_photo_missing"
    assert answer.json()["orders"] == [{"id": paid["id"], "nickname": "student"}]
    assert "student" in answer.json()["message"]
    assert desk.db.admin_audit.count_documents({"action": "issuance.export"}) == 0


def test_the_administrator_sees_who_ordered_and_how_far_it_is(desk):
    paid = bought(desk)
    admin(desk)
    row = managed(desk)[paid["id"]]
    assert row["student"] == {"id": str(desk.me), "nickname": "student"}
    assert row["card"]["photo_url"].startswith("https://files.test/profiles/print/")
    view = desk.c.get(BASE + "/series").json()[0]
    assert (view["left"], view["state"]) == (1, "open")
    assert view["counts"] == {
        "unpaid": 0,
        "photo_review": 1,
        "photo_rejected": 0,
        "to_print": 0,
        "printed": 0,
        "handed_over": 0,
        "cancelled": 0,
        "needs_refund": 0,
    }


@pytest.mark.skipif(
    not os.getenv("TEST_MONGO_URI"), reason="Requires a Mongo replica set"
)
@pytest.mark.parametrize("round_", range(4))
def test_parallel_orders_take_one_place_each(desk, monkeypatch, round_):
    monkeypatch.undo()
    with MongoClient(os.environ["TEST_MONGO_URI"], tz_aware=True) as mongo:
        db = mongo["card_orders_" + uuid4().hex]
        try:
            cards.indexes(db)
            row = desk.db.web_issuance_series.find_one()
            db.web_issuance_series.insert_one({**row, "limit": 1})
            db.web_campuses.insert_one({"_id": "TAS", "code": "TAS", "number": 1})
            people = [{"_id": u, "is_verified": True} for u in (desk.me, desk.other)]
            db.user.insert_many(people)
            for name in ("physical_cards", "web_card_orders"):
                if name not in db.list_collection_names():
                    db.create_collection(name)
            details = {"name": "A", "photo": "p"}
            choice = SimpleNamespace(
                series_id=desk.series,
                pickup_campus="TAS",
                offer_version="v1",
                method="uzum",
            )

            def take(uid):
                try:
                    return issuance.reserve_order(db, uid, choice, details)[0]["owner"]
                except HTTPException as error:
                    return error.detail["code"]

            with ThreadPoolExecutor(4) as pool:
                results = list(pool.map(take, [desk.me, desk.other] * 2))
            winner = db.web_card_orders.find_one()["owner"]
            assert db.web_card_orders.count_documents({}) == 1
            assert db.web_issuance_series.find_one()["reserved"] == 1
            assert db.physical_cards.count_documents({}) == 1
            loser = desk.other if winner == desk.me else desk.me
            assert loser not in results and results.count("series_full") == 2
        finally:
            mongo.drop_database(db.name)


# Orders without a review, and the export


def test_the_older_checkout_is_gone(desk):
    assert desk.c.post("/api/issuance/checkout", json={}).status_code == 404


def test_an_order_without_a_review_is_not_printed(desk):
    """Orders of the removed checkout carry no `photo_status`."""
    paid = bought(desk)
    key = paid["id"]
    desk.db.web_card_orders.update_one({"_id": key}, {"$unset": {"photo_status": ""}})
    pass_deadline(desk)
    view = shown(desk, key)
    assert view["photo_status"] == "pending" and steps(view)["photo"] == "current"
    admin(desk)
    listed = desk.c.get(BASE + "/series").json()[0]["counts"]
    assert (listed["photo_review"], listed["to_print"]) == (1, 0)
    assert rows(export(desk)) == []
    assert [r["ok"] for r in bulk(desk, [key], "bought")] == [True]
    ready(desk, key)
    assert bulk(desk, [key], "printed")[0]["code"] == "photo_not_approved"
    review(desk, key, "approve")
    admin(desk)
    assert [r["order_id"] for r in rows(export(desk))] == [key]
    assert bulk(desk, [key], "printed")[0]["ok"] is True


def test_a_legacy_document_number_survives_a_new_order(desk):
    desk.db.web_cards.insert_one({"_id": desk.me, "student_id": "01 003 001"})
    desk.db.physical_cards.insert_one(
        dict(
            subject=desk.me,
            open_subject=desk.me,
            status="approved",
            card_type="21ID Original",
            details={"name": "Ada", "document": "ATAS000123"},
        )
    )
    bought(desk)
    card = desk.db.physical_cards.find_one()
    assert card["document"] == card["details"]["document"] == "ATAS000123"
    assert desk.db.web_counters.count_documents({}) == 0


@pytest.mark.parametrize(
    "name",
    ["a;=1+1;", "a,=1+1", 'a;"=1+1"', "a; @x", "a\t-1", "a;\n+1", "=1+1"],
)
def test_names_never_become_formulas(desk, name):
    paid = bought(desk)
    review(desk, paid["id"], "approve")
    desk.db.physical_cards.update_one({}, {"$set": {"details.name": name}})
    pass_deadline(desk)
    admin(desk)
    response = export(desk)
    with zipfile.ZipFile(io.BytesIO(response.content)) as pack:
        text = pack.read("cards.csv").decode("utf-8-sig")
    # Excel in ru and uz splits on ";", in en on ",": neither may see a formula.
    for delimiter in (",", ";", "\t"):
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
            for value in row:
                assert not value.lstrip().startswith(("=", "+", "-", "@")), value


def rows(response):
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as pack:
        text = pack.read("cards.csv").decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text, newline="")))
