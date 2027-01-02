"""Deleting an account: everything in the inventory goes, the open record stays.

Runs on in-memory fakes, and on real servers when `TEST_MONGO_URI` and
`TEST_REDIS_URL` name throwaway ones.
"""

import fnmatch
import hmac
import io
import json
import os
import re
import time
import zipfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode
from uuid import uuid4

import httpx
import mongomock
import pytest
from bson import ObjectId
from fastapi.testclient import TestClient
from pymongo import MongoClient
from pymongo.errors import OperationFailure
from redis import Redis

from web21 import (
    account_deletion,
    data_export,
    face,
    mini_hosting,
    platform_auth,
    room_identity,
)
from web21.account_deletion import INVENTORY, run_job, subject_hash
from web21.app_visits import pseudonym
from web21.cards import indexes
from web21.keys import derive
from web21.main import app
from web21.sessions import now

from .proofs import set_proof
from .test_login import TOKEN

ROOT = Path(__file__).resolve().parents[1]
NICK = "quitter"
TELEGRAM = 700700700
CONTACTS = ("+998900000001", "quitter@example.invalid", "Zebulon", "Quittington")
FILES = (
    "profiles/me.jpg",
    "profiles/print/me.jpg",
    "cards/portrait.jpg",
    "icons/mine.png",
)


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.fail = 0
        self.age = timedelta(days=1)

    def put_object(self, *, Bucket, Key, Body, **_):
        self.objects[Key] = bytes(Body)

    def get_object(self, *, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key])}

    def delete_object(self, *, Bucket, Key):
        if self.fail:
            self.fail -= 1
            raise ConnectionError("storage is away")
        self.objects.pop(Key, None)

    def get_paginator(self, _):
        def paginate(*, Bucket, Prefix):
            old = now() - self.age
            keys = [k for k in self.objects if k.startswith(Prefix)]
            yield {"Contents": [{"Key": k, "LastModified": old} for k in keys]}

        return SimpleNamespace(paginate=paginate)

    def generate_presigned_url(self, _, *, Params, ExpiresIn):
        return f"https://files.invalid/{Params['Key']}?expires={ExpiresIn}"


class FakeRedis:
    """The few commands the portal and the erasure use."""

    def __init__(self):
        self.values, self.streams = {}, {}

    def set(self, key, value, nx=False, **_):
        if nx and key in self.values:
            return None
        self.values[key] = str(value).encode()
        return True

    def get(self, key):
        return self.values.get(key)

    def eval(self, _, __, key, *args):
        self.values[key] = str(int(self.values.get(key, 0)) + 1).encode()
        return int(self.values[key])

    def xadd(self, key, fields):
        rows = self.streams.setdefault(key, [])
        rows.append((str(len(rows) + 1), fields))

    def xrange(self, key):
        return list(self.streams[key])

    def xdel(self, key, *ids):
        self.streams[key] = [r for r in self.streams[key] if r[0] not in ids]

    def type(self, key):
        return "stream" if key in self.streams else "string"

    def delete(self, key):
        self.values.pop(key, None)

    def scan_iter(self, match="*", **_):
        keys = [*self.values, *self.streams]
        return iter([k for k in keys if fnmatch.fnmatch(k, match)])


@pytest.fixture
def db():
    if uri := os.environ.get("TEST_MONGO_URI"):
        client = MongoClient(uri, tz_aware=True)
        name = "test_deletion_" + uuid4().hex[:10]
        yield client[name]
        client.drop_database(name)
        client.close()
    else:
        yield mongomock.MongoClient(tz_aware=True).test


@pytest.fixture
def redis():
    if url := os.environ.get("TEST_REDIS_URL"):
        client = Redis.from_url(url)
        client.flushdb()
        yield client
        client.flushdb()
        client.close()
    else:
        yield FakeRedis()


@pytest.fixture
def state(db, redis):
    indexes(db)
    db.account_deletions.create_index("subject", unique=True, sparse=True)
    calls = []

    def hydra(request):
        calls.append((request.method, str(request.url)))
        return httpx.Response(204 if request.method == "DELETE" else 200, json=[])

    app.state.db = db
    app.state.redis = redis
    app.state.s3 = app.state.app_files_s3 = FakeS3()
    app.state.otp_secret = b"k" * 32
    app.state.synthetic_demo = False
    app.state.settings = SimpleNamespace(
        mini_key=derive(TOKEN.encode())[0].hex(),
        widget_key=derive(TOKEN.encode())[1].hex(),
        bot_username="example",
        face_enabled=False,
        s3_bucket="test",
        app_files_bucket="test",
        global_admin_ids="",
        mini_host_url="",
        host_internal_token="",
    )
    app.state.hydra = httpx.Client(
        transport=httpx.MockTransport(hydra), base_url="https://hydra"
    )
    app.state.hydra_calls = calls
    return app.state


def signed(telegram):
    """Mini App launch data; a new one each time, because each works once."""
    data = {
        "user": json.dumps({"id": telegram}),
        "auth_date": int(time.time()),
        "query_id": uuid4().hex,
    }
    message = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    key = hmac.digest(b"WebAppData", TOKEN.encode(), "sha256")
    data["hash"] = hmac.digest(key, message.encode(), "sha256").hex()
    return {"init_data": urlencode(data)}


def browser():
    return TestClient(app, base_url="https://test", headers={"X-21ID": "1"})


def add_student(db, nickname, telegram):
    uid = ObjectId()
    db.user.insert_one(
        {
            "_id": uid,
            "nickname": nickname,
            "telegram_id": telegram,
            "is_verified": True,
            "campus": {"short_name": "TAS"},
            "wave_name": "24_03_TAS",
            "parallel": "Core program",
        }
    )
    return uid


def sign_in(telegram):
    who = browser()
    answer = who.post("/api/login", json=signed(telegram))
    assert answer.status_code == 200, answer.text
    return who


