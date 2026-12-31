"""Operator-only campus configuration and application review."""

import argparse
import json
import re
from uuid import UUID

import httpx
from bson import ObjectId
from pymongo import MongoClient

from . import physical, sync_clients
from .apps import approve, set_security_review
from .cards import configure, indexes
from .config import Settings
from .mini_apps import reserve_slug


def _reviewed_object_id(value):
    if not ObjectId.is_valid(value):
        raise argparse.ArgumentTypeError("Expected a Mongo ObjectId")
    return str(ObjectId(value))


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    wave = commands.add_parser("wave")
    wave.add_argument("campus")
    wave.add_argument("code")
    wave.add_argument("wave")
    wave.add_argument("number", type=int)
    commands.add_parser("requests")
    for name in ("approve", "reject"):
        commands.add_parser(name).add_argument("id", type=UUID)
    security = commands.add_parser("security-review")
    security.add_argument("id", type=UUID)
    security.add_argument("state", choices=("passed", "revoke"))
    directory = commands.add_parser(
        "directory", help="give our own app the reserved short name `directory`"
    )
    directory.add_argument("id", type=UUID)
    tribe = commands.add_parser("tribe")
    tribe.add_argument("campus")
    tribe.add_argument("name")
    tribe.add_argument("logo")
    tribe.add_argument("nicknames", nargs="+")
    administrator = commands.add_parser("adm")
    administrator.add_argument("nickname")
    legacy = commands.add_parser("legacy-physical-numbers")
    legacy.add_argument(
        "--ids", nargs="+", type=_reviewed_object_id, help="Explicit reviewed ObjectIds"
    )
    legacy.add_argument("--apply", action="store_true")
    legacy.add_argument("--confirm", choices=("UNSET_LEGACY_NUMBERS",))
    args = parser.parse_args()
    if args.command == "legacy-physical-numbers":
        if args.apply and not args.confirm:
            parser.error("--apply requires --ids and --confirm UNSET_LEGACY_NUMBERS")
        if args.confirm and not args.apply:
            parser.error("--confirm requires --apply")
    cfg = Settings()
    with MongoClient(cfg.mongo_uri, tz_aware=True) as client:
        db = client[cfg.mongo_db]
        if args.command == "legacy-physical-numbers":
            keys = list(dict.fromkeys(args.ids)) if args.ids else None
            candidates = physical.legacy_unpaid_numbers(db, keys=keys)
            report = {
                "eligible": len(candidates),
                "candidate_ids": [candidate["id"] for candidate in candidates],
            }
            if args.apply:
                if keys is None:
                    parser.error(
                        "--apply requires --ids and --confirm UNSET_LEGACY_NUMBERS"
                    )
                report["modified"] = physical.unset_legacy_numbers(
                    db, keys, dry_run=False
                )
            print(json.dumps(report))
            return
        indexes(db)
        match args.command:
            case "wave":
                if (
                    not re.fullmatch("[A-Z]{3}", args.code)
                    or not 1 <= args.number <= 999
                ):
                    parser.error("Expected uppercase three-letter code and wave 1-999")
                configure(db, args.campus, args.code, args.wave, args.number)
            case "adm":
                user = db.user.find_one(
                    {"nickname": args.nickname, "is_verified": True}
                )
                if not user or db.web_cards.find_one({"_id": user["_id"]}):
                    parser.error("Expected a verified student without an issued card")
                db.web_adm.update_one(
                    {"_id": user["_id"]}, {"$set": {"adm": True}}, upsert=True
                )
            case "tribe":
                if not args.logo.startswith("https://"):
                    parser.error("Expected HTTPS logo")
                members = [
                    u["_id"]
                    for u in db.user.find(
                        {
                            "campus.short_name": args.campus,
                            "nickname": {"$in": args.nicknames},
                            "is_verified": True,
                        }
                    )
                ]
                if len(members) != len(set(args.nicknames)):
                    parser.error("Unknown campus member")
                db.web_tribes.update_many(
                    {"campus": args.campus}, {"$pull": {"members": {"$in": members}}}
                )
                db.web_tribes.update_one(
                    {"campus": args.campus, "name": args.name},
                    {
                        "$set": {"logo": args.logo},
                        "$addToSet": {"members": {"$each": members}},
                    },
                    upsert=True,
                )
            case "directory":
                row = db.web_apps.find_one({"_id": str(args.id), "status": "approved"})
                if not row or (row.get("mini") or {}).get("source") != "hosted":
                    parser.error("Expected an approved app that is hosted here")
                if not reserve_slug(db, "directory", str(args.id)):
                    parser.error("Another app holds this name")
                db.web_apps.update_one(
                    {"_id": str(args.id)}, {"$set": {"mini.slug": "directory"}}
                )
                sync_clients.mark(db, str(args.id))
            case "requests":
                for row in db.web_apps.find(
                    {"status": {"$in": ["pending", "approving"]}}
                ):
                    print(row)
            case "approve":
                with httpx.Client(base_url=cfg.hydra_admin) as hydra:
                    approve(db, hydra, str(args.id), settings=cfg)
            case "security-review":
                with httpx.Client(base_url=cfg.hydra_admin) as hydra:
                    set_security_review(hydra, str(args.id), args.state == "passed")
            case "reject":
                db.web_apps.update_one(
                    {"_id": str(args.id), "status": "pending"},
                    {"$set": {"status": "rejected"}},
                )


if __name__ == "__main__":
    main()
