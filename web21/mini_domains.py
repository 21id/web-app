"""Custom domains of hosted mini-apps: claim, DNS proof, re-checks."""

import asyncio
import logging
import re
import secrets
from datetime import timedelta
from uuid import UUID

import dns.exception
import dns.resolver
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field
from pymongo.errors import DuplicateKeyError

from . import developers, mini_apps, security_events, sync_clients
from .apps import LABEL
from .developers import Problem
from .onboarding import limited
from .sessions import now

router = APIRouter(prefix="/api")
MAX_PER_APP = 5
REMOVE_AFTER = timedelta(days=7)
RECHECK = timedelta(days=1)
# A little under the hour between two rounds, so that no round skips a failing domain.
RECHECK_FAILING = timedelta(minutes=50)
# Without its TXT proof for this long, a domain is no longer a sign-in address. Both must hold:
# silent DNS confirms nothing, and one miss a day after another is not a day of misses.
UNREGISTER_AFTER = timedelta(days=1)
MIN_MISSING = 12
# Second-level labels that form public suffixes under country domains (co.uk, com.uz).
GENERIC = frozenset("ac co com edu gov in info int mil ne net or org sch".split())


def normalize(settings, value):
    """The domain in lower-case ASCII, or a refusal."""
    refused = Problem(422, "domain_not_allowed", "This domain cannot be connected")
    try:
        domain = value.strip().rstrip(".").encode("idna").decode().lower()
    except UnicodeError:
        raise refused from None
    labels = domain.split(".")
    if (
        len(domain) > 253
        or len(labels) < 2
        or not all(re.fullmatch(LABEL, label) for label in labels)
        or not re.fullmatch(r"[a-z]{2,63}|xn--[a-z0-9-]+", labels[-1])
        or (len(labels) == 2 and len(labels[1]) == 2 and labels[0] in GENERIC)
        # The school's names, under any top-level domain.
        or "21-school" in labels[:-1]
        or any(
            domain == zone or domain.endswith("." + zone)
            for zone in ("21id.uz", settings.mini_hosting_domain)
        )
    ):
        raise refused
    return domain


def lookup(name, kind):
    """Record values, empty when the name has none; None when DNS does not answer."""
    try:
        answer = dns.resolver.resolve(name, kind, lifetime=3)
    except dns.resolver.NXDOMAIN, dns.resolver.NoAnswer:
        return []
    except dns.exception.DNSException:
        return None
    if kind == "TXT":
        return [b"".join(r.strings).decode(errors="replace") for r in answer]
    return [r.to_text() for r in answer]


def target(settings, slug):
    return f"{slug}.{settings.mini_hosting_domain}"


def addresses(settings, slug):
    configured = [
        ip.strip() for ip in settings.mini_apps_host_ips.split(",") if ip.strip()
    ]
    return configured or lookup(target(settings, slug), "A") or []


def view(settings, row, slug, expected=None):
    return {
        "domain": row["domain"],
        "status": row["status"],
        "txt_name": "_21id." + row["domain"],
        "txt_value": "21id-verify=" + row["token"],
        "cname_target": target(settings, slug),
        "a_records": expected if expected is not None else addresses(settings, slug),
        "error": row.get("error"),
        "checked_at": row.get("checked_at"),
        "verified_at": row.get("verified_at"),
    }


def check(state, row, slug):
    """Update one domain from DNS. Returns the row, or None when it was removed."""
    db = state.db
    name = row["domain"]
    expected = addresses(state.settings, slug)
    found = lookup(name, "A")
    proofs = lookup("_21id." + name, "TXT")
    silent = proofs is None
    proofs = proofs or []
    proven = "21id-verify=" + row["token"] in proofs
    error = None
    if not proven:
        error = "txt_missing"
    elif not found or not set(found) <= set(expected):
        error = "dns_mismatch"
    else:
        holder = db.mini_domains.find_one(
            {"verified_domain": name, "_id": {"$ne": row["_id"]}}
        )
        if holder and "21id-verify=" + holder["token"] in proofs:
            error = "domain_taken"
        elif holder:
            remove_domain(db, holder, "replaced")
    stamp = now()
    values: dict = {"checked_at": stamp, "error": error}
    unset = {}
    if not error:
        values |= {"status": "verified", "verified_at": stamp, "verified_domain": name}
        unset["failing_since"] = ""
    elif row.get("verified_at"):
        since = row.get("failing_since") or stamp
        if stamp - since >= REMOVE_AFTER:
            remove_domain(db, row, "failing")
            return None
        values |= {"status": "failing", "failing_since": since}
        if not proven and not silent:
            missing = row.get("proof_missing_since") or stamp
            checks = row.get("proof_missing_checks", 0) + 1
            values |= {"proof_missing_since": missing, "proof_missing_checks": checks}
            if stamp - missing >= UNREGISTER_AFTER and checks >= MIN_MISSING:
                values["unregistered"] = True
    if proven:
        lost = ("proof_missing_since", "proof_missing_checks", "unregistered")
        unset |= dict.fromkeys(lost, "")
    try:
        db.mini_domains.update_one(
            {"_id": row["_id"]},
            {"$set": values, **({"$unset": unset} if unset else {})},
        )
    except DuplicateKeyError:
        raise Problem(409, "domain_taken", "Another app uses this domain") from None
    result = {**{k: v for k, v in row.items() if k not in unset}, **values}
    if (not error and row["status"] == "pending") or (
        row.get("unregistered") != result.get("unregistered")
    ):
        sync_clients.mark(db, row["app_id"])
    return result


