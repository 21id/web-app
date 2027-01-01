"""AI settings and limits. Money is counted in millionths of a US dollar.

Each limit is one document changed by one conditional update, so parallel requests can
never pass it together: a request first takes the highest price it can have, and gives
back what it did not use. What a crash leaves open is counted in full after a while.
"""

import math
from datetime import datetime, timedelta
from uuid import uuid4

from pymongo.errors import DuplicateKeyError

from .sessions import now

# Model ids and prices (US dollars per million tokens), checked 2027-01-01:
# https://platform.claude.com/docs/en/models/overview
# https://platform.claude.com/docs/en/about-claude/pricing
# Only the first values: administrators change them in Settings, AI.
DEFAULTS: dict = {
    "enabled": True,
    "cap_usd": 50,
    "app_budget_usd": 5,
    "student_day": 20,
    "models": {
        "21id-fast": {
            "provider_id": "claude-haiku-5-5",
            "input_usd": 0.10,
            "output_usd": 0.50,
            # Takes `temperature` other than 1.
            "sampling": False,
            # Takes `tool_choice` that forces a call.
            "forced_tools": True,
            # Hidden reasoning: "off", "low" where it cannot be off, or "default".
            "thinking": "off",
        },
        "21id-smart": {
            "provider_id": "claude-sonnet-5-6",
            "input_usd": 2,
            "output_usd": 10,
            "sampling": False,
            "forced_tools": False,
            "thinking": "low",
        },
    },
}
MODELS = tuple(DEFAULTS["models"])
NEW_APP_MODELS = ["21id-fast"]
ALL = "all"
KEEP_ROWS = 90 * 86400
# Longer than any request may run.
ABANDONED = timedelta(minutes=5)


def indexes(db):
    db.ai_usage.create_index("created_at", expireAfterSeconds=KEEP_ROWS)
    db.ai_usage.create_index([("app_id", 1), ("created_at", -1)])
    db.ai_usage.create_index("user_id")
    db.ai_usage.create_index([("status", 1), ("created_at", 1)])
    db.ai_totals.create_index("app_id")
    db.ai_days.create_index("expires_at", expireAfterSeconds=0)
    db.ai_days.create_index("user_id")
    db.ai_days.create_index("app_id")


def settings(db):
    stored = db.ai_settings.find_one({"_id": "ai"}) or {}
    models = {
        name: {**default, **(stored.get("models") or {}).get(name, {})}
        for name, default in DEFAULTS["models"].items()
    }
    return {
        **{key: stored.get(key, DEFAULTS[key]) for key in DEFAULTS},
        "models": models,
    }


def app_settings(app, common):
    """What counts for one app: its own values, else those for all apps."""
    own = app.get("ai") or {}
    return {
        "enabled": own.get("enabled", True),
        "budget_usd": own.get("budget_usd", common["app_budget_usd"]),
        "student_day": own.get("student_day", common["student_day"]),
        "models": own.get("models", NEW_APP_MODELS),
    }


def micros(usd):
    return round(usd * 1_000_000)


def price(model, input_tokens, output_tokens):
    """Dollars per million tokens are millionths of a dollar per token."""
    cost = input_tokens * model["input_usd"] + output_tokens * model["output_usd"]
    return math.ceil(round(cost, 6))


def month_of(at: datetime):
    return at.strftime("%Y-%m")


def next_month(at: datetime):
    first = at.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return (first + timedelta(days=32)).replace(day=1)


class Limit(Exception):
    def __init__(self, code, message, until):
        super().__init__(message)
        self.code, self.message = code, message
        self.retry_after = max(1, math.ceil((until - now()).total_seconds()))


def take(db, key, cost, cap, part):
    """Hold `cost` of a monthly total. False when `cap` would be passed."""
    if cost > cap:
        return False
    query = {"_id": key, "held": {"$lte": cap - cost}}
    change = {"$inc": {"held": cost}, "$set": {"open." + part["rid"]: part["entry"]}}
    try:
        db.ai_totals.update_one(query, change, upsert=True)
    except DuplicateKeyError:
        # Nothing is left, or a parallel first request made the total just now.
        return db.ai_totals.update_one(query, change).matched_count == 1
    return True


def settle(db, key, rid, held, cost, tokens=(0, 0), requests=1):
    """Replace a hold with the real cost. Repeating it changes nothing."""
    return (
        db.ai_totals.update_one(
            {"_id": key, "open." + rid: {"$exists": True}},
            {
                "$inc": {
                    "held": cost - held,
                    "spent": cost,
                    "requests": requests,
                    "input_tokens": tokens[0],
                    "output_tokens": tokens[1],
                },
                "$unset": {"open." + rid: ""},
            },
        ).modified_count
        == 1
    )


def sweep(db, key):
    """Requests whose process died: the provider may have billed them, so they count in full."""
    row = db.ai_totals.find_one({"_id": key}, {"open": 1}) or {}
    limit = now() - ABANDONED
    for rid, entry in (row.get("open") or {}).items():
        if entry["at"] < limit:
            settle(db, key, rid, entry["cost"], entry["cost"])


