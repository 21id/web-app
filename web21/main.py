import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Literal
from uuid import UUID

import boto3
import httpx
from bson import ObjectId
from fastapi import FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from pymongo import MongoClient
from redis import Redis

from . import (
    account_deletion,
    admin_activity,
    admin_apps,
    admin_audit,
    admin_broadcasts,
    admin_manage,
    admin_reviews,
    admin_students,
    administration,
    ai,
    app_actions,
    app_files,
    app_keys,
    app_logins,
    app_mail,
    app_notifications,
    app_visits,
    campuses_public,
    card_registry,
    communities,
    community_groups,
    community_page,
    community_search,
    compatibility,
    dashboard,
    data_export,
    delegated_messages,
    developers,
    device_apps,
    directory,
    disown,
    face,
    hardware,
    hosting_limits,
    issuance,
    issuance_keys,
    join_links,
    mini_admin,
    mini_apps,
    mini_domains,
    mini_hosting,
    mini_launch,
    mini_runtime,
    moderated_messages,
    notices,
    onboarding,
    onboarding_steps,
    peers,
    physical,
    platform_api,
    public_profile,
    reauth,
    room_identity,
    roster,
    roster_join,
    roster_mail,
    school,
    security_events,
    signin,
    staff,
    students,
    sync_clients,
    telegram_signin,
    terminals,
    tribes,
    verification,
    widgets,
)
from .apps import CONSENTS, grants
from .cards import display_card, indexes, is_staff, issue_card, not_a_student
from .cards import public_profile as public_profile_state
from .config import Settings
from .multicard import Multicard
from .photos import photo_url, upload
from .qr import router as qr_router
from .sessions import (
    current,
    device_filter,
    end_face_sessions,
    login,
    now,
    require_recent,
    session,
)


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
        for module in (
            admin_students,
            admin_audit,
            admin_reviews,
            app_actions,
            app_keys,
            platform_api,
            delegated_messages,
            moderated_messages,
            security_events,
            face,
            mini_apps,
            admin_broadcasts,
            admin_activity,
            widgets,
            account_deletion,
            app_files,
            app_mail,
            roster,
            roster_mail,
            telegram_signin,
            disown,
            staff,
            ai,
            device_apps,
            terminals,
        ):
            if hasattr(module, "indexes"):
                await module.indexes(state.db)
        await admin_apps.create_indexes(state.db)
        if not config.face_enabled:
            end_face_sessions(state.db)
        state.hydra = hydra
        state.device_http = httpx.Client(trust_env=False)
        state.ai_http = ai.client()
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
        reverification = asyncio.create_task(mini_domains.reverify_loop(state, stopped))
        client_sync = asyncio.create_task(sync_clients.sync_loop(state, stopped))
        deletion = asyncio.create_task(account_deletion.deletion_loop(state, stopped))
        disowning = asyncio.create_task(disown.loop(state, stopped))
        mailing = asyncio.create_task(app_mail.loop(state, stopped))
        inviting = asyncio.create_task(roster_mail.loop(state, stopped))
        checking = asyncio.create_task(roster.loop(state, stopped))
        sign_ins = asyncio.create_task(app_visits.sign_in_loop(state, stopped))
        try:
            yield
        finally:
            stopped.set()
            await reverification
            await client_sync
            await deletion
            await disowning
            await mailing
            await inviting
            await checking
            await sign_ins
            await ai.close(state)
            if reconciliation is not None:
                await reconciliation
            state.device_http.close()
            state.s3.close()
            state.redis.close()


app = FastAPI(
    lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url="/api/openapi.json"
)
app.include_router(qr_router)
app.include_router(campuses_public.router)
app.include_router(community_page.router)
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
    # Before `administration`: its /apps/{key} would take fixed paths such as /apps/review.
    admin_apps,
    device_apps,
    terminals,
    administration,
    staff,
    communities,
    community_groups,
    join_links,
    tribes,
    physical,
    hardware,
    public_profile,
    peers,
    reauth,
    room_identity,
    school,
    students,
    onboarding_steps,
    community_search,
    admin_students,
    admin_audit,
    admin_reviews,
    app_actions,
    app_keys,
    platform_api,
    delegated_messages,
    security_events,
    mini_apps,
    mini_domains,
    mini_launch,
    mini_runtime,
    mini_admin,
    mini_hosting,
    hosting_limits,
    admin_broadcasts,
    admin_activity,
    admin_manage,
    notices,
    signin,
    widgets,
    dashboard,
    telegram_signin,
    account_deletion,
    app_files,
    app_mail,
    roster,
    roster_join,
    roster_mail,
    data_export,
    ai,
):
    app.include_router(module.router)
