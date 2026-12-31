"""Broadcasts as dismissible notices on the portal's home."""

from uuid import UUID

from fastapi import APIRouter, Request
from pymongo.errors import DuplicateKeyError

from .broadcast_rules import buttons_of, matches, pick
from .developers import Problem
from .sessions import current, now

router = APIRouter(prefix="/api/me/notices")
LIMIT = 10


def visible(row, user):
    """Sent to students who existed then; a default also reaches later ones."""
    registered = user.get("verified_at")
    was_sent = row["status"] in ("sending", "sent") and (
        not registered or registered <= row["started_at"]
    )
    welcomed = (
        row["is_default"]
        and row["status"] != "archived"
        and registered
        and registered >= row["default_since"]
    )
    return bool(was_sent or welcomed) and matches(row["audience"], user)


def notices(db, user):
    dismissed = {
        r["broadcast_id"]
        for r in db.broadcast_dismissals.find({"user_id": user["_id"]})
    }
    rows = db.broadcasts.find(
        {"$or": [{"status": {"$in": ["sending", "sent"]}}, {"is_default": True}]}
    ).sort("created_at", -1)
    found = [r for r in rows if r["_id"] not in dismissed and visible(r, user)]
    # Newer optional notices never push an essential one off the page.
    found.sort(key=lambda r: r.get("delivery_class") != "essential")
    return found[:LIMIT]


@router.get("")
def listing(request: Request, lang: str | None = None):
    user = current(request)[2]
    lang = lang or user.get("language") or "en"
    items = []
    for row in notices(request.app.state.db, user):
        items.append(
            {
                "id": row["_id"],
                "text": pick(row["texts"], lang),
                "buttons": [
                    [
                        {
                            "label": pick(button["labels"], lang),
                            "url": button["url"],
                            "style": button.get("style"),
                        }
                        for button in buttons
                    ]
                    for buttons in buttons_of(row)
                ],
                "at": row.get("started_at") or row["created_at"],
            }
        )
    return {"items": items}


@router.post("/{key}/dismiss", status_code=204)
def dismiss(key: UUID, request: Request):
    user = current(request)[2]
    db = request.app.state.db
    if not db.broadcasts.find_one({"_id": str(key)}, {"_id": 1}):
        raise Problem(404, "notice_not_found", "Notice not found")
    try:
        db.broadcast_dismissals.insert_one(
            {
                "_id": f"{key}:{user['_id']}",
                "broadcast_id": str(key),
                "user_id": user["_id"],
                "at": now(),
            }
        )
    except DuplicateKeyError:
        pass
