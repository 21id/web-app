"""Which widgets students can see. No imports of the app modules, so any of them may use it."""


def visible(db, app_ids=None):
    """Approved widgets of listed mini-apps; suspending or hiding an app hides them at once."""
    apps = {
        "status": "approved",
        "mini.status": "approved",
        "mini.hidden": {"$ne": True},
    }
    if app_ids is not None:
        apps["_id"] = {"$in": list(app_ids)}
    listed = db.web_apps.distinct("_id", apps)
    return {
        "app_id": {"$in": listed},
        "live": {"$exists": True},
        "hidden": {"$ne": True},
        "retired": {"$ne": True},
    }


def live_counts(db, app_ids):
    """Widgets students can add, per app; apps without any are absent."""
    counts: dict[str, int] = {}
    for row in db.web_widgets.find(visible(db, app_ids), {"app_id": 1}):
        counts[row["app_id"]] = counts.get(row["app_id"], 0) + 1
    return counts


def _versions(rows):
    found: dict[str, set[int]] = {}
    for app_id, version in rows:
        found.setdefault(app_id, set()).add(version)
    return {app_id: sorted(versions) for app_id, versions in found.items()}


def served(db):
    """Deployments whose widgets anyone may load, per app."""
    return _versions(
        (row["app_id"], row["live"]["deployment"])
        for row in db.web_widgets.find(visible(db), {"app_id": 1, "live": 1})
    )


def pins(db):
    """Deployments the host must keep: approved ones, also hidden, and those in review."""
    versions = []
    for row in db.web_widgets.find(
        {"$or": [{"live": {"$exists": True}}, {"status": "pending"}]},
        {"app_id": 1, "deployment": 1, "status": 1, "live": 1},
    ):
        if row.get("live"):
            versions.append((row["app_id"], row["live"]["deployment"]))
        if row["status"] == "pending":
            versions.append((row["app_id"], row["deployment"]))
    return _versions(versions)
