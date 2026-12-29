"""Give every community `visibility` and `telegram_link` from its older fields.

Usage: `uv run python -m web21.migrate_communities [--later-changes | --rollback RUN_ID]
[--apply]` with the web-app's MONGO_URI and MONGO_DB. Without --apply nothing is
written, in every mode. The report names communities by id and title and never prints
a link.

--later-changes, right after the deploy: finds rows whose older fields an owner changed
in the previous release after they were migrated. It exits with 1 while something is
left to apply. A community hidden there becomes private whatever else changed; other
choices are applied only to rows nobody has edited in the new release.

--rollback, after the new release is stopped and before the previous one starts: removes
the new fields again. The older fields are changed in one case only: a community whose
visibility was changed to private in the new release is also hidden there. So is a
private one whose choice cannot be traced to the migration.

The report group `link_newly_visible` names communities that become public with a
Telegram link the old portal did not list. Check them before --apply.
"""

import argparse
import json
import sys
from collections import Counter
from uuid import uuid4

from pymongo import MongoClient

from .communities import link_kind, public_permalink
from .config import Settings
from .sessions import now

OLD = ("is_public", "listed", "public_url", "join_link")
GROUPS = (
    "made_public",
    "made_private",
    "listed_but_private",
    "public_without_link",
    "link_newly_visible",
    "invalid_link",
    "duplicate_chat_id",
    "same_link",
    "same_title",
    "skipped",
    "changed_after_migration",
)


def convert(old):
    """The new fields for the older ones."""
    public = old["is_public"] is True
    link = public_permalink(old["public_url"]) or public_permalink(old["join_link"])
    if not link and not public and link_kind(old["join_link"]) == "invite":
        link = old["join_link"]
    return {"visibility": "public" if public else "private", "telegram_link": link}


def named(row, **extra):
    return {"id": row.get("community_id"), "title": row.get("title"), **extra}


def repeated(rows, values):
    """Rows sharing one of their `values(row)` with another row."""
    count = Counter(value for row in rows for value in values(row))
    return [named(row) for row in rows if any(count[v] > 1 for v in values(row))]


def plan(db):
    """Rows to convert, and the report. Reads only."""
    report = {group: [] for group in GROUPS}
    rows = list(db.chat.find().sort("_id", 1))
    chats = Counter(r["chat_id"] for r in rows if r.get("chat_id") is not None)
    changes = []
    for row in rows:
        if chats[row.get("chat_id")] > 1:
            report["duplicate_chat_id"].append(named(row, chat_id=row["chat_id"]))
            continue
        if "visibility" in row or "visibility_migrated" in row:
            if later(row):
                report["changed_after_migration"].append(named(row))
            continue
        if not row.get("community_id"):
            report["skipped"].append(named(row, reason="no community_id"))
            continue
        if "telegram_link" in row:
            report["skipped"].append(named(row, reason="telegram_link already set"))
            continue
        old = {field: row.get(field) for field in OLD}
        new = convert(old)
        changes.append((row, old, new))
        public = new["visibility"] == "public"
        report["made_public" if public else "made_private"].append(named(row))
        if public and not new["telegram_link"]:
            report["public_without_link"].append(named(row))
        # The old portal showed `public_url` of the communities it listed, no other link.
        link = new["telegram_link"]
        shown = old["listed"] is not False and link == old["public_url"]
        if public and link and not shown:
            report["link_newly_visible"].append(named(row, link=link_kind(link)))
        # What the portal listed until now.
        if not public and (
            old["listed"] is True
            or (old["listed"] is None and public_permalink(old["public_url"]))
        ):
            report["listed_but_private"].append(named(row))
        if (old["public_url"] and not public_permalink(old["public_url"])) or (
            old["join_link"] and not link_kind(old["join_link"])
        ):
            report["invalid_link"].append(named(row))
    converted = [row for row, *_ in changes]
    report["same_link"] = repeated(
        converted, lambda r: {r[f] for f in ("public_url", "join_link") if r.get(f)}
    )
    report["same_title"] = repeated(
        converted, lambda r: {r["title"].casefold()} if r.get("title") else set()
    )
    return changes, report


def apply(db, changes):
    """Write planned rows that nobody has changed since they were read."""
    run_id, at = str(uuid4()), now()
    applied, changed = 0, []
    for row, old, new in changes:
        written = db.chat.update_one(
            {
                "_id": row["_id"],
                **dict.fromkeys(
                    ("visibility", "telegram_link", "visibility_migrated"),
                    {"$exists": False},
                ),
                **old,
            },
            {
                "$set": {
                    **new,
                    "visibility_migrated": {"from": old, "at": at, "run_id": run_id},
                }
            },
        ).modified_count
        if written:
            applied += 1
        else:
            changed.append(named(row))
    return {"run_id": run_id, "applied": applied, "changed_meanwhile": changed}


def older(row):
    return {field: row.get(field) for field in OLD}


