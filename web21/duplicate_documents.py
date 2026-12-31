"""List legacy card numbers that more than one physical card carries. Reads only.

Usage: `uv run python -m web21.duplicate_documents` with the web-app's MONGO_URI and
MONGO_DB. Exits with 1 while there is something to resolve: paying an order for such a
card cannot be settled.
"""

from pymongo import MongoClient

from .config import Settings


def duplicates(db):
    """number -> ids of the cards that carry it, for numbers carried twice or more."""
    held = {}
    query = {
        "$or": [
            {"document": {"$exists": True}},
            {"details.document": {"$exists": True}},
        ]
    }
    fields = {"document": 1, "details.document": 1}
    for card in db.physical_cards.find(query, fields).sort("_id", 1):
        numbers = {card.get("document"), (card.get("details") or {}).get("document")}
        for number in numbers - {None, ""}:
            held.setdefault(number, []).append(card["_id"])
    return {number: ids for number, ids in sorted(held.items()) if len(ids) > 1}


def main():
    settings = Settings()
    with MongoClient(settings.mongo_uri, tz_aware=True) as client:
        found = duplicates(client[settings.mongo_db])
    for number, ids in found.items():
        print(f"{number}: {' '.join(map(str, ids))}")
    if found:
        raise SystemExit(1)
    print("no duplicate numbers")


if __name__ == "__main__":
    main()