@pytest.fixture
def student(state):
    uid = add_student(state.db, NICK, TELEGRAM)
    return SimpleNamespace(id=uid, browser=sign_in(TELEGRAM))


def seed(state, uid, other):
    """One or more records of every kind that can name a student."""
    db, redis, s3 = state.db, state.redis, state.s3
    key, t = str(uid), now()
    later = t + timedelta(days=1)
    for name in FILES:
        s3.objects[name] = b"photo"
    db.user.update_one(
        {"_id": uid},
        {
            "$set": {
                "name": CONTACTS[2],
                "surname": CONTACTS[3],
                "phone_number": CONTACTS[0],
                "personal_email": CONTACTS[1],
                "telegram_username": "quitter_tg",
                "language": "ru",
                "communities": ["c-member"],
                "app_messages": False,
            }
        },
    )
    db.web_profiles.update_one(
        {"_id": uid},
        {
            "$set": {
                "name": CONTACTS[2],
                "phone_number": CONTACTS[0],
                "personal_email": CONTACTS[1],
                "photo": FILES[0],
                "card_photo": FILES[1],
                "face_reference": "sealed",
                "face_consent_at": t,
                "face_room_choice": "off",
                "contact_sharing": {"telegram": "nobody"},
            }
        },
        upsert=True,
    )
    own = {"_id": uid, "note": CONTACTS[1]}
    records = {
        "web_cards": [{**own, "document": "AA1", "student_id": "01 001 001"}],
        "web_public_profiles": [own],
        "web_dashboards": [own],
        "web_welcomes": [own],
        "web_verifications": [{**own, "hash": "h"}],
        "web_adm": [{"_id": uid, "adm": True}],
        "web_school_tribe_memberships": [own],
        "community_id_refresh": [own],
        "web_handoffs": [{"subject": uid}],
        "web_links": [{"subject": uid}],
        "web_logins": [{"nickname": NICK}, {"subject": uid}],
        "web_onboarding": [{"nickname": NICK}, {"subject": uid}],
        "web_telegram_signins": [
            {
                "subject": uid,
                "telegram_id": TELEGRAM,
                "nickname": NICK,
                "origin": "Zebulon's laptop",
            }
        ],
        "web_signin_revocations": [{"subject": uid, "telegram_id": TELEGRAM}],
        "web_proofs": [{"_id": "p" * 8, "expires": later}],
        "web_known_browsers": [
            {"_id": "f" * 64, "subject": uid, "known_until": later, "expires_at": later}
        ],
        "web_room_codes": [{"user": uid}],
        "web_cli_logins": [{"_id": "g1", "subject": uid, "name": "mac"}],
        "web_confirmations": [{"_id": "c1", "subject": uid, "action": "keys"}],
        "web_confirmed": [{"_id": "k1", "subject": uid}],
        "web_face_risk": [{"_id": "r1", "subject": uid, "score": 0}],
        "web_face_locks": [{"_id": f"account:{uid}", "fails": 1}],
        "web_terminal_faces": [{"_id": "screen", "named": NICK}],
        "auth_session_time": [{"_id": "a" * 64, "at": t}],
        "terminal_sessions": [{"subject": uid, "terminal": "screen"}],
        "terminal_logins": [{"subject": uid}, {"claimed_by": uid}],
        "terminals": [{"_id": "screen", "created_by": uid}],
        "terminal_groups": [{"_id": "TAS|", "campus": "TAS"}],
        "terminal_pairings": [{"_id": "pairing", "code": "AAAA"}],
        "terminal_images": [{"_id": "picture", "data": b""}],
        "device_releases": [
            {"app_id": "mine", "number": 1},
            {"app_id": "theirs", "number": 1, "submitted_by": uid},
        ],
        "web_face_captures": [{"_id": "c" * 64, "at": t}],
        "auth_passkeys": [{"_id": "pk", "subject": key, "label": "Laptop"}],
        "auth_attempt": [
            {"user_id": key, "login_challenge": "ch1", "context": {"ip": "192.0.2.9"}}
        ],
        "auth_challenge": [{"_id": "ch1"}],
        "auth_hardware_ceremonies": [{"subject": key}],
        "auth_portal_bindings": [{"_id": "b" * 64}],
        "auth_qr": [{"subject": key, "telegram_id": TELEGRAM, "state": "new"}],
        "web_auth_photos": [{"subject": uid}],
        "security_events": [
            {
                "_id": "s1",
                "at": t,
                "actor_id": uid,
                "subject_id": uid,
                "action": "auth.signin",
                "ip": "192.0.2.9",
                "user_agent": "Zebulon's laptop",
            }
        ],
        "audit": [
            {"event": "consent.granted", "user_id": key},
            {"event": "admin.revoke", "user_id": str(other), "actor": key},
        ],
        "admin_audit": [
            {"actor": other, "subject": uid, "target": key, "reason": CONTACTS[2]}
        ],
        "admin_notes": [
            {"_id": "n1", "subject": uid, "text": CONTACTS[2], "author": other},
            {"_id": "n2", "subject": other, "author": uid},
        ],
        "student_events": [{"subject": uid}],
        "student_cancellations": [{"subject": uid, "kind": "auth"}],
        "student_pending_migrations": [{"subject": uid}],
        "student_sync_jobs": [{"_id": "j", "user_id": uid, "status": "done"}],
        "web_apps": [
            {
                "_id": "mine",
                "owner": uid,
                "status": "pending",
                "icon": FILES[3],
                "name": "Mine",
                "client_id": "mine-client",
                "test_client_id": "t-client",
                "slug": "mine",
            },
            {
                "_id": "theirs",
                "owner": other,
                "manager_ids": [uid],
                "reviewed_by": uid,
                "status": "approved",
                "slug": "theirs",
            },
        ],
        "app_actions": [{"app_id": "mine"}, {"app_id": "theirs", "reviewed_by": uid}],
        "app_api_keys": [
            {"app_id": "mine", "hash": "k1"},
            {"app_id": "theirs", "hash": "k2", "created_by": uid},
        ],
        "web_widgets": [{"app_id": "mine", "key": "w"}],
        "web_widget_data": [{"user_id": uid, "app_id": "theirs", "data": CONTACTS[2]}],
        "web_test_invites": [{"app_id": "theirs", "subject": uid, "nickname": NICK}],
        "web_test_tokens": [{"_id": "mine", "hash": "tt"}],
        "web_client_usage": [{"_id": f"{uid}:theirs", "at": t}],
        "web_disconnected": [{"_id": f"{uid}:theirs", "at": t}],
        "mini_consents": [{"app_id": "theirs", "user_id": uid}],
        "mini_launches": [{"app_id": "theirs", "user_id": uid}],
        "mini_sessions": [{"app_id": "theirs", "user_id": uid}],
        "mini_api_logs": [{"app_id": "theirs", "user_id": uid}],
        "app_files": [
            {
                "_id": "theirs/f",
                "app_id": "theirs",
                "user_id": uid,
                "key": "apps/theirs/f",
                "size": 1,
                "url_expires": t,
            },
        ],
        "app_file_uploads": [
            {
                "_id": "u1",
                "app_id": "theirs",
                "user_id": uid,
                "key": "apps/theirs/u",
                "size": 1,
                "url_expires": t,
            },
        ],
        "app_file_apps": [{"_id": "theirs", "bytes": 2, "count": 2}],
        "app_file_retired": [{"_id": "gone", "delete_at": t}],
        "ai_usage": [{"app_id": "theirs", "user_id": uid, "model": "21id-fast"}],
        "app_mail_invites": [
            {"_id": "m1", "app_id": "theirs", "inviter_id": uid, "email": "x@y.zz"},
            {"_id": "m2", "app_id": "theirs", "recipient_id": uid},
        ],
        "app_mail_queue": [
            {"_id": "m1:1", "app_id": "theirs", "inviter_id": uid, "title": "T"},
            {"_id": "m2:1", "app_id": "theirs", "recipient_id": uid},
        ],
        "app_mail_blocks": [{"_id": "00ff"}],
        "ai_days": [{"_id": f"theirs:{uid}:2026-01-01", "user_id": uid, "count": 1}],
        "ai_settings": [{"_id": "ai", "cap_usd": 50}],
        "security_settings": [{"_id": "security", "screen_face_alone": False}],
        "mini_reports": [{"app_id": "theirs", "user_id": uid, "reason": CONTACTS[2]}],
        "mini_domains": [{"app_id": "mine", "domain": "mine.example"}],
        "mini_slugs": [{"_id": "mine", "app_id": "mine"}],
        "web_app_notice_templates": [
            {"app_id": "mine", "owner": uid},
            {"app_id": "theirs", "owner": other, "reviewed_by": uid},
        ],
        "web_app_notice_requests": [{"_id": "r" * 64}],
        "web_app_notice_quotas": [{"_id": f"theirs:{uid}:2026-01-01"}],
        "delegated_messages": [
            {"_id": "m1", "from_user_id": uid, "to_user_id": other},
            {"_id": "m2", "from_user_id": other, "to_user_id": uid},
        ],
        "delegated_quotas": [
            {"_id": f"theirs:2026-01-01:s:{uid}"},
            {"_id": f"theirs:2026-01-01:r:{NICK}"},
        ],
        "web_delivery_outbox": [{"subject": uid}, {"from_user_id": uid}],
        "peer_actions": [{"from_user_id": other, "to_user_id": uid}],
        "peer_reports": [
            {"reporter_id": uid, "sender_id": other, "action_id": "a", "reason": NICK}
        ],
        "user_blocks": [
            {"user_id": uid, "blocked_kind": "user", "blocked_id": other},
            {"user_id": other, "blocked_kind": "user", "blocked_id": uid},
        ],
        "notification_pauses": [{"_id": uid, "until": later}],
        "notification_request": [{"sender_id": uid, "recipient_id": other}],
        "broadcasts": [{"_id": "bc", "created_by": uid}],
        "broadcast_images": [{"_id": "bc"}],
        "broadcast_deliveries": [{"user_id": uid}],
        "broadcast_dismissals": [{"user_id": uid}],
        "broadcast_tests": [{"user_id": uid}],
        "chat": [
            {
                "chat_id": -1,
                "community_id": "c-member",
                "owner_id": other,
                "manager_ids": [uid],
                "telegram_manager_ids": [uid],
                "title": "Club",
            }
        ],
        "community_drafts": [{"owner_id": uid}],
        "community_attach": [{"user_id": uid}],
        "community_membership": [
            {"community_id": "c-member", "user_id": uid, "telegram_id": TELEGRAM}
        ],
        "community_membership_event": [{"user_id": uid, "telegram_id": TELEGRAM}],
        "community_id_post": [{"user_id": uid, "chat_id": -1, "message_id": 5}],
        "community_announcement": [{"community_id": "c-member", "actor_id": uid}],
        "community_announcement_delivery": [{"announcement_id": "a", "user_id": uid}],
        "community_captcha": [{"chat_id": -1, "telegram_id": TELEGRAM}],
        "community_warnings": [{"chat_id": -1, "telegram_id": TELEGRAM}],
        "community_moderation": [
            {"user_id": uid, "telegram_id": TELEGRAM, "reason": CONTACTS[2]}
        ],
        "community_suggestions": [{"user_id": uid, "title": "x"}],
        "web_community_groups": [{"_id": "g", "created_by": uid}],
        "web_community_join_links": [
            {
                "code": "z",
                "actor_id": uid,
                "used_by": [key],
                "rules": {"student_ids": [key]},
            }
        ],
        "web_community_join_link_jobs": [{"actor_id": uid}],
        "web_community_join_requests": [{"chat_id": -1, "telegram_id": TELEGRAM}],
        "mass_invite": [
            {
                "_id": "mi",
                "nicknames": [NICK, "peer"],
                "used_by": {NICK: TELEGRAM},
                "created_by": 1,
            }
        ],
        "web_card_orders": [
            {
                "_id": "o1",
                "owner": uid,
                "agreed_by": uid,
                "status": "delivered",
                "price_tiyin": 100,
                "active_key": "ak",
                "owner_series": f"s:{uid}",
            }
        ],
        "physical_cards": [
            {
                "_id": ObjectId(),
                "subject": uid,
                "status": "active",
                "document": "D1",
                "details": {"name": CONTACTS[2], "photo": FILES[2]},
            }
        ],
        "web_issuance_series": [{"_id": "se", "created_by": uid}],
        "web_tribes": [{"campus": "TAS", "name": "T", "members": [uid, other]}],
        "web_campuses": [{"_id": "TAS", "number": 1, "code": "TAS"}],
        "web_waves": [{"campus": "TAS", "wave": "24_03_TAS", "number": 1}],
        "web_counters": [{"_id": "campuses", "value": 1}],
        "migrations": [{"_id": "m001"}],
        "data_exports": [{"_id": "e", "user_id": uid, "created_at": t}],
        "moderated_messages": [
            {
                "_id": "mm-own",
                "app_id": "a",
                "author_id": uid,
                "author_nickname": NICK,
                "idempotency_key": "k1",
                "audience": {"type": "user", "value": "peer"},
                "text": CONTACTS[0],
            },
            {
                "_id": "mm-to",
                "app_id": "a",
                "author_id": other,
                "idempotency_key": "k2",
                "audience": {"type": "user", "value": NICK},
                "text": CONTACTS[1],
            },
            {
                "_id": "mm-wave",
                "app_id": "a",
                "author_id": other,
                "idempotency_key": "k3",
                "audience": {"type": "wave", "value": "24_03_TAS"},
                "decided_by": uid,
                "text": "kept",
            },
        ],
        "moderated_deliveries": [
            {"message_id": "mm-own", "user_id": other},
            {"message_id": "mm-wave", "user_id": uid},
        ],
        "moderated_quotas": [{"_id": f"a:2026-01-01:{uid}", "count": 1}],
        # Erased with the message of the student that carries it.
        "message_images": [{"_id": "mm-own", "app_id": "a", "data": b"jpeg"}],
        "app_visit_days": [{"_id": "mine:2026-01-01", "app_id": "mine"}],
        "app_visit_students": [
            {
                "_id": "theirs:me",
                "app_id": "theirs",
                "student": pseudonym(state.settings, uid),
            }
        ],
        "app_message_stats": [{"_id": "mine:2026-01-01", "app_id": "mine"}],
        "ai_totals": [{"_id": "app:mine:2026-01", "app_id": "mine", "spent": 1}],
        "invitation_requests": [
            {"_id": "ir", "user_id": uid, "nickname": NICK, "requested_by": other}
        ],
        "mail_messages": [{"_id": "mm", "nickname": NICK, "html": CONTACTS[1]}],
    }
    for name, rows in records.items():
        # Signing in already made some of them.
        if name in ("web_welcomes",):
            db[name].delete_many({})
        db[name].insert_many(rows)
    redis.set(f"rl:web:link:{uid}", "1")
    redis.set(f"budget:web:email-send:{NICK}", "1")
    redis.set(f"rl:otp-nick:{NICK}", "1")
    redis.set(f"rl:invite:{TELEGRAM}", "1")
    redis.set(f"fsm:1:{TELEGRAM}:{TELEGRAM}:data", "{}")
    redis.set("21id:auth:device:abc", json.dumps({"subject": key}))
    redis.xadd("auth:requests", {"payload": json.dumps({"user_id": key})})
    redis.xadd("auth:requests", {"payload": json.dumps({"user_id": str(other)})})
    for name, rows in {
        "web_roster": [{"_id": NICK, "name": CONTACTS[2], "added_by": uid}],
        "web_roster_imports": [
            {"_id": "import", "created_by": uid, "rows": [{"nickname": NICK}]}
        ],
        "web_invite_batches": [{"_id": "batch", "created_by": uid, "note": ""}],
        "web_invites": [{"_id": f"{NICK}:1", "nickname": NICK}],
    }.items():
        records[name] = rows
        db[name].insert_many(rows)
    records["erased_apps"] = [{"_id": "gone"}]
    db.erased_apps.insert_one({"_id": "gone"})
    records["retired_apps"] = [{"_id": "gone"}]
    db.retired_apps.insert_one({"_id": "gone"})
    seeded = set(records) | {"user", "web_profiles", "web_devices", "account_deletions"}
    assert seeded == set(INVENTORY), set(INVENTORY) ^ seeded


