"""Orders and series the card issuance refuses. Synthetic data only."""

from datetime import timedelta

from web21.multicard import MulticardError
from web21.sessions import now

from .test_issuance import buy, make_series
from .test_issuance import portal as portal

ADMIN = {"X-Synthetic-Admin": "yes"}


def test_unknown_series_and_orders_are_not_found(portal):
    c, state, *_ = portal
    for method, path in (
        ("post", "/api/admin/issuance/series/nope/open"),
        ("post", "/api/admin/issuance/series/nope/close"),
        ("get", "/api/admin/issuance/series/nope/audience"),
    ):
        assert c.request(method, path, headers=ADMIN).status_code == 404, path
    body = {"reason": "test reason"}
    assert (
        c.post(
            "/api/admin/card-orders/nope/cancel", json=body, headers=ADMIN
        ).status_code
        == 404
    )
    assert not state.db.admin_audit.count_documents({})


def test_a_series_cannot_start_with_a_passed_deadline(portal):
    c, state, *_ = portal
    body = {
        "name": "Late",
        "limit": 1,
        "price_tiyin": 1,
        "pickup_campuses": ["TAS"],
        "details_deadline": (now() - timedelta(days=1)).isoformat(),
        "offer_url": "https://app.21id.uz/offers/v1/offer.pdf",
        "offer_version": "v1",
    }
    response = c.post("/api/admin/issuance/series", json=body, headers=ADMIN)

    assert response.status_code == 422
    assert not state.db.web_issuance_series.count_documents({})


def test_checkout_without_method_or_receipt_setup_reserves_nothing(portal):
    c, state, actor, other, application, keys = portal
    series = make_series(c)
    state.issuance_payment_methods = ()

    assert buy(c, series).status_code == 422

    state.issuance_payment_methods = ("uzum",)
    state.issuance_ofd = None

    assert buy(c, series).status_code == 503
    assert not state.db.web_card_orders.count_documents({})
    state.multicard.create.assert_not_called()


def test_unverifiable_payment_changes_nothing(portal):
    c, state, actor, other, application, keys = portal
    series = make_series(c)
    order = buy(c, series).json()
    state.multicard.status.side_effect = MulticardError("provider away")

    response = c.post(f"/api/issuance/orders/{order['id']}/refresh")

    assert response.status_code == 503
    assert state.db.web_card_orders.find_one()["payment_status"] != "paid"
    assert state.db.web_issuance_series.find_one()["reserved"] == 1
    keys.prepare.assert_not_called()


def test_a_card_is_not_staged_before_it_is_bought(portal):
    c, state, actor, other, application, keys = portal
    series = make_series(c)
    order = buy(c, series).json()
    path = f"/api/admin/issuance/orders/{order['id']}/prepare"

    response = c.post(path, json={"uid": "04112233445566"}, headers=ADMIN)

    assert response.status_code == 409, response.text
    assert "pending_uid" not in state.db.web_card_orders.find_one()
    keys.bind.assert_not_called()
