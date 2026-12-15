"""Isolated test clients, invitations, app identity, and OAuth activity."""

import secrets
from datetime import timedelta
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, HTTPException, Request, Response, UploadFile
from pymongo.errors import DuplicateKeyError

from .apps import SCOPES, client_definition
from .onboarding import Nickname, digest, limited
from .photos import clean_photo
from .sessions import current, now

router = APIRouter(prefix="/api")


def check_scopes(state, scopes):
    endpoint = getattr(state.settings, "auth_internal", None)
    allowed = SCOPES
    if endpoint:
        try:
            rows = (
                httpx.get(endpoint + "/auth/scopes", timeout=4)
                .raise_for_status()
                .json()
            )
            allowed = {s["id"] for s in rows}
            if any(s["required"] and s["id"] not in scopes for s in rows):
                raise HTTPException(422, "Missing required permission")
        except httpx.HTTPError, TypeError, KeyError, ValueError:
            raise HTTPException(503, "Cannot load the permission catalog") from None
    if not set(scopes) <= allowed:
        raise HTTPException(422, "Unknown permission")


def provision(state, row, *, edit=False):
    client = client_definition(row, row["test_client_id"])
    client.update(
        metadata={"test_app_id": row["_id"]},
        subject_type="pairwise",
        client_name=row["name"] + " (test)",
    )
    try:
        if edit:
            state.hydra.put(
                "/admin/clients/" + row["test_client_id"], json=client
            ).raise_for_status()
        else:
            state.hydra.post("/admin/clients", json=client).raise_for_status()
    except httpx.HTTPError:
        raise HTTPException(503, "Cannot register a sandbox client") from None


def own(request, key):
    uid = current(request)[2]["_id"]
    row = request.app.state.db.web_apps.find_one(
        {"_id": str(key), "$or": [{"owner": uid}, {"manager_ids": uid}]}
    )
    if not row:
        raise HTTPException(404, "Application not found")
    return row


def present(db, row):
    item = {
        key: row[key]
        for key in (
            "name",
            "description",
            "url",
            "domain",
            "redirect_uri",
            "scopes",
            "hosting",
            "subdomain",
            "status",
            "client_id",
            "test_client_id",
        )
        if key in row
    }
    item["id"] = row["_id"]
    item["icon_url"] = "/api/icons/" + row["_id"] if row.get("icon") else ""
    item["testers"] = [
        {
            "nickname": t["nickname"],
            "status": "expired"
            if t["status"] == "pending" and t["expires_at"] <= now()
            else t["status"],
        }
        for t in db.web_test_invites.find({"app_id": row["_id"]})
    ]
    return item


@router.post("/apps/{key}/testers")
def invite(key: UUID, payload: Nickname, request: Request):
    state = request.app.state
    row = own(request, key)
    if not row.get("test_enabled"):
        raise HTTPException(409, "Testing is disabled")
    nick = payload.nickname.lower()
    target = state.db.user.find_one(
        {"nickname": nick, "is_verified": True, "telegram_id": {"$type": "number"}}
    )
    if not target or target["_id"] == row["owner"]:
        raise HTTPException(404, "Choose a different registered student with Telegram")
    limited(state, f"tester:{key}:{nick}", 3600)
    limited(state, "tester-owner:" + str(row["owner"]), 10)
    collection = state.db.web_test_invites
    query = {"app_id": str(key), "subject": target["_id"]}
    existing = collection.find_one(query)
    if existing:
        if existing["status"] == "accepted" or existing["expires_at"] > now():
            raise HTTPException(409, "Invitation already sent")
        collection.delete_one({"_id": existing["_id"], "status": {"$ne": "accepted"}})
    try:
        collection.insert_one(
            {
                "_id": str(uuid4()),
                **query,
                "nickname": nick,
                "name": row["name"],
                "owner": row["owner"],
                "status": "pending",
                "created_at": now(),
                "expires_at": now() + timedelta(days=7),
            }
        )
    except DuplicateKeyError:
        raise HTTPException(409, "Invitation already sent") from None


@router.post("/apps/{key}/test-token")
def token(key: UUID, request: Request):
    state = request.app.state
    row = own(request, key)
    if not row.get("test_enabled"):
        raise HTTPException(409, "Testing is disabled")
    raw = "21test_" + secrets.token_urlsafe(32)
    expires = now() + timedelta(hours=1)
    state.db.web_test_tokens.replace_one(
        {"_id": str(key)}, {"hash": digest(raw), "expires_at": expires}, upsert=True
    )
    return {"token": raw, "expires_at": expires}


