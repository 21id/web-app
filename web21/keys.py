"""Derive Telegram verification keys offline without giving the API bot access."""

import hashlib
import hmac
import os
from getpass import getpass


def derive(bot_token: bytes):
    # Telegram specifies these exact derivations for two different protocols.
    return hmac.digest(b"WebAppData", bot_token, "sha256"), hashlib.sha256(
        bot_token
    ).digest()


if __name__ == "__main__":
    token = getpass("Telegram bot token: ")
    mini, widget = derive(token.encode())
    with open(
        ".telegram.env", "x", opener=lambda path, flags: os.open(path, flags, 0o600)
    ) as output:
        output.write(
            f"MINI_KEY={mini.hex()}\nWIDGET_KEY={widget.hex()}\n"
            f"TELEGRAM_BOT_ID={int(token.partition(':')[0])}\n"
        )