def remove_domain(db, row, reason):
    """Removal nobody asked for is recorded for the app's owner."""
    db.mini_domains.delete_one({"_id": row["_id"]})
    sync_clients.mark(db, row["app_id"])
    app = db.web_apps.find_one({"_id": row["app_id"]}, {"owner": 1}) or {}
    security_events.write(
        db,
        action="mini.domain.removed",
        subject_id=app.get("owner"),
        meta={"app_id": row["app_id"], "domain": row["domain"], "reason_code": reason},
    )


def hosted(request, key):
    row = developers.own(request, key)
    mini = row.get("mini")
    if not mini or mini["source"] != "hosted":
        raise Problem(409, "not_hosted", "Only hosted apps have custom domains")
    return row, mini["slug"]


class Domain(BaseModel):
    model_config = ConfigDict(extra="forbid")
    domain: str = Field(min_length=1, max_length=253)


@router.get("/apps/{key}/domains")
def list_domains(key: UUID, request: Request):
    row, slug = hosted(request, key)
    state = request.app.state
    expected = addresses(state.settings, slug)
    return {
        "items": [
            view(state.settings, domain, slug, expected)
            for domain in state.db.mini_domains.find({"app_id": row["_id"]})
        ]
    }


@router.post("/apps/{key}/domains")
def add(key: UUID, payload: Domain, request: Request):
    row, slug = hosted(request, key)
    state = request.app.state
    db = state.db
    name = normalize(state.settings, payload.domain)
    existing = db.mini_domains.find_one({"app_id": row["_id"], "domain": name})
    if existing:
        return view(state.settings, existing, slug)
    if db.mini_domains.count_documents({"app_id": row["_id"]}) >= MAX_PER_APP:
        raise Problem(409, "domain_limit", "Remove a domain first")
    record = {
        "_id": secrets.token_hex(16),
        "domain": name,
        "app_id": row["_id"],
        "token": secrets.token_urlsafe(24),
        "status": "pending",
        "created_at": now(),
        "verified_at": None,
    }
    try:
        db.mini_domains.insert_one(record)
    except DuplicateKeyError:
        record = db.mini_domains.find_one({"app_id": row["_id"], "domain": name})
    developers.audit(request, "app.domain.add", row["_id"])
    return view(state.settings, record, slug)


def owned_domain(db, app_id, name):
    record = db.mini_domains.find_one({"domain": name.lower(), "app_id": app_id})
    if not record:
        raise Problem(404, "domain_not_found", "Domain not found")
    return record


@router.post("/apps/{key}/domains/{domain}/verify")
def verify(key: UUID, domain: str, request: Request):
    row, slug = hosted(request, key)
    state = request.app.state
    record = owned_domain(state.db, row["_id"], domain)
    limited(state, f"domain-verify:{row['_id']}:{record['domain']}", 5)
    result = check(state, record, slug)
    sync_clients.sync_client(state, row["_id"])
    if not result:
        raise Problem(404, "domain_not_found", "Domain not found")
    developers.audit(request, "app.domain.verify", row["_id"])
    mini_apps.notify_host(state)
    return view(state.settings, result, slug)


@router.delete("/apps/{key}/domains/{domain}", status_code=204)
def remove(key: UUID, domain: str, request: Request):
    row = developers.own(request, key)
    state = request.app.state
    record = owned_domain(state.db, row["_id"], domain)
    state.db.mini_domains.delete_one({"_id": record["_id"], "app_id": row["_id"]})
    sync_clients.mark(state.db, row["_id"])
    sync_clients.sync_client(state, row["_id"])
    developers.audit(request, "app.domain.remove", row["_id"])
    mini_apps.notify_host(state)


def reverify(state):
    """Check what is due, failing domains every hour; drop stale unproven claims."""
    db = state.db
    db.mini_domains.delete_many(
        {"verified_at": None, "created_at": {"$lte": now() - REMOVE_AFTER}}
    )
    changed = False
    due = {
        "verified_at": {"$ne": None},
        "$or": [
            {"checked_at": {"$lte": now() - RECHECK}},
            {"status": "failing", "checked_at": {"$lte": now() - RECHECK_FAILING}},
        ],
    }
    for row in list(db.mini_domains.find(due).limit(500)):
        app = mini_apps.mini_app(db, row["app_id"])
        if app:
            result = check(state, row, app["mini"]["slug"])
            changed = changed or not result or result["status"] != row["status"]
    if changed:
        mini_apps.notify_host(state)


async def reverify_loop(state, stopped):
    while not stopped.is_set():
        try:
            await asyncio.wait_for(stopped.wait(), timeout=3600)
        except TimeoutError:
            try:
                await asyncio.to_thread(reverify, state)
            except Exception:
                logging.getLogger(__name__).exception("Domain re-check failed")
