"""Ed25519 launch tokens: signing, key rotation and verification."""

import base64
import hashlib
import json

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from fastapi import APIRouter, Request

from .developers import Problem

router = APIRouter()
TYPE = "21id-launch+jwt"
LIFETIME = 300
JWKS_PATH = "/.well-known/21id-launch-keys.json"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def key_id(public: bytes) -> str:
    return b64(hashlib.sha256(public).digest()[:12])


def signing_key(settings) -> Ed25519PrivateKey:
    """MINI_LAUNCH_PRIVATE_KEY is the 32-byte seed in base64url."""
    seed = getattr(settings, "mini_launch_private_key", "")
    if not seed:
        raise Problem(503, "mini_unavailable", "Mini-apps are not configured")
    return Ed25519PrivateKey.from_private_bytes(unb64(seed))


def public_keys(settings) -> dict[str, bytes]:
    """Current key first, then retired keys that may still verify."""
    keys = [signing_key(settings).public_key().public_bytes_raw()]
    previous = getattr(settings, "mini_launch_previous_public_keys", "")
    keys += [unb64(part.strip()) for part in previous.split(",") if part.strip()]
    return {key_id(key): key for key in keys}


def sign(settings, claims) -> str:
    key = signing_key(settings)
    header = {
        "alg": "EdDSA",
        "kid": key_id(key.public_key().public_bytes_raw()),
        "typ": TYPE,
    }
    body = ".".join(
        b64(json.dumps(part, separators=(",", ":"), ensure_ascii=False).encode())
        for part in (header, claims)
    )
    return body + "." + b64(key.sign(body.encode()))


def verify(settings, token: str, *, audience: str, at: float):
    """Claims of a genuine, unexpired launch for `audience`, else None."""
    try:
        head, payload, signature = token.split(".")
        header = json.loads(unb64(head))
        if header.get("alg") != "EdDSA" or header.get("typ") != TYPE:
            return None
        public = public_keys(settings)[header["kid"]]
        Ed25519PublicKey.from_public_bytes(public).verify(
            unb64(signature), f"{head}.{payload}".encode()
        )
        claims = json.loads(unb64(payload))
        if (
            claims["aud"] != audience
            or claims["iss"] != settings.mini_issuer
            or not at < claims["exp"]
        ):
            return None
    except InvalidSignature, ValueError, KeyError, TypeError, AttributeError:
        return None
    return claims


@router.get(JWKS_PATH)
def jwks(request: Request):
    return {
        "keys": [
            {
                "kty": "OKP",
                "crv": "Ed25519",
                "alg": "EdDSA",
                "use": "sig",
                "kid": kid,
                "x": b64(public),
            }
            for kid, public in public_keys(request.app.state.settings).items()
        ]
    }
