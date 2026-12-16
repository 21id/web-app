import json
from datetime import UTC, datetime

import httpx
import pytest

from web21.multicard import Multicard, MulticardError

STORE = "11111111-1111-4111-8111-111111111111"
PAYMENT = "22222222-2222-4222-8222-222222222222"
OFD = [
    {
        "name": "Sandbox item",
        "mxik": "10305008002000000",
        "package_code": "1817297",
        "price": 123450,
        "qty": 1,
    }
]


@pytest.fixture
def sandbox():
    data = {
        "uuid": PAYMENT,
        "store_id": 12345,
        "store": {"uuid": STORE, "id": 12345},
        "ps": "uzum",
        "payment_amount": 123450,
        "status": "draft",
        "checkout_url": "https://www.apelsin.uz/open-service?orderId=987654",
        "payment_time": None,
    }
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json={"success": True, "data": data})

    with httpx.Client(
        transport=httpx.MockTransport(handle), follow_redirects=True
    ) as http:
        yield Multicard(STORE, 12345, http), data, requests


def test_create_and_verify_success(sandbox):
    gateway, data, requests = sandbox
    assert gateway.create(123450, "uzum", OFD) == {
        "uuid": PAYMENT,
        "checkout_url": data["checkout_url"],
    }
    assert str(requests[0].url) == Multicard.BASE
    assert json.loads(requests[0].content) == {
        "store_id": STORE,
        "amount": 123450,
        "payment_system": "uzum",
        "ofd": OFD,
    }
    assert gateway.status(PAYMENT, 123450, "uzum") == {
        "status": "draft",
        "receipt_url": None,
    }
    data.update(
        status="success",
        payment_time="2026-12-16 09:04:52",
        receipt_url="https://evil.test",
    )
    assert gateway.status(PAYMENT, 123450, "uzum") == {
        "status": "success",
        "receipt_url": f"https://checkout.multicard.uz/check/{PAYMENT}",
        "payment_time": datetime(2026, 12, 16, 4, 4, 52, tzinfo=UTC),
    }
    assert requests[-1].method == "GET" and not requests[-1].content


@pytest.mark.parametrize(
    "field,value",
    [
        ("uuid", STORE),
        ("store_id", True),
        ("store_id", 9),
        ("store", {"id": 12345, "uuid": PAYMENT}),
        ("store", {"id": True, "uuid": STORE}),
        ("ps", "payme"),
        ("payment_amount", 123451),
        ("payment_amount", 123450.0),
        ("status", ""),
    ],
)
def test_reject_mismatched_status(sandbox, field, value):
    gateway, data, _ = sandbox
    data[field] = value
    with pytest.raises(MulticardError):
        gateway.status(PAYMENT, 123450, "uzum")


@pytest.mark.parametrize(
    "payment_time",
    [
        None,
        "",
        " ",
        True,
        123,
        "not-a-date",
        "2026-12-16",
        "2026-13-16 09:04:52",
        "2026-12-16T25:04:52",
    ],
)
def test_success_needs_payment_time(sandbox, payment_time):
    gateway, data, _ = sandbox
    data.update(status="success", payment_time=payment_time)
    with pytest.raises(MulticardError):
        gateway.status(PAYMENT, 123450, "uzum")


@pytest.mark.parametrize(
    "url",
    [
        "http://www.apelsin.uz/a",
        "https://www.apelsin.uz.evil.test/a",
        "https://user@www.apelsin.uz/a",
        "https://www.apelsin.uz:444/a",
        "https://www.apelsin.uz/\\evil",
        "https://www.apelsin.uz/\na",
        None,
    ],
)
def test_checkout_allowlist(sandbox, url):
    gateway, data, _ = sandbox
    data["checkout_url"] = url
    with pytest.raises(MulticardError):
        gateway.create(123450, "uzum", OFD)


@pytest.mark.parametrize(
    "payment_time",
    [
        "2026-12-16T09:04:52+05:00",
        "2026-12-16T04:04:52Z",
        "2026-12-16T01:04:52-03:00",
    ],
)
def test_success_normalizes_payment_time(sandbox, payment_time):
    gateway, data, _ = sandbox
    data.update(
        status="success", payment_time=payment_time, secret_provider_field="private"
    )
    assert gateway.status(PAYMENT, 123450, "uzum") == {
        "status": "success",
        "receipt_url": f"https://checkout.multicard.uz/check/{PAYMENT}",
        "payment_time": datetime(2026, 12, 16, 4, 4, 52, tzinfo=UTC),
    }


def test_success_rejects_missing_payment_time(sandbox):
    gateway, data, _ = sandbox
    data["status"] = "success"
    del data["payment_time"]
    with pytest.raises(MulticardError):
        gateway.status(PAYMENT, 123450, "uzum")


@pytest.mark.parametrize(
    "ofd",
    [
        [{**OFD[0], "price": 61725, "qty": 2}],
        [{**OFD[0], "price": 61725}, {**OFD[0], "price": 61725}],
        [{**OFD[0], "price": True}],
        [{**OFD[0], "qty": True}],
    ],
)
def test_checkout_requires_exact_single_price_line(sandbox, ofd):
    gateway, _, requests = sandbox
    with pytest.raises(ValueError):
        gateway.create(123450, "uzum", ofd)
    assert requests == []


def test_payme_checkout(sandbox):
    gateway, data, _ = sandbox
    data.update(ps="payme", checkout_url="https://checkout.paycom.uz/example")
    assert gateway.create(123450, "payme", OFD)["checkout_url"] == data["checkout_url"]


@pytest.mark.parametrize(
    "reply",
    [
        {"success": False, "data": {}},
        {"success": 1, "data": {}},
        {"success": True, "data": []},
        [],
    ],
)
def test_reject_unconfirmed_envelope(reply):
    with httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json=reply))
    ) as http:
        with pytest.raises(MulticardError):
            Multicard(STORE, 12345, http).status(PAYMENT, 123450, "uzum")


@pytest.mark.parametrize(
    "failure", ["timeout", "redirect", "invalid-json", "server-error"]
)
def test_no_retry_or_redirect_and_sanitized_errors(failure):
    requests = []

    def handle(request):
        requests.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout("secret upstream payload", request=request)
        if failure == "redirect":
            return httpx.Response(302, headers={"Location": "https://evil.test/secret"})
        if failure == "invalid-json":
            return httpx.Response(200, text="secret upstream payload")
        return httpx.Response(500, text="secret upstream payload")

    with httpx.Client(
        transport=httpx.MockTransport(handle), follow_redirects=True
    ) as http:
        with pytest.raises(MulticardError) as error:
            Multicard(STORE, 12345, http).create(123450, "uzum", OFD)
    assert len(requests) == 1
    assert "secret" not in str(error.value)


def test_local_validation_does_not_send(sandbox):
    gateway, _, requests = sandbox
    for amount, method, ofd in [
        (True, "uzum", OFD),
        (123450, "other", OFD),
        (123451, "uzum", OFD),
        (123450, "uzum", []),
    ]:
        with pytest.raises(ValueError):
            gateway.create(amount, method, ofd)
    with pytest.raises(ValueError):
        gateway.status("../other", 123450, "uzum")
    assert requests == []


def test_unknown_provider_status_is_not_paid(sandbox):
    gateway, data, _ = sandbox
    data["status"] = "unknown-terminal-state"
    assert gateway.status(PAYMENT, 123450, "uzum") == {
        "status": "unknown-terminal-state",
        "receipt_url": None,
    }