def everything(state):
    """All that is stored anywhere, as one text."""
    found = [
        f"{name}: {row!r}"
        for name in state.db.list_collection_names()
        for row in state.db[name].find()
    ]
    for key in state.redis.scan_iter():
        if state.redis.type(key) in ("stream", b"stream"):
            found.append(f"{key!r}: {state.redis.xrange(key)!r}")
        else:
            found.append(f"{key!r}: {state.redis.get(key)!r}")
    return "\n".join([*found, *state.s3.objects])


def finish(state, job_id):
    """Let the wait pass and the bot answer, then run the job."""
    past = now() - timedelta(seconds=1)
    state.db.account_deletions.update_one(
        {"_id": job_id},
        {"$set": {"scheduled_for": past, "next_attempt_at": past}},
    )
    run_job(state, job_id)


def bot_done(state, job_id):
    state.db.account_deletions.update_one(
        {"_id": job_id},
        {"$set": {"bot": "done", "next_attempt_at": now() - timedelta(seconds=1)}},
    )
    run_job(state, job_id)


def ask(who, **body):
    return who.post("/api/me/deletion", json={"confirm": NICK, **body})


def delete_now(state, who):
    """Ask for deletion at once, with the code the demo mode shows."""
    state.synthetic_demo = True
    try:
        sent = who.post("/api/me/deletion/code").json()
        return ask(who, immediately=True, code_id=sent["id"], code=sent["demo_code"])
    finally:
        state.synthetic_demo = False


