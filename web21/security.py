import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    init_data: str = Field(default="", max_length=16384)
    telegram: dict[str, str | int] | None = None


def verify(payload: Login, token: str) -> tuple[int, str]:
    """Validate signed fields before trusting Telegram identity or timestamp."""
    try:
        if payload.init_data and payload.telegram is None:
            pairs = parse_qsl(payload.init_data, strict_parsing=True, max_num_fields=40)
            fields = dict(pairs)
            if len(fields) != len(pairs):
                raise ValueError
            secret = hmac.digest(b"WebAppData", token.encode(), "sha256")
        elif payload.telegram and not payload.init_data:
            fields = {k: str(v) for k, v in payload.telegram.items()}
            if any(
                k
                not in {
                    "id",
                    "first_name",
                    "last_name",
                    "username",
                    "photo_url",
                    "auth_date",
                    "hash",
                }
                or "\n" in v
                for k, v in fields.items()
            ):
                raise ValueError
            secret = hashlib.sha256(token.encode()).digest()
        else:
            raise ValueError
        digest = fields.pop("hash")
        data = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
        expected = hmac.digest(secret, data.encode(), "sha256").hex()
        if (
            not hmac.compare_digest(digest, expected)
            or not -30 <= time.time() - int(fields["auth_date"]) <= 300
        ):
            raise ValueError
        identity = json.loads(fields["user"]) if payload.init_data else fields
        return int(identity["id"]), hashlib.sha256(expected.encode()).hexdigest()
    except KeyError, ValueError, TypeError, OverflowError:
        raise HTTPException(401, "Invalid or expired Telegram login") from None
