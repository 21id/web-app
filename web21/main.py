import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Literal
from uuid import UUID, uuid4

import boto3
import httpx
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from pymongo import MongoClient
from redis import Redis

from . import (
    administration,
    app_notifications,
    card_registry,
    communities,
    community_groups,
    developers,
    directory,
    face,
    hardware,
    issuance,
    issuance_keys,
    join_links,
    onboarding,
    peers,
    physical,
    public_profile,
    room_identity,
    school,
    tribes,
    verification,
)
from .apps import CONSENTS, Application, grants
from .cards import display_card, indexes, issue
from .config import Settings
from .multicard import Multicard
from .photos import upload
from .qr import router as qr_router
from .sessions import current, login, now


async def reconcile_issuance(state, stopped):
    while not stopped.is_set():
        try:
            await asyncio.wait_for(stopped.wait(), timeout=60)
        except TimeoutError:
            try:
                await asyncio.to_thread(issuance.reconcile_pending, state)
            except Exception:
                logging.getLogger(__name__).exception("Issuance reconciliation failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    state = app.state
    config = state.settings = Settings()
    await asyncio.to_thread(face.initialize, config)
    with (
        MongoClient(config.mongo_uri, tz_aware=True) as client,
        httpx.Client(base_url=config.hydra_admin, timeout=4) as hydra,
        httpx.Client(timeout=10) as payment_http,
    ):
        state.db = client[config.mongo_db]
        state.redis = Redis.from_url(config.redis_url, socket_timeout=3)
        state.otp_secret = config.otp_key.encode()
        indexes(state.db)
        state.hydra = hydra
        state.s3 = boto3.client(
            "s3", endpoint_url=config.s3_endpoint, region_name=config.s3_region
        )
        state.multicard = (
            Multicard(
                config.multicard_store_uuid, config.multicard_store_id, payment_http
            )
            if config.multicard_live_enabled
            else None
        )
        state.issuance_ofd = (
            {
                "name": config.issuance_fiscal_name,
                "mxik": config.issuance_fiscal_mxik,
                "package_code": config.issuance_fiscal_package_code,
            }
            if all(
                (
                    config.issuance_fiscal_name,
                    config.issuance_fiscal_mxik,
                    config.issuance_fiscal_package_code,
                )
            )
            else None
        )
        stopped = asyncio.Event()
        reconciliation = (
            asyncio.create_task(reconcile_issuance(state, stopped))
            if config.multicard_live_enabled
            else None
        )
        try:
            yield
        finally:
            stopped.set()
            if reconciliation is not None:
                await reconciliation
            state.s3.close()
            state.redis.close()


app = FastAPI(
    lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url="/api/openapi.json"
)
app.include_router(qr_router)
for module in (
    developers,
    app_notifications,
    card_registry,
    directory,
    issuance,
    issuance_keys,
    face,
    onboarding,
    verification,
    administration,
    communities,
    community_groups,
    join_links,
    tribes,
    physical,
    hardware,
    public_profile,
    peers,
    room_identity,
    school,
):
    app.include_router(module.router)
app.post("/api/login")(login)


@app.middleware("http")
async def guard(request: Request, call_next):
    if (
        request.url.path
        not in (
            "/api/test/userinfo",
            "/api/verify",
            "/api/app-notifications/send",
            "/api/room-identity/frame",
            "/api/room-identity/issue",
        )
        and request.method != "GET"
        and request.headers.get("X-21ID") != "1"
    ):
        return JSONResponse({"detail": "Missing request header"}, status_code=403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    error = exc.errors()[0]
    return JSONResponse(
        {"detail": f"{error['loc'][-1]}: {error['msg']}"}, status_code=422
    )


@app.get("/api/config")
def config():
    return {
        "bot_username": app.state.settings.bot_username,
        "face_available": face.available(app.state.settings),
        "face_practice": getattr(app.state, "synthetic_demo", False)
        and not face.available(app.state.settings),
        "hardware": bool(getattr(app.state.settings, "hardware_portal_token", "")),
    }


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(max_length=80)
    surname: str = Field(max_length=80)
    phone_number: str = Field(pattern=r"^(?:\+?[0-9 ()-]{5,25})?$")
    isic: str = Field(pattern=r"^[A-Za-z0-9 -]{0,32}$")


class LanguagePreference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    language: Literal["ru", "en", "uz"]


@app.get("/api/me")
def me(request: Request):
    state = app.state
    db = state.db
    device, users, user = current(request)
    uid = user["_id"]
    key = str(uid)
    profile = db.web_profiles.find_one({"_id": uid}) or {}
    photo = (
        state.s3.generate_presigned_url(
            "get_object",
            Params={"Bucket": state.settings.s3_bucket, "Key": profile["photo"]},
            ExpiresIn=600,
        )
        if profile.get("photo")
        else ""
    )
    campus = user["campus"]["short_name"]
    tribe = db.web_tribes.find_one({"campus": campus, "members": uid})
    devices = [
        {
            "id": d["_id"],
            "label": d["label"],
            "last_seen": d["last_seen"],
            "current": d["_id"] == device["_id"],
        }
        for d in db.web_devices.find(
            {
                "$or": [
                    {
                        "members." + key: {
                            "$in": ["email", "face"]
                            + ([user["telegram_id"]] if user.get("telegram_id") else [])
                        }
                    },
                    {"members." + key: {"$regex": "^(passkey|id_card):"}},
                ],
                "expires": {"$gt": now()},
            }
        )
    ]
    apps = [
        developers.present(db, a)
        for a in db.web_apps.find(
            {"$or": [{"owner": uid}, {"manager_ids": uid}]}, {"owner": 0}
        )
    ]
    try:
        permissions = grants(state.hydra, key)
        for grant in permissions:
            approvals = (
                db.audit.find(
                    {
                        "event": "consent.granted",
                        "user_id": key,
                        "client_id": grant["client_id"],
                        "scopes": "offline_access",
                    },
                    {"device_hint": 1, "at": 1},
                )
                .sort("at", -1)
                .limit(5)
            )
            grant["devices"] = list(
                dict.fromkeys(
                    a["device_hint"] for a in approvals if a.get("device_hint")
                )
            )
        available = True
    except HTTPException:
        permissions = []
        available = False
    return {
        "id": key,
        "global_admin": administration.global_role(state, uid),
        "nickname": user["nickname"],
        "language": user.get("language") or "en",
        "campus": campus,
        "wave": user.get("wave_name") or "",
        "tribe_name": tribe.get("name", "") if tribe else "",
        "tribe_logo": tribe["logo"] if tribe else "",
        "communities": [
            chat["title"]
            for chat in db.chat.find(
                {"community_id": {"$in": user.get("communities", [])}}
            )
            if chat.get("title")
        ],
        "photo_url": photo,
        **{k: profile.get(k, user.get(k)) or "" for k in Profile.model_fields},
        "card": display_card(db.web_cards.find_one({"_id": uid}, {"_id": 0})),
        "devices": devices,
        "accounts": [
            {"id": k, "nickname": u["nickname"], "main": k == key}
            for k, u in users.items()
        ],
        "apps": apps,
        "grants": permissions,
        "signed_in": developers.history(db, key),
        "face_enrolled": bool(profile.get("face_consent_at")),
        "telegram_linked": bool(user.get("telegram_id")),
        "grants_available": available,
    }


@app.patch("/api/me")
def update(profile: Profile, request: Request):
    uid = current(request)[2]["_id"]
    app.state.db.web_profiles.update_one(
        {"_id": uid}, {"$set": profile.model_dump()}, upsert=True
    )


@app.patch("/api/me/language")
def update_language(preference: LanguagePreference, request: Request):
    uid = current(request)[2]["_id"]
    app.state.db.user.update_one({"_id": uid}, {"$set": preference.model_dump()})


@app.post("/api/photo")
def photo(file: UploadFile, request: Request):
    uid = current(request)[2]["_id"]
    upload(app.state, uid, file.file.read(5 * 1024 * 1024 + 1))


@app.post("/api/card")
def card(request: Request):
    user = current(request)[2]
    db = app.state.db
    with db.client.start_session() as session:
        session.with_transaction(lambda s: issue(db, user, s))


@app.post("/api/accounts/{key}/main")
def switch(key: str, request: Request):
    device, users, _ = current(request)
    if key not in users:
        raise HTTPException(404, "Account not linked")
    app.state.db.web_devices.update_one(
        {"_id": device["_id"], "members." + key: device["members"][key]},
        {"$set": {"main": key}},
    )


def unlink(device, key, user):
    devices = app.state.db.web_devices
    devices.update_one(
        {"_id": device, "members." + key: {"$exists": True}},
        {"$unset": {"members." + key: ""}},
    )
    devices.delete_one({"_id": device, "members": {}})


@app.delete("/api/accounts/{key}")
def remove_account(key: str, request: Request):
    device, users, _ = current(request)
    if key in users:
        unlink(device["_id"], key, users[key])


@app.delete("/api/devices/{key}")
def revoke_device(key: UUID, request: Request):
    user = current(request)[2]
    unlink(str(key), str(user["_id"]), user)


@app.delete("/api/grants/{key}")
def revoke_grant(key: str, request: Request):
    uid = current(request)[2]["_id"]
    response = app.state.hydra.delete(
        CONSENTS, params={"subject": str(uid), "client": key}
    )
    if not response.is_success and response.status_code != 404:
        raise HTTPException(502, "Cannot revoke OAuth access")
    app.state.db.web_disconnected.replace_one(
        {"_id": str(uid) + ":" + key}, {"at": now()}, upsert=True
    )


@app.post("/api/apps")
def create(payload: Application, request: Request):
    uid = current(request)[2]["_id"]
    apps = app.state.db.web_apps
    if apps.count_documents({"owner": uid, "status": "pending"}) >= 10:
        raise HTTPException(429, "Too many pending requests")
    developers.check_scopes(app.state, payload.scopes)
    row = {
        "_id": str(uuid4()),
        "owner": uid,
        "client_id": "",
        "status": "pending",
        "test_client_id": str(uuid4()),
        "test_enabled": True,
        **payload.model_dump(),
    }
    developers.provision(app.state, row)
    apps.insert_one(row)
    return developers.present(app.state.db, row)


@app.put("/api/apps/{key}")
def edit(key: UUID, payload: Application, request: Request):
    row = developers.own(request, key)
    developers.check_scopes(app.state, payload.scopes)
    query = {"_id": str(key), "owner": row["owner"], "status": "pending"}
    apps = app.state.db.web_apps
    if not apps.update_one(query, {"$set": {"status": "editing"}}).matched_count:
        raise HTTPException(409, "Only pending requests can be edited")
    updating = bool(row.get("test_client_id"))
    row.update(
        payload.model_dump(),
        test_client_id=row.get("test_client_id") or str(uuid4()),
        test_enabled=True,
    )
    try:
        developers.provision(app.state, row, edit=updating)
    except HTTPException:
        apps.update_one({"_id": str(key)}, {"$set": {"status": "pending"}})
        raise
    apps.replace_one({"_id": str(key), "status": "editing"}, row)
    app.state.db.web_test_tokens.delete_one({"_id": str(key)})