def test_every_collection_in_the_code_is_in_the_inventory():
    """A new collection with personal data must be given a fate."""
    sources = [ROOT / "web21", ROOT.parent / "auth-api/app", ROOT.parent / "bot/app"]
    patterns = (
        r"\bdb\.([a-z_]+)\.(?:find|insert|update|delete|replace|count|aggregate|"
        r"create_index|distinct|bulk_write)",
        r"""\bdb\[["']([a-z0-9_]+)["']\]""",
    )
    used = {
        name
        for folder in sources
        if folder.is_dir()
        for path in folder.rglob("*.py")
        if "tests" not in path.parts
        for pattern in patterns
        for name in re.findall(pattern, path.read_text())
    }
    assert used
    missing = sorted(used - set(INVENTORY))
    assert not missing, f"add to account_deletion.INVENTORY: {missing}"


def test_deleting_leaves_only_the_open_record(state, student):
    uid, other = student.id, add_student(state.db, "peer", 111)
    seed(state, uid, other)
    answer = ask(student.browser)
    assert answer.status_code == 201, answer.text
    assert answer.json()["state"] == "scheduled"
    job = state.db.account_deletions.find_one()["_id"]
    # Face ID does not wait.
    assert "face_reference" not in state.db.web_profiles.find_one({"_id": uid})

    finish(state, job)
    waiting = state.db.account_deletions.find_one({"_id": job})
    assert waiting["bot"] == "waiting"
    assert waiting["posts"] == [{"chat_id": -1, "message_id": 5}]
    bot_done(state, job)

    proof = state.db.account_deletions.find_one({"_id": job})
    assert set(proof) == {
        "_id",
        "status",
        "source",
        "requested_at",
        "completed_at",
        "subject_hash",
    }
    assert proof["status"] == "done"
    assert proof["subject_hash"] == subject_hash(uid)

    record = state.db.user.find_one({"nickname": NICK})
    assert record["_id"] != uid
    assert record == {
        "_id": record["_id"],
        "nickname": NICK,
        "campus": {"short_name": "TAS"},
        "wave_name": "24_03_TAS",
        "parallel": "Core program",
        "is_verified": False,
        "communities": [],
        "app_messages": False,
        "app_invites_opt_in": False,
        "refusals_until": record["refusals_until"],
    }
    # The refusals are all that is kept beside it.
    assert state.db.web_profiles.find_one({"_id": record["_id"]}) == {
        "_id": record["_id"],
        face.ROOM_CHOICE: "off",
        "contact_sharing": {"telegram": "nobody"},
    }

    text = everything(state)
    for mark in (str(uid), str(TELEGRAM), "quitter_tg", "192.0.2.9", *CONTACTS, *FILES):
        assert mark not in text, [line for line in text.splitlines() if mark in line]
    # Limits counted by nickname expire by themselves and are kept, or deleting
    # would reset them.
    named = [
        line
        for line in text.splitlines()
        if NICK in line and not re.match(r"b?'(rl|budget):", line)
    ]
    assert [line.split(":")[0] for line in named] == ["user"], named

    # Other people's data is untouched, and their choices follow the student.
    assert state.db.mass_invite.find_one()["nicknames"] == ["peer"]
    assert set(state.db.web_tribes.find_one()["members"]) == {record["_id"], other}
    assert state.db.user_blocks.find_one()["blocked_id"] == record["_id"]
    assert len(state.redis.xrange("auth:requests")) == 1
    assert state.db.web_apps.find_one()["_id"] == "theirs"
    assert state.db.web_card_orders.find_one()["price_tiyin"] == 100
    card = state.db.physical_cards.find_one()
    assert (card["status"], card["document"], card["details"]) == ("revoked", "D1", {})
    for client in ("mine-client", "t-client"):
        assert any(url.endswith(client) for _, url in state.hydra_calls)
    assert student.browser.get("/api/me").status_code == 401

    # A second run changes nothing.
    before = everything(state)
    run_job(state, job)
    assert everything(state) == before


