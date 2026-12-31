"""Daily message counts of an app, for administrators only: numbers, never people."""

import logging
from datetime import timedelta
from typing import Literal

from pymongo.errors import PyMongoError

from .sessions import now

KEEP = timedelta(days=180)
Kind = Literal["app_notice", "delegated", "moderated"]
Outcome = Literal["accepted", "refused", "blocked"]


def create_indexes(db):
    db.app_message_stats.create_index([("app_id", 1), ("day", -1)])
    db.app_message_stats.create_index("expires_at", expireAfterSeconds=0)


async def count(db, app_id, kind: Kind, outcome: Outcome):
    """Adds one to today. A lost count never fails the message it counts."""
    stamp = now()
    day = stamp.strftime("%Y-%m-%d")
    try:
        db.app_message_stats.update_one(
            {"_id": f"{app_id}:{day}:{kind}"},
            {
                "$inc": {outcome: 1},
                "$setOnInsert": {
                    "app_id": str(app_id),
                    "day": day,
                    "kind": kind,
                    "expires_at": stamp + KEEP,
                },
            },
            upsert=True,
        )
    except PyMongoError:
        logging.getLogger(__name__).exception("Message count was not stored")