app.include_router(widgets.internal)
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
        # A terminal, by its service token. This method only; the route checks the token.
        and (request.method, request.url.path) != ("POST", "/api/room-identity/resolve")
        # Bearer-only APIs: no portal cookie, so no CSRF header either.
        # The signed stop link of a mail is its own proof; mail programs post to it.
        and not request.url.path.startswith(
            ("/api/v1/", "/api/internal/", "/api/terminal/", app_mail.STOP_PATH)
        )
        and request.method != "GET"
        and request.headers.get("X-21ID") != "1"
    ):
        return JSONResponse({"detail": "Missing request header"}, status_code=403)
    path = request.url.path
    version = request.headers.get(compatibility.HEADER)
    versioned = version is not None and path.startswith(
        ("/api/v1/", "/api/internal/mini/ai/")
    )
    if versioned and not compatibility.known_date(version):
        message = f"{compatibility.HEADER} is a date up to {compatibility.NEWEST_DATE}"
        return JSONResponse(
            {"code": "invalid_version", "message": message, "detail": message},
            status_code=400,
        )
    # Read by `compatibility.has(app, flag, version)`; without it the app's date counts.
    request.state.version = version if versioned else None
    response = await call_next(request)
    if versioned:
        response.headers[compatibility.HEADER] = version
    public = path in (
        "/api/public/mini-apps",
        mini_apps.PUBLIC_APPS,
        widgets.PUBLIC,
        mini_launch.JWKS_PATH,
    )
    response.headers["Cache-Control"] = (
        "public, max-age=60" if public and response.status_code == 200 else "no-store"
    )
    if path == "/api/public/mini-apps":
        response.headers["Access-Control-Allow-Origin"] = (
            request.app.state.settings.mini_public_origin
        )
    if path == mini_apps.PUBLIC_APPS:
        mini_apps.public_headers(request, response)
    if path == widgets.PUBLIC:
        widgets.public_headers(request, response)
    if path == campuses_public.PATH:
        campuses_public.headers(request, response)
    return response


app.middleware("http")(account_deletion.lock)

app.middleware("http")(app_logins.follow_sign_in)
# Added last so it is outermost and answers preflight requests itself.
app.middleware("http")(platform_api.cors)


@app.exception_handler(HTTPException)
async def coded(request, exc):
    if not isinstance(exc.detail, dict):
        return await http_exception_handler(request, exc)
    return JSONResponse(
        {**exc.detail, "detail": exc.detail["message"]},
        status_code=exc.status_code,
        headers=exc.headers,
    )


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    error = exc.errors()[0]
    return JSONResponse(
        {"detail": f"{error['loc'][-1]}: {error['msg']}"}, status_code=422
    )


@app.get("/api/config")
def config():
    hardware_enabled = bool(getattr(app.state.settings, "hardware_portal_token", ""))
    return {
        "bot_username": app.state.settings.bot_username,
        "telegram_bot_id": getattr(app.state.settings, "telegram_bot_id", None),
        "face_available": face.available(app.state.settings),
        "face_practice": getattr(app.state, "synthetic_demo", False)
        and not face.available(app.state.settings),
        "hardware": hardware_enabled,
        "hardware_cards": hardware_enabled and hardware.cards_available(app.state),
    }


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(max_length=80)
    surname: str = Field(max_length=80)
    # Edited with the other contacts; untouched when omitted.
    phone_number: str = Field("", pattern=r"^(?:\+?[0-9 ()-]{5,25})?$")
    isic: str = Field(pattern=r"^[A-Za-z0-9 -]{0,32}$")


class LanguagePreference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    language: Literal["en", "ru", "uz", "uz_new", "tg"]


