"""Operator-only campus configuration and application review."""

import argparse
import re
from uuid import UUID

import httpx
from pymongo import MongoClient

from .apps import approve, set_security_review
from .cards import configure, indexes
from .config import Settings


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
    tribe = commands.add_parser("tribe")
    tribe.add_argument("campus")
    tribe.add_argument("name")
    tribe.add_argument("logo")
    tribe.add_argument("nicknames", nargs="+")
    administrator = commands.add_parser("adm")
    administrator.add_argument("nickname")
    args = parser.parse_args()
    cfg = Settings()
    with MongoClient(cfg.mongo_uri) as client:
        db = client[cfg.mongo_db]
        indexes(db)
        match args.command:
            case "wave":
                if (
                    not re.fullmatch("[A-Z]{3}", args.code)
                    or not 0 <= args.number <= 999
                ):
                    parser.error("Expected uppercase three-letter code and wave 0-999")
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
            case "requests":
                for row in db.web_apps.find(
                    {"status": {"$in": ["pending", "approving"]}}
                ):
                    print(row)
            case "approve":
                with httpx.Client(base_url=cfg.hydra_admin) as hydra:
                    approve(db, hydra, str(args.id))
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
