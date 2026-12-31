"""Actions a provider app lets other apps do in a student's name.

A declared action works with test clients at once. Production needs an admin
to approve it; approved actions join the scope catalog and can no longer change.
"""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from pymongo.errors import DuplicateKeyError

from .developers import Problem, actor, audit, own
from .review_items import note
from .sessions import now

router = APIRouter(prefix="/api")
NAME = r"^[a-z0-9_-]{2,32}$"
LIMIT = 50


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Titles(Strict):
    en: str = Field(min_length=1, max_length=120)
    ru: str = Field(min_length=1, max_length=120)
    uz: str = Field(min_length=1, max_length=120)
    uz_new: str = Field(min_length=1, max_length=120)
    tg: str = Field(min_length=1, max_length=120)


class Descriptions(Strict):
    en: str = Field(min_length=1, max_length=500)
    ru: str = Field(min_length=1, max_length=500)
    uz: str = Field(min_length=1, max_length=500)
    uz_new: str = Field(min_length=1, max_length=500)
    tg: str = Field(min_length=1, max_length=500)


class Create(Strict):
    slug: str | None = Field(default=None, pattern=NAME)
    name: str = Field(pattern=NAME)
    titles: Titles
    descriptions: Descriptions
    sensitive: bool = False


class Change(Strict):
    titles: Titles | None = None
    descriptions: Descriptions | None = None
    sensitive: bool | None = None
    submit: bool = False


async def indexes(db):
    db.web_apps.create_index("slug", unique=True, sparse=True)
    db.app_actions.create_index([("app_id", 1), ("created_at", 1)])
    db.app_actions.create_index([("status", 1), ("created_at", 1)])


def present(row):
    return {
        "id": row["_id"],
        **{
            key: row.get(key)
            for key in (
                "name",
                "titles",
                "descriptions",
                "sensitive",
                "status",
                "withdrawn_at",
                "review_reason",
                "created_at",
                "submitted_at",
                "reviewed_at",
            )
        },
    }


def editable(request, key):
    app = own(request, key)
    if app["status"] in ("suspended", "rejected"):
        raise Problem(409, "app_inactive", "This app is not active")
    return app


def claim_slug(db, app, slug):
    """The slug is chosen once, unique across apps, and never changes."""
    current = app.get("slug")
    if current:
        if slug and slug != current:
            raise Problem(409, "slug_locked", "The app slug cannot change")
        return current
    if not slug:
        raise Problem(422, "slug_required", "Choose an app slug")
    if db.web_apps.find_one({"slug": slug, "_id": {"$ne": app["_id"]}}):
        raise Problem(409, "slug_taken", "This slug is taken")
    try:
        claimed = db.web_apps.update_one(
            {"_id": app["_id"], "slug": {"$exists": False}}, {"$set": {"slug": slug}}
        )
    except DuplicateKeyError:
        raise Problem(409, "slug_taken", "This slug is taken") from None
    if not claimed.matched_count:
        raise HTTPException(409, "Application changed. Reload before editing.")
    return slug


@router.get("/apps/{key}/actions")
def list_actions(key: UUID, request: Request):
    app = own(request, key)
    rows = request.app.state.db.app_actions.find({"app_id": app["_id"]})
    return {
        "slug": app.get("slug"),
        "items": [present(row) for row in rows.sort("created_at", 1)],
    }


@router.post("/apps/{key}/actions", status_code=201)
def declare(key: UUID, payload: Create, request: Request):
    db = request.app.state.db
    app = editable(request, key)
    if db.app_actions.count_documents({"app_id": app["_id"]}) >= LIMIT:
        raise Problem(429, "too_many_actions", "Too many actions")
    slug = claim_slug(db, app, payload.slug)
    row = {
        "_id": f"app.{slug}.{payload.name}",
        "app_id": app["_id"],
        **payload.model_dump(exclude={"slug"}),
        "status": "draft",
        "review_reason": None,
        "created_at": now(),
        "reviewed_at": None,
    }
    try:
        db.app_actions.insert_one(row)
    except DuplicateKeyError:
        raise Problem(409, "action_exists", "This action already exists") from None
    audit(request, "app.action.create", app["_id"], action_id=row["_id"])
    return present(row)


@router.patch("/apps/{key}/actions/{scope}")
def change(key: UUID, scope: str, payload: Change, request: Request):
    db = request.app.state.db
    app = editable(request, key)
    query = {"_id": scope, "app_id": app["_id"]}
    row = db.app_actions.find_one(query)
    if not row:
        raise Problem(404, "action_not_found", "Action not found")
    # Withdrawal is final: the scope id can never come to mean something else.
    if row.get("withdrawn_at"):
        raise Problem(409, "action_withdrawn", "Withdrawn. Declare a new name")
    if row["status"] == "approved":
        raise Problem(409, "action_approved", "Approved actions cannot change")
    update = payload.model_dump(exclude={"submit"}, exclude_none=True)
    fields = sorted(k for k, v in update.items() if row.get(k) != v)
    if payload.submit:
        update.update(
            status="pending", submitted_at=now(), review_reason=None, reviewed_at=None
        )
    elif update:
        # Edited text is withdrawn from review until it is submitted again.
        update["status"] = "draft"
    if update:
        if not db.app_actions.update_one(
            {**query, "status": row["status"]}, {"$set": update}
        ).matched_count:
            raise HTTPException(409, "Action changed. Reload before editing.")
        row.update(update)
        event = "app.action.submit" if payload.submit else "app.action.update"
        audit(request, event, app["_id"], action_id=scope, fields=fields)
        if payload.submit:
            note(
                db,
                actor(request),
                "app_action.submit",
                scope,
                app_id=app["_id"],
                before={},
                after={k: row.get(k) for k in ("titles", "descriptions", "sensitive")},
            )
    return present(row)
