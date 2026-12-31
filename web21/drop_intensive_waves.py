"""Remove wave numbers given to intensive waves before only core waves were numbered.

Usage: `uv run python -m web21.drop_intensive_waves [--apply]` with the web-app's
MONGO_URI and MONGO_DB. Without --apply nothing is written. Only unused numbers are
removed; issued cards keep their printed number and are only reported.
"""

import argparse

from pymongo import MongoClient

from .cards import CORE
from .config import Settings


def plan(db):
    """(unused intensive wave rows, intensive cards with a wave, rows numbered 0)."""
    unused, zero = [], []
    for row in db.web_waves.find():
        if row["number"] == 0:
            zero.append(row)
        members = {"campus.short_name": row["campus"], "wave_name": row["wave"]}
        if not db.user.find_one(members, {"_id": 1}) or db.user.find_one(
            {**members, "parallel": {"$in": [None, "", CORE]}}, {"_id": 1}
        ):
            continue
        if not db.web_counters.find_one({"_id": f"wave:{row['_id']}"}):
            unused.append(row)
    intensive = db.user.distinct("_id", {"parallel": {"$nin": [None, "", CORE]}})
    numbered = [
        card
        for card in db.web_cards.find({"_id": {"$in": intensive}}, {"student_id": 1})
        if card.get("student_id", "")[3:6] != "000"
    ]
    return unused, numbered, zero


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    settings = Settings()
    db = MongoClient(settings.mongo_uri, tz_aware=True)[settings.mongo_db]
    unused, numbered, zero = plan(db)
    for row in unused:
        print(f"intensive wave: {row['campus']} {row['wave']} number {row['number']}")
    print(f"cards of intensive students that carry a wave number: {len(numbered)}")
    if zero:
        print(f"WARNING: {len(zero)} waves use number 0, now reserved for intensives")
    if args.apply:
        db.web_waves.delete_many({"_id": {"$in": [row["_id"] for row in unused]}})
        print(f"removed {len(unused)}")
    else:
        print("dry run; pass --apply to remove the listed waves")


if __name__ == "__main__":
    main()
