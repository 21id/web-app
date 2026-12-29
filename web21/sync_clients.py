"""Keep OAuth clients equal to the addresses their apps are really served from.

Usage: `uv run python -m web21.sync_clients [--app <id>] [--apply]` with the web-app's
MONGO_URI, MONGO_DB and HYDRA_ADMIN. Without --apply nothing is written. The command only
adds missing addresses and permissions; it never removes one.
"""

import argparse
import asyncio
import logging
from types import SimpleNamespace
from uuid import uuid4

import httpx
from pymongo import MongoClient

from .apps import active_domains, client_definition, client_path, synced_fields

RETRY_SECONDS = 60
FIELDS = ("redirect_uris", "allowed_cors_origins", "scope")
logger = logging.getLogger(__name__)


def mark(db, app_id):
    """Ask for a sync. The value changes each time, so a later request is not lost."""
    db.web_apps.update_one({"_id": app_id}, {"$set": {"client_sync": str(uuid4())}})


def targets(state, row):
    """(name, client id, wanted values) of the clients this app has now."""
    domains = active_domains(state.db, row["_id"])
    found = []
    if row["status"] == "approved" and row.get("client_id"):
        found.append(("live", row["client_id"], False))
    if row.get("test_enabled") and row.get("test_client_id"):
        found.append(("test", row["test_client_id"], True))
    return [
        (
            name,
            key,
            synced_fields(
                client_definition(row, key, state.settings, domains, draft=draft)
            ),
        )
        for name, key, draft in found
    ]


def difference(hydra, client_id, wanted, known):
    """What to write; None when Hydra has no such client.

    Only values this module added itself (`known`) are ever dropped, so an address an
    operator entered by hand stays.
    """
    response = hydra.get(client_path(client_id))
    if response.status_code == 404:
        return None
    stored = synced_fields(response.raise_for_status().json())
    changed = {}
    for field in FIELDS:
        ours = known.get(field, [])
        kept = [v for v in stored[field] if v in wanted[field] or v not in ours]
        values = [*kept, *(v for v in wanted[field] if v not in kept)]
        if values != stored[field]:
            changed[field] = values
    return changed


def apply(hydra, client_id, changed):
    """PATCH, because PUT would drop the review mark in the client's metadata."""
    if changed:
        operations = [
            {
                "op": "add",
                "path": "/" + field,
                "value": " ".join(values) if field == "scope" else values,
            }
            for field, values in changed.items()
        ]
        hydra.patch(client_path(client_id), json=operations).raise_for_status()


def sync_client(state, app_id):
    """Apply a requested sync. False leaves the request for the retry loop."""
    row = state.db.web_apps.find_one({"_id": app_id, "client_sync": {"$exists": True}})
    if not row:
        return True
    known = row.get("client_addresses") or {}
    try:
        for name, key, wanted in targets(state, row):
            changed = difference(state.hydra, key, wanted, known.get(name, {}))
            if changed is None:
                logger.warning("OAuth client %s does not exist", key)
                continue
            apply(state.hydra, key, changed)
            known = {**known, name: wanted}
            state.db.web_apps.update_one(
                {"_id": app_id}, {"$set": {"client_addresses." + name: wanted}}
            )
    except httpx.HTTPError, ValueError:
        logger.warning("OAuth client of app %s was not updated", app_id)
        return False
    state.db.web_apps.update_one(
        {"_id": app_id, "client_sync": row["client_sync"]},
        {"$unset": {"client_sync": ""}},
    )
    return True


def sync_pending(state):
    waiting = state.db.web_apps.find({"client_sync": {"$exists": True}}, {"_id": 1})
    for row in list(waiting.limit(100)):
        if not sync_client(state, row["_id"]):
            # Hydra is probably down; the next round tries again.
            return


async def sync_loop(state, stopped):
    while not stopped.is_set():
        try:
            await asyncio.wait_for(stopped.wait(), timeout=RETRY_SECONDS)
        except TimeoutError:
            try:
                await asyncio.to_thread(sync_pending, state)
            except Exception:
                logger.exception("OAuth client sync failed")


def run(state, app_id, write):
    """Show, or with `write` add, what existing clients lack. Returns the exit code."""
    query = {"$or": [{"status": "approved"}, {"test_enabled": True}]}
    rows = list(
        state.db.web_apps.find({**query, **({"_id": app_id} if app_id else {})})
    )
    if app_id and not rows:
        print(f"no app {app_id} with an active client")
        return 1
    failed = False
    for row in rows:
        for name, key, wanted in targets(state, row):
            try:
                changed = difference(state.hydra, key, wanted, {})
                if changed is None:
                    print(f"{row['name']} ({name} {key}): no such client in Hydra")
                    continue
                if write:
                    apply(state.hydra, key, changed)
                    state.db.web_apps.update_one(
                        {"_id": row["_id"]},
                        {"$set": {"client_addresses." + name: wanted}},
                    )
            except (httpx.HTTPError, ValueError) as error:
                failed = True
                print(f"{row['name']} ({name} {key}): failed, {type(error).__name__}")
                continue
            for field, values in changed.items():
                print(f"{row['name']} ({name} {key}) {field}: {' '.join(values)}")
    print("done" if write else "dry run; pass --apply to write the listed values")
    return int(failed)


def main():
    from .config import Settings

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", help="only this app id")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    settings = Settings()
    with (
        MongoClient(settings.mongo_uri, tz_aware=True) as mongo,
        httpx.Client(base_url=settings.hydra_admin, timeout=10) as hydra,
    ):
        state = SimpleNamespace(
            db=mongo[settings.mongo_db], hydra=hydra, settings=settings
        )
        raise SystemExit(run(state, args.app, args.apply))


if __name__ == "__main__":
    main()