def test_the_wait_is_kept_and_cancel_restores_the_account(state, student):
    assert ask(student.browser).status_code == 201
    job = state.db.account_deletions.find_one()["_id"]
    run_job(state, job)
    assert state.db.account_deletions.find_one()["steps"] == []

    # Signing in shows the request; nothing else can be changed meanwhile.
    again = sign_in(TELEGRAM)
    assert again.get("/api/me/deletion").json()["state"] == "scheduled"
    refused = again.patch("/api/me/language", json={"language": "uz"})
    assert refused.status_code == 200
    refused = again.post("/api/onboarding/finish")
    assert refused.status_code == 423
    assert refused.json()["code"] == "account_deletion_pending"
    assert ask(again).json()["code"] == "deletion_already_requested"
    # Apps and terminals are refused at once.
    assert platform_auth.student(state.db, str(student.id)) is None
    assert room_identity._verified(state.db, _id=student.id) is None

    assert again.delete("/api/me/deletion").status_code == 204
    assert again.get("/api/me/deletion").json()["state"] == "none"
    assert platform_auth.student(state.db, str(student.id))
    assert again.post("/api/onboarding/finish").status_code == 204
    assert again.delete("/api/me/deletion").json()["code"] == "deletion_not_requested"


def test_request_needs_a_recent_sign_in_and_the_nickname(state, student):
    wrong = student.browser.post("/api/me/deletion", json={"confirm": "peer"})
    assert wrong.json()["code"] == "confirmation_mismatch"
    set_proof(state.db, timedelta(minutes=6))
    assert ask(student.browser).status_code == 428
    assert student.browser.post("/api/me/export").status_code == 428
    assert not state.db.account_deletions.count_documents({})


