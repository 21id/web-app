"""Server-only issuance vault bridge; key material is never persisted by the portal."""

from datetime import timedelta
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import Field

from .administration import Input, audit, oid, operator
from .sessions import current, now

PRIVATE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def private(request):
            try:
                response = await handler(request)
            except HTTPException as error:
                error.headers = {**(error.headers or {}), **PRIVATE}
                raise
            except RequestValidationError:
                return JSONResponse(
                    status_code=422,
                    content={"detail": "Invalid issuance key request"},
                    headers=PRIVATE,
                )
            response.headers.update(PRIVATE)
            return response

        return private


router = APIRouter(prefix="/api/admin/issuance/keys", route_class=PrivateRoute)


def recent_operator(request):
    try:
        state, actor = operator(request)
        device, _, user = current(request)
    except HTTPException as error:
        error.headers = {**(error.headers or {}), **PRIVATE}
        raise
    stamp = now()
    if user["_id"] != actor or not state.db.web_devices.find_one(
        {
            "_id": device["_id"],
            "face_reauth.subject": actor,
            "face_reauth.at": {"$gt": stamp - timedelta(minutes=5), "$lte": stamp},
        }
    ):
        raise HTTPException(
            428, "Sign in again with school email or Telegram", headers=PRIVATE
        )
    return state, actor


def application(state, key):
    row = state.db.physical_cards.find_one({"_id": oid(key)})
    if not row:
        raise HTTPException(404, "Unknown physical card", headers=PRIVATE)
    return row


class KeyReference(Input):
    key_ref: str = Field(min_length=1)


class RevealedKey(Input):
    key: str = Field(strict=True, pattern=r"^[A-Za-z0-9+/]{21}[AQgw]==$")


class BackupRequest(Input):
    public_key_pem: str = Field(min_length=64, max_length=16384)
    cursor: str | None = Field(default=None, pattern=r"^[a-f0-9]{24}$")
    limit: int = Field(default=100, ge=1, le=100)


class EncryptedBackup(Input):
    algorithm: Literal["RSA-OAEP-256+A256GCM"]
    encrypted_key: str = Field(min_length=1)
    nonce: str = Field(min_length=1)
    ciphertext: str = Field(min_length=1)
    cursor: str | None = Field(pattern=r"^[a-f0-9]{24}$")


ROUTES = {
    "prepare": "/auth/issuance-keys/prepare",
    "bind": "/auth/issuance-keys/bind",
    "reveal": "/auth/issuance-keys/reveal",
    "backup": "/auth/issuance-keys/backup",
}


def call(state, operation, payload):
    token = getattr(state.settings, "issuance_portal_token", "")
    if len(token) < 32:
        raise HTTPException(503, "Issuance vault is not configured", headers=PRIVATE)
    try:
        result = httpx.post(
            state.settings.auth_internal.rstrip("/") + ROUTES[operation],
            json=payload,
            headers={"Authorization": "Bearer " + token},
            timeout=20,
            follow_redirects=False,
        )
        if result.status_code in (400, 403, 404, 409, 422, 429):
            raise HTTPException(
                result.status_code, "Issuance vault operation denied", headers=PRIVATE
            )
        result.raise_for_status()
        data = result.json()
        if not isinstance(data, dict):
            raise ValueError("Invalid vault response")
        return data
    except httpx.HTTPError, ValueError:
        raise HTTPException(
            503, "Issuance vault is unavailable", headers=PRIVATE
        ) from None


def validated(model, data):
    try:
        return model.model_validate(data)
    except ValueError:
        raise HTTPException(
            503, "Issuance vault returned an invalid response", headers=PRIVATE
        ) from None


def prepare(state, card_id):
    application(state, card_id)
    result = validated(KeyReference, call(state, "prepare", {"card_id": card_id}))
    return result


def bind(state, card_id, uid):
    application(state, card_id)
    result = validated(
        KeyReference, call(state, "bind", {"card_id": card_id, "uid": uid})
    )
    return result


@router.post("/{card_id}/reveal", response_model=RevealedKey)
def reveal(card_id: str, request: Request, response: Response):
    response.headers.update(PRIVATE)
    state, actor = recent_operator(request)
    application(state, card_id)
    result = validated(
        RevealedKey, call(state, "reveal", {"card_id": card_id, "actor": str(actor)})
    )
    audit(state, actor, "issuance.key.reveal", card_id)
    return result


@router.post("/backup", response_model=EncryptedBackup)
def backup(payload: BackupRequest, request: Request, response: Response):
    response.headers.update(PRIVATE)
    state, actor = recent_operator(request)
    result = validated(
        EncryptedBackup,
        call(state, "backup", {"actor": str(actor), **payload.model_dump()}),
    )
    audit(state, actor, "issuance.keys.backup", "vault")
    return result
