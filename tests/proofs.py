"""How a test makes the proof on a signed-in browser older, newer or absent."""

from datetime import timedelta

from web21.sessions import now


def set_proof(db, ago=timedelta(0), trusted=False):
    """Every account of every browser proved itself ``ago``; by default on no trusted one."""
    at = now() - ago
    for device in db.web_devices.find():
        change = {"$set": {f"confirmed_at.{uid}": at for uid in device["members"]}}
        if trusted:
            change["$set"] |= {
                f"trusted_until.{uid}": now() + timedelta(days=30)
                for uid in device["members"]
            }
        change["$unset"] = {
            "approved_at": "",
            **({} if trusted else {"trusted_until": ""}),
        }
        db.web_devices.update_one({"_id": device["_id"]}, change)


def drop_proof(db):
    db.web_devices.update_many(
        {}, {"$unset": {"confirmed_at": "", "approved_at": "", "trusted_until": ""}}
    )