def test_delete_now(state, student):
    state.db.user.update_one({"_id": student.id}, {"$unset": {"telegram_id": ""}})
    state.db.web_devices.update_many(
        {}, {"$set": {"members." + str(student.id): "email"}}
    )
    answer = delete_now(state, student.browser)
    assert answer.json()["state"] == "running"
    assert state.db.account_deletions.find_one()["status"] == "done"
    assert student.browser.get("/api/me").status_code == 401


def test_interrupted_job_resumes(state, student):
    state.s3.objects[FILES[0]] = b"photo"
    state.db.web_profiles.insert_one({"_id": student.id, "photo": FILES[0]})
    assert ask(student.browser).status_code == 201
    job = state.db.account_deletions.find_one()["_id"]
    state.s3.fail = 1
    finish(state, job)
    row = state.db.account_deletions.find_one()
    assert (row["status"], row["attempts"], row["error_code"]) == (
        "running",
        1,
        "ConnectionError",
    )
    assert row["steps"] == ["remember", "access"]
    assert row["next_attempt_at"] > now()
    assert student.browser.delete("/api/me/deletion").json()["code"] == (
        "deletion_in_progress"
    )
    finish(state, job)
    bot_done(state, job)
    assert state.db.account_deletions.find_one()["status"] == "done"
    assert FILES[0] not in state.s3.objects


def test_hydra_failure_changes_nothing(state, student):
    state.hydra = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(503)),
        base_url="https://hydra",
    )
    assert ask(student.browser).json()["code"] == "sessions_not_ended"
    assert not state.db.account_deletions.count_documents({})
    assert "deletion_locked_at" not in state.db.user.find_one({"_id": student.id})


@pytest.mark.parametrize(
    "collection,row,code",
    [
        ("web_card_orders", {"status": "reserved"}, "card_order_open"),
        (
            "web_card_orders",
            {"status": "cancelled", "needs_refund": True},
            "card_order_open",
        ),
        ("chat", {"chat_id": -5, "title": "Mine"}, "community_owner"),
        (
            "web_apps",
            {"_id": "a", "status": "approved", "name": "Mine"},
            "app_published",
        ),
        (None, {}, "global_admin"),
    ],
)
def test_blocked_cases(state, student, collection, row, code):
    if collection:
        owner = {"chat": "owner_id"}.get(collection, "owner")
        state.db[collection].insert_one({**row, owner: student.id})
    else:
        state.settings.global_admin_ids = str(student.id)
    answer = ask(student.browser)
    assert answer.status_code == 409
    assert answer.json()["code"] == "deletion_blocked"
    assert [b["code"] for b in answer.json()["blockers"]] == [code]
    assert student.browser.get("/api/me/deletion").json()["blockers"]
    assert not state.db.account_deletions.count_documents({})


def test_another_students_request_is_out_of_reach(state, student):
    add_student(state.db, "peer", 111)
    assert ask(student.browser).status_code == 201
    peer = sign_in(111)
    assert peer.get("/api/me/deletion").json()["state"] == "none"
    assert peer.delete("/api/me/deletion").status_code == 404
    assert ask(peer).json()["code"] == "confirmation_mismatch"
    assert peer.get("/api/admin/deletions").status_code == 403
    for method, path in (
        ("post", f"/api/admin/students/{student.id}/deletion"),
        ("delete", f"/api/admin/students/{student.id}/deletion"),
        ("post", "/api/admin/deletions/any/retry"),
    ):
        body = (
            {"reason": "not mine", "confirm": NICK}
            if method == "post"
            else {"reason": "not mine"}
        )
        if "retry" in path:
            body = {"reason": "not mine"}
        answer = peer.request(method.upper(), path, json=body)
        assert answer.status_code == 403, (path, answer.text)
    assert state.db.account_deletions.count_documents({"status": "scheduled"}) == 1


def test_an_administrator_processes_a_request_with_an_audit_entry(state, student):
    admin = add_student(state.db, "boss", 222)
    state.settings.global_admin_ids = str(admin)
    boss = sign_in(222)
    url = f"/api/admin/students/{student.id}/deletion"
    body = {"confirm": NICK, "reason": "Letter received"}
    assert boss.post(url, json={**body, "reason": ""}).status_code == 422
    answer = boss.post(url, json={**body, "immediately": True})
    assert answer.status_code == 422
    answer = boss.post(url, json=body)
    assert answer.json()["state"] == "scheduled"
    [item] = boss.get("/api/admin/deletions").json()["items"]
    assert (item["nickname"], item["source"]) == (NICK, "admin")
    assert item["student_id"] == str(student.id)
    assert state.db.admin_audit.find_one({"action": "student.deletion.request"})
    retried = boss.post(
        f"/api/admin/deletions/{item['id']}/retry", json={"reason": "again"}
    )
    assert retried.status_code == 204
    # A retry does not shorten the wait.
    assert state.db.account_deletions.find_one()["status"] == "scheduled"
    assert boss.request("DELETE", url, json={"reason": "Withdrawn"}).status_code == 204
    assert not state.db.account_deletions.count_documents({})


def test_restored_accounts_are_deleted_again(state, student):
    state.db.account_deletions.insert_one(
        {
            "_id": "old",
            "status": "done",
            "completed_at": now(),
            "subject_hash": subject_hash(student.id),
        }
    )
    rows = account_deletion.ledger(state.db)
    assert str(student.id) not in json.dumps(rows)
    assert account_deletion.replay(state.db, rows) == 1
    account_deletion.run_due(state)
    assert state.db.user.find_one({"nickname": NICK})["_id"] != student.id


