"""Synchronous adapter for the Rahmat static-store payment protocol."""

from datetime import UTC, datetime
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx


class MulticardError(RuntimeError):
    """An upstream operation could not be safely confirmed."""


class Multicard:
    BASE = "https://mesh.multicard.uz/tips/payment/agr"
    CHECKOUT_HOSTS = {"www.apelsin.uz", "checkout.paycom.uz"}

    def __init__(self, store_uuid: str, store_id: int, http: httpx.Client):
        self._uuid(store_uuid)
        if type(store_id) is not int or store_id <= 0:
            raise ValueError("Invalid store ID")
        self.store_uuid = store_uuid
        self.store_id = store_id
        self.http = http

    @staticmethod
    def _uuid(value):
        try:
            valid = isinstance(value, str) and str(UUID(value)) == value
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("Invalid payment UUID")

    @staticmethod
    def _inputs(amount, method):
        if type(amount) is not int or amount <= 0:
            raise ValueError("Amount must be positive integer tiyin")
        if method not in ("uzum", "payme"):
            raise ValueError("Unsupported payment method")

    def _request(self, method, url, **kwargs):
        try:
            response = self.http.request(
                method,
                url,
                headers={"Accept": "application/json"},
                follow_redirects=False,
                timeout=8,
                **kwargs,
            )
            response.raise_for_status()
            result = response.json()
        except httpx.HTTPError, ValueError:
            raise MulticardError("Payment provider response unavailable") from None
        if (
            not isinstance(result, dict)
            or result.get("success") is not True
            or not isinstance(result.get("data"), dict)
        ):
            raise MulticardError("Payment provider did not confirm operation")
        return result["data"]

    def _verify(self, data, uuid, amount, method):
        store = data.get("store")
        if (
            data.get("uuid") != uuid
            or not isinstance(store, dict)
            or store.get("uuid") != self.store_uuid
            or type(store.get("id")) is not int
            or store["id"] != self.store_id
            or type(data.get("store_id")) is not int
            or data["store_id"] != self.store_id
            or data.get("ps") != method
            or type(data.get("payment_amount")) is not int
            or data["payment_amount"] != amount
        ):
            raise MulticardError("Payment provider returned mismatched payment")
        status = data.get("status")
        if not isinstance(status, str) or not status.strip():
            raise MulticardError("Payment provider returned invalid status")
        return status

    @staticmethod
    def _payment_time(value):
        if (
            not isinstance(value, str)
            or len(value) < 16
            or value[10] not in ("T", " ")
            or value[13] != ":"
        ):
            raise MulticardError("Payment provider returned invalid payment time")
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=ZoneInfo("Asia/Tashkent"))
            return parsed.astimezone(UTC)
        except ValueError, OverflowError:
            raise MulticardError(
                "Payment provider returned invalid payment time"
            ) from None

    def _checkout(self, value):
        if not isinstance(value, str) or any(
            ord(c) <= 32 or ord(c) == 127 or c == "\\" for c in value
        ):
            raise MulticardError("Payment provider returned invalid checkout URL")
        try:
            parsed = urlsplit(value)
            valid = (
                parsed.scheme == "https"
                and parsed.hostname in self.CHECKOUT_HOSTS
                and parsed.port in (None, 443)
                and not parsed.username
                and not parsed.password
            )
        except ValueError:
            valid = False
        if not valid:
            raise MulticardError("Payment provider returned invalid checkout URL")
        return value

    def create(self, amount: int, method: str, ofd: list[dict]) -> dict:
        self._inputs(amount, method)
        if not isinstance(ofd, list) or len(ofd) != 1:
            raise ValueError("Exactly one receipt item required")
        item = ofd[0]
        if (
            not isinstance(item, dict)
            or type(item.get("price")) is not int
            or type(item.get("qty")) is not int
            or item["qty"] != 1
            or item["price"] != amount
        ):
            raise ValueError("Receipt price differs from payment amount")
        data = self._request(
            "POST",
            self.BASE,
            json={
                "store_id": self.store_uuid,
                "amount": amount,
                "payment_system": method,
                "ofd": ofd,
            },
        )
        uuid = data.get("uuid")
        try:
            self._uuid(uuid)
        except ValueError:
            raise MulticardError("Payment provider returned invalid UUID") from None
        if self._verify(data, uuid, amount, method) != "draft":
            raise MulticardError("Payment provider returned unexpected initial status")
        return {"uuid": uuid, "checkout_url": self._checkout(data.get("checkout_url"))}

    def status(self, uuid: str, amount: int, method: str) -> dict:
        self._uuid(uuid)
        self._inputs(amount, method)
        data = self._request("GET", f"{self.BASE}/{uuid}")
        status = self._verify(data, uuid, amount, method)
        result = {
            "status": status,
            "receipt_url": (
                f"https://checkout.multicard.uz/check/{uuid}"
                if status == "success"
                else None
            ),
        }
        if status == "success":
            result["payment_time"] = self._payment_time(data.get("payment_time"))
        return result
