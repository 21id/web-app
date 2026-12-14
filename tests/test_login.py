import hashlib
import hmac
import time
from urllib.parse import urlencode

import pytest
from fastapi import HTTPException

from web21.keys import derive
from web21.security import Login, verify

TOKEN = "example" * 8


def signed(mini=False, stamp=None):
    data = {"auth_date": stamp or int(time.time())}
    if mini:
        data["user"] = '{"id":123}'
        key = hmac.digest(b"WebAppData", TOKEN.encode(), "sha256")
    else:
        data["id"] = 123
        key = hashlib.sha256(TOKEN.encode()).digest()
    message = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    data["hash"] = hmac.digest(key, message.encode(), "sha256").hex()
    return {"init_data": urlencode(data)} if mini else {"telegram": data}


@pytest.mark.parametrize("mini", [True, False])
def test_telegram(mini):
    payload = Login(**signed(mini))
    assert verify(payload, *derive(TOKEN.encode()))[0] == 123
    with pytest.raises(HTTPException):
        verify(payload, *derive((TOKEN + "x").encode()))
    with pytest.raises(HTTPException):
        verify(Login(**signed(mini, 1)), *derive(TOKEN.encode()))