def test_export_holds_own_data_only(state, student):
    uid, other = student.id, add_student(state.db, "peer", 111)
    state.s3.objects[FILES[0]] = b"jpeg"
    state.db.web_profiles.insert_one(
        {"_id": uid, "photo": FILES[0], "face_reference": "SEALED-TEMPLATE"}
    )
    state.db.delegated_messages.insert_many(
        [
            {
                "_id": "in",
                "from_user_id": other,
                "to_user_id": uid,
                "values": {"text": "PEER-WORDS"},
            },
            {
                "_id": "out",
                "from_user_id": uid,
                "to_user_id": other,
                "values": {"text": "my words"},
            },
        ]
    )
    state.db.app_api_keys.insert_one({"app_id": "x", "hash": "SECRET-HASH"})
    state.db.web_apps.insert_one(
        {"_id": "x", "owner": uid, "name": "Mine", "secret": "SECRET-VALUE"}
    )
    state.db.auth_passkeys.insert_one(
        {"_id": "pk", "subject": str(uid), "public_key": "PUBLIC", "label": "Laptop"}
    )
    answer = student.browser.post("/api/me/export")
    assert answer.status_code == 200, answer.text
    key = answer.json()["url"].split("files.invalid/")[1].split("?")[0]
    archive = zipfile.ZipFile(io.BytesIO(state.s3.objects[key]))
    assert archive.read("photos/profile.jpg") == b"jpeg"
    text = archive.read("data.json").decode()
    data = json.loads(text)
    assert data["account"]["nickname"] == NICK
    assert data["face_id"]["template_stored"] is True
    assert "my words" in text and "Laptop" in text
    for secret in ("SEALED-TEMPLATE", "PEER-WORDS", "SECRET", "PUBLIC", str(other)):
        assert secret not in text

    for _ in range(data_export.DAILY_EXPORTS - 1):
        assert student.browser.post("/api/me/export").status_code == 200
    limit = student.browser.post("/api/me/export")
    assert (limit.status_code, limit.json()["code"]) == (429, "export_limit")

    state.db.data_exports.update_many(
        {}, {"$set": {"created_at": now() - timedelta(days=2)}}
    )
    data_export.cleanup(state)
    assert [k for k in state.s3.objects if k.startswith("exports/")] == []
    assert not state.db.data_exports.count_documents({})


def publish(state, owner, manager):
    state.db.web_apps.insert_one(
        {
            "_id": "live",
            "owner": owner,
            "manager_ids": [manager],
            "name": "Live",
            "status": "approved",
            "client_id": "live-client",
            "mini": {"source": "hosted", "slug": "live"},
        }
    )
    state.db.mini_slugs.insert_one({"_id": "live", "app_id": "live"})
    state.db.web_widgets.insert_one({"app_id": "live", "key": "w"})


def test_an_owner_withdraws_a_published_app_without_an_administrator(state, student):
    publish(state, student.id, ObjectId())
    [found] = student.browser.get("/api/me/deletion").json()["blockers"]
    assert found["items"][0]["hosted"] is True
    url = "/api/me/deletion/apps/live/withdraw"
    assert student.browser.post(url, json={"confirm": "no"}).status_code == 422
    assert student.browser.post(url, json={"confirm": "live"}).status_code == 204
    assert not state.db.web_apps.count_documents({})
    assert not state.db.web_widgets.count_documents({})
    assert state.db.mini_slugs.find_one({"_id": "live"})
    assert state.db.retired_apps.find_one({"_id": "live"})
    assert any(u.endswith("live-client") for _, u in state.hydra_calls)
    assert ask(student.browser).status_code == 201


def test_a_manager_accepts_an_app(state, student):
    manager = add_student(state.db, "peer", 111)
    publish(state, student.id, manager)
    url = "/api/me/deletion/apps/live/handover"
    assert student.browser.post(url, json={"manager": NICK}).status_code == 422
    peer = sign_in(111)
    accept = "/api/me/app-handovers/live/accept"
    assert peer.post(accept).status_code == 404
    assert student.browser.post(url, json={"manager": "peer"}).status_code == 204
    assert peer.get("/api/me/app-handovers").json()["items"][0]["owner"] == NICK
    assert peer.post(accept).status_code == 204
    assert state.db.web_apps.find_one()["owner"] == manager
    assert ask(student.browser).status_code == 201


def test_a_sole_owner_releases_a_community(state, student):
    state.db.chat.insert_one({"community_id": "c", "owner_id": student.id})
    url = "/api/me/deletion/communities/c/release"
    assert student.browser.post(url).status_code == 204
    assert ask(student.browser).status_code == 201


def test_a_deletion_stuck_for_a_day_is_visible(state, student, caplog, monkeypatch):
    sent = []
    state.settings.smtp_host = "mail.invalid"
    monkeypatch.setattr(
        "web21.onboarding.deliver", lambda _, *message: sent.append(message)
    )
    assert ask(student.browser).status_code == 201
    assert account_deletion.stuck(state.db) == []
    state.db.account_deletions.update_one(
        {},
        {
            "$set": {
                "scheduled_for": now() - timedelta(days=2),
                "next_attempt_at": now() + timedelta(hours=1),
            }
        },
    )
    admin = add_student(state.db, "boss", 222)
    state.settings.global_admin_ids = str(admin)
    sent.clear()
    account_deletion.run_due(state)
    account_deletion.run_due(state)
    assert "stuck" in caplog.text
    # One mail a day, to the administrator.
    assert [(to, subject) for to, subject, _ in sent] == [
        ("boss", "21ID: account deletions are stuck")
    ]
    [item] = sign_in(222).get("/api/admin/deletions").json()["items"]
    assert item["stuck"] is True