@router.post("/test/userinfo")
def test_info(request: Request):
    db = request.app.state.db
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer 21test_"):
        proof = db.web_test_tokens.find_one(
            {"hash": digest(auth[7:]), "expires_at": {"$gt": now()}}
        )
        app = (
            db.web_apps.find_one({"_id": proof["_id"], "test_enabled": True})
            if proof
            else None
        )
        if app:
            out = {"sub": "test-" + app["test_client_id"], "sandbox": True}
            for scope, fields in {
                "profile": {"login": "testuser", "name": "Test", "surname": "Student"},
                "email": {"personal_email": "student@example.invalid"},
                "phone": {"phone": "+12025550100"},
                "telegram": {"telegram_id": 0},
                "s21:campus": {"campus": "Sandbox Campus", "wave": "SANDBOX"},
            }.items():
                if scope in app["scopes"]:
                    out.update(fields)
            return out
    raise HTTPException(401, "Invalid test token")


@router.post("/apps/{key}/icon")
def icon(key: UUID, request: Request, file: UploadFile):
    state = request.app.state
    row = own(request, key)
    name = f"profiles/icons/{uuid4()}.jpg"
    bucket = state.settings.s3_bucket
    state.s3.put_object(
        Bucket=bucket,
        Key=name,
        ContentType="image/jpeg",
        Body=clean_photo(file.file.read(5 * 1024 * 1024 + 1)),
    )
    old = state.db.web_apps.find_one_and_update(
        {"_id": row["_id"]}, {"$set": {"icon": name}}
    )
    if old and old.get("icon"):
        state.s3.delete_object(Bucket=bucket, Key=old["icon"])


def image(state, key):
    if not key:
        raise HTTPException(404, "No image")
    body = state.s3.get_object(Bucket=state.settings.s3_bucket, Key=key)["Body"]
    try:
        return Response(
            body.read(),
            media_type="image/jpeg",
            headers={"X-Content-Type-Options": "nosniff"},
        )
    finally:
        body.close()


@router.get("/icons/{key}")
def load_icon(key: str, request: Request):
    state = request.app.state
    row = state.db.web_apps.find_one({"$or": [{"_id": key}, {"test_client_id": key}]})
    return image(state, (row or {}).get("icon"))


@router.get("/auth-photo/{token}")
def auth_photo(token: str, request: Request):
    state = request.app.state
    ticket = state.db.web_auth_photos.find_one(
        {"_id": digest(token), "expires_at": {"$gt": now()}}
    )
    profile = (
        state.db.web_profiles.find_one({"_id": ticket["subject"]}) if ticket else None
    )
    return image(state, (profile or {}).get("photo"))


def history(db, subject):
    entries = {}
    for event in db.audit.find({"event": "consent.granted", "user_id": subject}).sort(
        "at", -1
    ):
        client = event.get("client_id")
        if not client or client in entries:
            continue
        removed = db.web_disconnected.find_one({"_id": subject + ":" + client})
        if removed and (not event.get("at") or event["at"] <= removed["at"]):
            continue
        app = (
            db.web_apps.find_one({"$or": [{"_id": client}, {"test_client_id": client}]})
            or {}
        )
        entries[client] = {
            "client_id": client,
            "name": event.get("client_name") or app.get("name") or client,
            "scopes": event.get("scopes", []),
            "devices": [event["device_hint"]] if event.get("device_hint") else [],
        }
    return list(entries.values())


@router.get("/apps/{key}/overview")
def overview(key: UUID, request: Request):
    """Approved app identity only. Management details stay account-scoped."""
    _, accounts, _ = current(request)
    row = request.app.state.db.web_apps.find_one(
        {"_id": str(key), "status": "approved"}
    )
    if not row:
        raise HTTPException(404, "No published application")
    managers = [str(uid) for uid in [row.get("owner"), *row.get("manager_ids", [])]]
    return {
        "name": row["name"],
        "domain": row.get("domain", ""),
        "description": row.get("description", ""),
        "icon_url": "/api/icons/" + str(key) if row.get("icon") else "",
        "accounts": [
            dict(id=uid, nickname=accounts[uid]["nickname"])
            for uid in managers
            if uid in accounts
        ],
    }
