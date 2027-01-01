"""What waits for an administrator, counted in one place, and the history of an app.

The queue, the list of apps and the badge all read `pending`, so they never disagree.
"""

from collections import Counter

from .sessions import now

KINDS = (
    "app",
    "app_change",
    "mini",
    "mini_change",
    "action",
    "widget",
    "template",
    "device",
)
# The name of each counter in GET /api/admin/counts.
COUNTERS = {
    "app": "apps",
    "app_change": "app_changes",
    "mini": "mini_apps",
    "mini_change": "mini_changes",
    "action": "app_actions",
    "widget": "widgets",
    "template": "notification_templates",
    "device": "device_releases",
}


def note(db, actor, action, target, **details):
    """One entry in the history of a record. Never secrets or students' data."""
    db.admin_audit.insert_one(
        dict(actor=actor, action=action, target=str(target), at=now(), **details)
    )


def difference(before, after):
    """`before` and `after` with only the fields that differ."""
    fields = [field for field in after if before.get(field) != after[field]]
    return {
        "before": {field: before.get(field) for field in fields},
        "after": {field: after[field] for field in fields},
    }


def pending(db, app_id=None):
    """Everything to review, longest waiting first."""
    scope = {} if app_id is None else {"_id": app_id}
    items = []

    def add(kind, key, app, at, title=None):
        items.append(
            {
                "kind": kind,
                "id": key,
                "app_id": app,
                "title": title,
                "submitted_at": at,
            }
        )

    for row in db.web_apps.find(
        {
            **scope,
            "$or": [
                {"status": {"$in": ["pending", "approving"]}},
                {"change": {"$exists": True}},
                {"mini.status": "pending"},
                {"mini.change": {"$exists": True}},
            ],
        },
        {
            "status": 1,
            "change": 1,
            "created_at": 1,
            "submitted_at": 1,
            "change_submitted_at": 1,
            "mini": 1,
        },
    ):
        key, status = row["_id"], row["status"]
        if status in ("pending", "approving"):
            add("app", key, key, row.get("submitted_at") or row.get("created_at"))
        if status == "approved" and "change" in row:
            add("app_change", key, key, row.get("change_submitted_at"))
        mini = row.get("mini") or {}
        if status in ("suspended", "rejected"):
            continue
        if change := mini.get("change"):
            add("mini_change", key, key, change.get("submitted_at"))
        elif mini.get("status") == "pending":
            add("mini", key, key, mini.get("submitted_at"))
    waiting = {"status": "pending", **({"app_id": app_id} if app_id else {})}
    for row in db.app_actions.find(waiting):
        add(
            "action",
            row["_id"],
            row["app_id"],
            row.get("submitted_at") or row.get("created_at"),
            row.get("name"),
        )
    for row in db.web_widgets.find(waiting, {"content.demo": 0, "live": 0}):
        title = ((row.get("content") or {}).get("title") or {}).get("en")
        add("widget", row["_id"], row["app_id"], row.get("submitted_at"), title)
    for row in db.web_app_notice_templates.find(waiting, {"fields": 0}):
        add(
            "template",
            row["_id"],
            row["app_id"],
            row.get("created_at"),
            row.get("text", "")[:80],
        )
    for row in db.device_releases.find(waiting, {"config": 0}):
        add(
            "device",
            row["_id"],
            row["app_id"],
            row.get("submitted_at"),
            f"#{row['number']}",
        )
    # Items from before dates were kept have waited longest.
    items.sort(
        key=lambda item: (
            item["submitted_at"].timestamp() if item["submitted_at"] else 0,
            KINDS.index(item["kind"]),
            str(item["id"]),
        )
    )
    return items


def counters(db):
    found = Counter(item["kind"] for item in pending(db))
    return {name: found[kind] for kind, name in COUNTERS.items()}
