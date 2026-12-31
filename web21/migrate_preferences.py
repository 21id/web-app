"""Record the explicit choices that the older preference fields can prove.

Usage: `uv run python -m web21.migrate_preferences [--apply]` with the web-app's
MONGO_URI and MONGO_DB. Without --apply nothing is written. The older fields stay.

- `app_invites_opt_in: false` becomes `app_messages: false`. True or missing is not a
  choice to keep: messages are on by default.
- A student recognised at terminals now gets `face_room_choice: "on"`. For the other
  enrolled students "never asked" and "turned off" look the same, so they stay off and
  are only counted.
"""

import argparse

from pymongo import MongoClient

from .config import Settings

MESSAGES_OFF = {"app_invites_opt_in": False, "app_messages": {"$exists": False}}
TERMINALS_ON = {
    "face_room_at": {"$exists": True},
    "face_room_choice": {"$exists": False},
}
TERMINALS_UNKNOWN = {
    "face_reference": {"$exists": True},
    "face_room_at": {"$exists": False},
    "face_room_choice": {"$exists": False},
}


def plan(db):
    return {
        "messages_off": db.user.count_documents(MESSAGES_OFF),
        "terminals_on": db.web_profiles.count_documents(TERMINALS_ON),
        "terminals_unknown_stay_off": db.web_profiles.count_documents(
            TERMINALS_UNKNOWN
        ),
    }


def apply(db):
    messages = db.user.update_many(MESSAGES_OFF, {"$set": {"app_messages": False}})
    terminals = 0
    for row in list(db.web_profiles.find(TERMINALS_ON, {"face_room_at": 1})):
        terminals += db.web_profiles.update_one(
            # Skips a student who changed the switch in the meantime.
            {**TERMINALS_ON, "_id": row["_id"], "face_room_at": row["face_room_at"]},
            {
                "$set": {
                    "face_room_choice": "on",
                    "face_room_choice_at": row["face_room_at"],
                }
            },
        ).modified_count
    return {"messages_off": messages.modified_count, "terminals_on": terminals}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the changes")
    args = parser.parse_args()
    settings = Settings()
    db = MongoClient(settings.mongo_uri, tz_aware=True)[settings.mongo_db]
    for name, count in plan(db).items():
        print(f"{name}: {count}")
    if args.apply:
        for name, count in apply(db).items():
            print(f"written {name}: {count}")
    else:
        print("dry run; pass --apply to write")


if __name__ == "__main__":
    main()