class Reservation:
    """The place of one request in all three limits."""

    def __init__(self, db, app_id, user_id, model, cost, limits, cap_usd):
        self.db = db
        self.cost = cost
        self.rid = uuid4().hex
        at = now()
        month = month_of(at)
        self.app_key = f"app:{app_id}:{month}"
        self.all_key = f"{ALL}:{month}"
        self.day_key = f"{app_id}:{user_id}:{at:%Y-%m-%d}"
        midnight = at.replace(hour=0, minute=0, second=0, microsecond=0)
        tomorrow = midnight + timedelta(days=1)
        for key in (self.app_key, self.all_key):
            sweep(db, key)
        db.ai_usage.update_many(
            {"status": "open", "created_at": {"$lt": at - ABANDONED}},
            {"$set": {"status": "expired"}},
        )
        self._student(app_id, user_id, limits["student_day"], tomorrow)
        part = {"rid": self.rid, "entry": {"cost": cost, "at": at}}
        budget = micros(limits["budget_usd"])
        if not take(db, self.app_key, cost, budget, part):
            self._give_back_day()
            raise Limit("app_budget", "This app has used its AI budget", next_month(at))
        if not take(db, self.all_key, cost, micros(cap_usd), part):
            settle(db, self.app_key, self.rid, cost, 0, requests=0)
            self._give_back_day()
            raise Limit(
                "ai_budget", "AI has used its budget of this month", next_month(at)
            )
        # Set once: what the totals of an app are found by when it is removed.
        db.ai_totals.update_one(
            {"_id": self.app_key}, {"$set": {"app_id": app_id, "month": month}}
        )
        db.ai_usage.insert_one(
            {
                "_id": self.rid,
                "app_id": app_id,
                "user_id": user_id,
                "model": model,
                "input_tokens": 0,
                "output_tokens": 0,
                "cost_usd_micros": cost,
                "status": "open",
                "created_at": at,
            }
        )

    def _student(self, app_id, user_id, limit, tomorrow):
        reached = Limit(
            "student_limit", "No more AI requests in this app today", tomorrow
        )
        if limit < 1:
            raise reached
        query = {"_id": self.day_key, "count": {"$lt": limit}}
        change = {
            "$inc": {"count": 1},
            "$set": {
                "app_id": app_id,
                "user_id": user_id,
                "expires_at": tomorrow + timedelta(days=1),
            },
        }
        try:
            self.db.ai_days.update_one(query, change, upsert=True)
        except DuplicateKeyError:
            # Reached, or a parallel first request made the day just now.
            if not self.db.ai_days.update_one(query, change).matched_count:
                raise reached from None

    def _give_back_day(self):
        self.db.ai_days.update_one(
            {"_id": self.day_key, "count": {"$gt": 0}}, {"$inc": {"count": -1}}
        )

    def close(self, status, cost, input_tokens=0, output_tokens=0):
        """Once per request, however it ended. One that cost nothing does not count."""
        tokens = (input_tokens, output_tokens)
        counted = 1 if cost else 0
        settled = settle(
            self.db, self.app_key, self.rid, self.cost, cost, tokens, counted
        )
        settle(self.db, self.all_key, self.rid, self.cost, cost, tokens, counted)
        if settled and not cost:
            self._give_back_day()
        # An account erased meanwhile has no row to update, and gets none.
        self.db.ai_usage.update_one(
            {"_id": self.rid},
            {
                "$set": {
                    "status": status,
                    "cost_usd_micros": cost,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                }
            },
        )


def dollars(amount):
    return round(amount / 1_000_000, 6)


def total(db, key):
    row = db.ai_totals.find_one({"_id": f"{key}:{month_of(now())}"}) or {}
    return {
        "month": month_of(now()),
        "spent_usd": dollars(row.get("spent", 0)),
        "requests": row.get("requests", 0),
        "input_tokens": row.get("input_tokens", 0),
        "output_tokens": row.get("output_tokens", 0),
    }


def days(db, app_id, count=30):
    """Use of an app per day, newest first, without the students behind it."""
    since = now().replace(hour=0, minute=0, second=0, microsecond=0)
    found = db.ai_usage.aggregate(
        [
            {
                "$match": {
                    "app_id": app_id,
                    "created_at": {"$gte": since - timedelta(days=count - 1)},
                    "status": {"$ne": "open"},
                }
            },
            {
                "$group": {
                    "_id": {
                        "$dateToString": {"format": "%Y-%m-%d", "date": "$created_at"}
                    },
                    "requests": {"$sum": 1},
                    "input_tokens": {"$sum": "$input_tokens"},
                    "output_tokens": {"$sum": "$output_tokens"},
                    "cost": {"$sum": "$cost_usd_micros"},
                }
            },
            {"$sort": {"_id": -1}},
        ]
    )
    return [
        {
            "day": row["_id"],
            "requests": row["requests"],
            "input_tokens": row["input_tokens"],
            "output_tokens": row["output_tokens"],
            "cost_usd": dollars(row["cost"]),
        }
        for row in found
    ]