def untouched(row):
    """Whether the new fields are still what the migration wrote."""
    migrated = row.get("visibility_migrated")
    if not migrated:
        return False
    now_set = {field: row.get(field) for field in ("visibility", "telegram_link")}
    return now_set == convert(migrated["from"]) and not row.get("logo")


def later(row):
    """What an owner chose in the previous release after the migration.

    Returns (report group, new fields), or None when nothing that counts has changed.
    """
    migrated = row.get("visibility_migrated")
    if not migrated:
        return None
    before, wanted = convert(migrated["from"]), convert(older(row))
    if wanted == before:
        return None
    if wanted["visibility"] == "private" and row.get("visibility") == "public":
        # Hiding wins even over edits: a link somebody set stays, for members only.
        kept = wanted if untouched(row) else {"visibility": "private"}
        return "still_public", kept
    if untouched(row):
        return "to_apply", wanted
    return "edited_in_new_portal", None


def later_changes(db, *, write=False):
    result = {"still_public": [], "to_apply": [], "edited_in_new_portal": []}
    migrated = {"visibility_migrated": {"$exists": True}}
    for row in db.chat.find(migrated).sort("_id", 1):
        found = later(row)
        if not found:
            continue
        group, values = found
        if write and values:
            seen = {f: row.get(f) for f in ("visibility", "telegram_link", *OLD)}
            if not db.chat.update_one(
                {"_id": row["_id"], **seen},
                {"$set": {**values, "visibility_migrated.from": older(row)}},
            ).modified_count:
                continue  # Edited this moment; the next run looks at it again.
        result[group].append(named(row))
    return result


def apply_later(db):
    return later_changes(db, write=True)


def exposed(row):
    """Whether the previous release would show this community to everyone."""
    return (
        row.get("is_public") is True
        or row.get("listed") is True
        or (row.get("listed") is None and bool(public_permalink(row.get("public_url"))))
    )


def made_private(db, row):
    """Whether rollback has to hide this private community in the older fields too.

    Not when it is private only because the migration made it so. A row the migration
    did not write cannot be told apart and stays private.
    """
    migrated = row.get("visibility_migrated")
    if not migrated or convert(migrated["from"])["visibility"] != "private":
        return True
    # Private before and after: only the record of a choice tells.
    return bool(
        db.admin_audit.find_one(
            {
                "action": "community.visibility",
                "target": row.get("community_id"),
                "before_visibility": "public",
                "after_visibility": "private",
                "at": {"$gte": migrated["at"]},
            }
        )
    )


def rollback(db, run_id, *, write=False):
    """Remove the new fields of one run, except from rows edited since."""
    result = {"kept_private": [], "restored": [], "edited": []}
    # First, for every run: what was made private must not come back.
    for row in db.chat.find({"visibility": "private"}).sort("_id", 1):
        if not exposed(row) or not made_private(db, row):
            continue
        if write:
            db.chat.update_one(
                {"_id": row["_id"], "visibility": "private"},
                {"$set": {"is_public": False, "listed": False}},
            )
        result["kept_private"].append(named(row))
    for row in db.chat.find({"visibility_migrated.run_id": run_id}).sort("_id", 1):
        same = untouched(row)
        if same and write:
            same = db.chat.update_one(
                {
                    "_id": row["_id"],
                    "visibility_migrated.run_id": run_id,
                    **convert(row["visibility_migrated"]["from"]),
                    "logo": None,
                },
                {
                    "$unset": dict.fromkeys(
                        ("visibility", "telegram_link", "logo", "visibility_migrated"),
                        "",
                    )
                },
            ).modified_count
        result["restored" if same else "edited"].append(named(row))
    return result


def print_report(report):
    for group, rows in report.items():
        print(f"{group}: {len(rows)}")
        for row in rows:
            print("  " + json.dumps(row, ensure_ascii=False, default=str))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the changes")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--rollback", metavar="RUN_ID", help="undo one earlier run")
    mode.add_argument(
        "--later-changes",
        action="store_true",
        help="choices made in the previous release after the migration",
    )
    args = parser.parse_args()
    settings = Settings()
    db = MongoClient(settings.mongo_uri, tz_aware=True)[settings.mongo_db]
    if args.rollback:
        print_report(rollback(db, args.rollback, write=args.apply))
    elif args.later_changes:
        report = later_changes(db, write=args.apply)
        print_report(report)
        if not args.apply and (report["still_public"] or report["to_apply"]):
            sys.exit("not applied yet; pass --apply to write")
    else:
        changes, report = plan(db)
        print_report(report)
        if args.apply:
            result = apply(db, changes)
            print(f"run_id: {result['run_id']}")
            print(f"applied: {result['applied']}")
            print_report({"changed_meanwhile": result["changed_meanwhile"]})
    if not args.apply:
        print("dry run; pass --apply to write")


if __name__ == "__main__":
    main()