@app.get("/api/me")
def me(request: Request):
    state = app.state
    db = state.db
    device, users, user = current(request)
    uid = user["_id"]
    key = str(uid)
    profile = db.web_profiles.find_one({"_id": uid}) or {}
    staff_member = is_staff(user)
    # What a student lacks is an empty string; staff have no School 21 data at all.
    empty = None if staff_member else ""
    campus = (user.get("campus") or {}).get("short_name")
    tribe = campus and db.web_tribes.find_one({"campus": campus, "members": uid})
    devices = [
        {
            "id": d["_id"],
            "label": d["label"],
            "place": d.get("place", ""),
            "last_seen": d["last_seen"],
            "current": d["_id"] == device["_id"],
        }
        for d in db.web_devices.find(device_filter(user))
    ]
    apps = [
        developers.present(state, a)
        for a in db.web_apps.find(
            {"$or": [{"owner": uid}, {"manager_ids": uid}]}, {"owner": 0}
        )
    ]
    try:
        permissions = grants(state.hydra, key)
        clients = [grant["client_id"] for grant in permissions]
        approvals: dict = {}
        for row in db.audit.find(
            {
                "event": "consent.granted",
                "user_id": key,
                "client_id": {"$in": clients},
                "scopes": "offline_access",
            },
            {"client_id": 1, "device_hint": 1, "at": 1},
        ).sort("at", -1):
            recent = approvals.setdefault(row["client_id"], [])
            if len(recent) < 5:
                recent.append(row.get("device_hint"))
        used = developers.last_used(db, key, clients)
        for grant in permissions:
            hints = approvals.get(grant["client_id"], [])
            grant["devices"] = list(dict.fromkeys(filter(None, hints)))
            grant["last_used_at"] = used.get(grant["client_id"])
        available = True
    except HTTPException:
        permissions = []
        available = False
    return {
        "id": key,
        "global_admin": administration.global_role(state, uid),
        "nickname": user["nickname"],
        # A label for staff, null for students. Rights come from `global_admin` only.
        "account_type": user.get("account_type"),
        # Null until chosen: the portal then follows the browser.
        "language": user.get("language"),
        "campus": campus,
        "wave": user.get("wave_name") or empty,
        "tribe_name": tribe.get("name", "") if tribe else empty,
        "tribe_logo": tribe["logo"] if tribe else empty,
        "communities": [
            chat["title"]
            for chat in db.chat.find(
                {"community_id": {"$in": user.get("communities", [])}}
            )
            if chat.get("title")
        ],
        "photo_url": photo_url(state, profile.get("photo")) or "",
        **{k: profile.get(k, user.get(k)) or "" for k in Profile.model_fields},
        # The card prints both scripts when the profile and School 21 differ.
        "school_name": None if staff_member else user.get("name") or "",
        "school_surname": None if staff_member else user.get("surname") or "",
        "card": display_card(db.web_cards.find_one({"_id": uid}, {"_id": 0})),
        "public_profile": public_profile_state(state, user),
        # The first run ends with the student card, which staff do not have.
        "onboarding": not staff_member
        and bool(db.web_welcomes.find_one({"_id": uid, "open": True})),
        # Without hardware passkeys cannot be used, so none count.
        "passkeys": db.auth_passkeys.count_documents(
            {"subject": key, "revoked_at": None}
        )
        if getattr(state.settings, "hardware_portal_token", "")
        else 0,
        "devices": devices,
        "accounts": [
            {"id": k, "nickname": u["nickname"], "main": k == key}
            for k, u in users.items()
        ],
        "apps": apps,
        "grants": permissions,
        "signed_in": developers.history(
            db, key, hidden=getattr(state.settings, "portal_client_id", "21id-portal")
        ),
        "face_enrolled": bool(profile.get("face_consent_at")),
        "telegram_linked": bool(user.get("telegram_id")),
        "grants_available": available,
    }


@app.patch("/api/me")
def update(profile: Profile, request: Request):
    uid = current(request)[2]["_id"]
    app.state.db.web_profiles.update_one(
        {"_id": uid}, {"$set": profile.model_dump(exclude_unset=True)}, upsert=True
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
    if is_staff(user):
        raise not_a_student()
    issue_card(app.state.db, user)


@app.post("/api/accounts/{key}/main")
def switch(key: str, request: Request, response: Response):
    device, users, _ = current(request)
    if key not in users:
        raise HTTPException(404, "Account not linked")
    if key != device["main"]:
        app_logins.forget_here(request, response)
    app.state.db.web_devices.update_one(
        {"_id": device["_id"], "members." + key: device["members"][key]},
        {"$set": {"main": key}},
    )


def audit(request, uid, action, **meta):
    security_events.write(
        app.state.db,
        action=action,
        actor_id=uid,
        subject_id=uid,
        request=request,
        meta=meta,
    )


def unlink(device, key, user):
    devices = app.state.db.web_devices
    devices.update_one(
        {"_id": device, "members." + key: {"$exists": True}},
        {"$unset": {"members." + key: ""}},
    )
    devices.delete_one({"_id": device, "members": {}})


@app.delete("/api/accounts/{key}")
def remove_account(key: str, request: Request, response: Response):
    device, users, _ = current(request)
    if key in users:
        app_logins.forget_here(request, response)
        app_logins.end_sessions(app.state.db, users[key]["_id"])
        unlink(device["_id"], key, users[key])
        audit(request, users[key]["_id"], "auth.account.unlink")


@app.delete("/api/devices/{key}")
def revoke_device(key: UUID, request: Request, response: Response):
    """This browser signs out of every account; another one only of the active account."""
    device, _, user = current(request)
    here = str(key) == device["_id"]
    if here:
        app_logins.sign_out(request, response)
    else:
        require_recent(request)
        app_logins.forget_everywhere(app.state, user)
        unlink(str(key), str(user["_id"]), user)
    audit(request, user["_id"], "auth.session.revoke")
    return {"signed_out": here}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    """Sign this browser out of every linked account; repeating it is harmless."""
    device = session(request)
    app_logins.sign_out(request, response)
    if device:
        for key in device["members"]:
            audit(request, ObjectId(key), "auth.signout")
    return {"signed_out": True}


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
    mini_apps.disconnect(app.state.db, uid, key)
    audit(request, uid, "oauth.consent.revoke", app=key)