@pytest.fixture
def host(state, monkeypatch):
    """A fake app host: `status` is what it answers to the erasure."""
    fake = SimpleNamespace(status=503, calls=[])
    state.settings.mini_host_url = "https://host.invalid"
    state.settings.host_internal_token = "token"
    state.settings.mini_runtime_token = "token"

    def request(method, url, **_):
        fake.calls.append((method, url))
        return httpx.Response(fake.status, request=httpx.Request(method, url))

    monkeypatch.setattr(mini_hosting.httpx, "request", request)
    monkeypatch.setattr(mini_hosting.httpx, "post", lambda *a, **k: None)
    return fake


def due(state):
    past = now() - timedelta(seconds=1)
    state.db.retired_apps.update_many({}, {"$set": {"next_attempt_at": past}})
    state.db.account_deletions.update_many({}, {"$set": {"next_attempt_at": past}})
    account_deletion.run_due(state)


def test_a_withdrawn_app_is_retried_until_the_host_confirms(state, student, host):
    publish(state, student.id, ObjectId())
    url = "/api/me/deletion/apps/live/withdraw"
    assert student.browser.post(url, json={"confirm": "Live"}).status_code == 204
    assert state.db.retired_apps.find_one()["attempts"] == 1
    host.status = 204
    due(state)
    assert not state.db.retired_apps.count_documents({})
    assert host.calls[-1] == ("DELETE", "https://host.invalid/internal/apps/live")


@pytest.mark.parametrize("refusal", [500, 401, 404])
def test_deletion_is_unfinished_until_the_host_confirms(state, student, host, refusal):
    publish(state, student.id, ObjectId())
    state.db.web_apps.update_one({}, {"$set": {"status": "suspended"}})
    state.db.user.update_one({"_id": student.id}, {"$unset": {"telegram_id": ""}})
    state.db.web_devices.update_many(
        {}, {"$set": {"members." + str(student.id): "email"}}
    )
    host.status = refusal
    assert delete_now(state, student.browser).status_code == 201
    job = state.db.account_deletions.find_one()
    assert (job["status"], job["error_code"]) == ("running", "host_erasure_pending")
    row = state.db.retired_apps.find_one()
    # "live" is not a UUID, so the host's 404 is final.
    assert row["manual"] is (refusal == 404)
    host.status = 204
    calls = len(host.calls)
    due(state)
    if refusal == 404:
        # Not asked again; the operator erases it and removes the row.
        assert len(host.calls) == calls
        assert account_deletion.unerased(state.db)
        state.db.retired_apps.delete_one({"_id": row["_id"]})
        due(state)
    assert not state.db.retired_apps.count_documents({})
    assert state.db.account_deletions.find_one()["status"] == "done"


def test_a_suspension_never_erases_the_app(state, student, host):
    """An erased id can never be used again."""
    admin = add_student(state.db, "boss", 222)
    state.settings.global_admin_ids = str(admin)
    boss, key = sign_in(222), str(uuid4())
    state.db.web_apps.insert_one(
        {
            "_id": key,
            "owner": student.id,
            "name": "Live",
            "status": "approved",
            "url": "https://live.invalid",
            "domain": "live.invalid",
            "redirect_uri": "https://live.invalid/cb",
            "scopes": ["openid"],
            "client_id": "live-client",
            "mini": {"source": "hosted", "slug": "live"},
        }
    )
    answer = boss.post(f"/api/admin/apps/{key}/suspend", json={"reason": "abuse"})
    assert answer.status_code == 200, answer.text
    assert state.db.web_apps.find_one()["status"] == "suspended"
    due(state)
    assert not state.db.retired_apps.count_documents({})
    assert not [c for c in host.calls if c[0] == "DELETE"]


class NoMailRights:
    """The database while the role lacks the collections of app mail."""

    def __init__(self, db):
        self.db = db

    def __getitem__(self, name):
        if not name.startswith("app_mail"):
            return self.db[name]

        class Denied:
            def __getattr__(self, _):
                def refuse(*args, **kwargs):
                    raise OperationFailure("not authorized", 13)

                return refuse

        return Denied()

    def __getattr__(self, name):
        if name.startswith("app_mail"):
            return self[name]
        return getattr(self.db, name)


def test_a_deletion_ends_without_rights_on_mail_and_returns_to_it(
    state, student, caplog
):
    uid, db = student.id, state.db
    db.web_apps.insert_one({"_id": "own", "owner": uid, "name": "A", "status": "draft"})
    db.app_mail_invites.insert_many(
        [
            {"_id": "1", "app_id": "theirs", "inviter_id": uid, "email": "x@y.zz"},
            {"_id": "2", "app_id": "own", "inviter_id": ObjectId(), "email": "x@y.zz"},
            {"_id": "3", "app_id": "theirs", "inviter_id": ObjectId()},
        ]
    )
    db.app_mail_queue.insert_one(
        {"_id": "1:1", "app_id": "theirs", "recipient_id": uid}
    )
    assert ask(student.browser).status_code == 201
    job = db.account_deletions.find_one()["_id"]
    state.db = NoMailRights(db)
    finish(state, job)
    bot_done(state, job)
    row = db.account_deletions.find_one({"_id": job})
    assert row["status"] == "done" and not db.web_apps.count_documents({})
    assert row["mail_pending"] == uid and "mail" in caplog.text
    # Still refused: kept for the next time.
    account_deletion.run_due(state)
    assert db.account_deletions.find_one({"_id": job})["mail_pending"] == uid

    state.db = db
    account_deletion.run_due(state)
    assert [r["_id"] for r in db.app_mail_invites.find()] == ["3"]
    assert not db.app_mail_queue.count_documents({})
    assert "mail_pending" not in db.account_deletions.find_one({"_id": job})
    assert str(uid) not in everything(state)
