"""Administrative labels for existing communities; never grant community access."""

from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field, StringConstraints, field_validator

from . import communities
from .administration import Input, audit, changes, operator

router = APIRouter(prefix="/api/admin")
GROUPS = "/community-groups"

Kind = Literal["project", "campus", "tribe", "other"]
LocalizedNames = dict[
    Literal["en", "ru", "uz", "uz_new", "tg"],
    Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ],
]


class GroupInput(Input):
    @field_validator("community_ids", check_fields=False)
    @classmethod
    def unique_communities(cls, value):
        if any(not key for key in value) or len(value) != len(set(value)):
            raise ValueError("Community IDs must be nonempty and unique")
        return value


class Group(GroupInput):
    name: str = Field(min_length=1, max_length=100)
    kind: Kind
    names: LocalizedNames = Field(default_factory=dict)
    community_ids: list[str] = Field(max_length=1000)


class Changes(GroupInput):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    kind: Kind | None = None
    names: LocalizedNames | None = None
    community_ids: list[str] | None = Field(default=None, max_length=1000)

    @field_validator("name", "names", "kind", "community_ids", mode="before")
    @classmethod
    def no_null(cls, value):
        if value is None:
            raise ValueError("Group fields cannot be null")
        return value


def record(row):
    return dict(
        id=row["_id"],
        name=row["name"],
        names=row.get("names", {}),
        kind=row["kind"],
        community_ids=row["community_ids"],
    )


def validate_communities(db, values):
    if "community_ids" not in values:
        return
    ids = values["community_ids"]
    existing = set(db.chat.distinct("community_id", {"community_id": {"$in": ids}}))
    if existing != set(ids):
        raise HTTPException(422, "Unknown community IDs")


@router.get(GROUPS)
def listing(request: Request):
    state, _ = operator(request)
    return [record(row) for row in state.db.web_community_groups.find().sort("_id", 1)]


@router.post(GROUPS, status_code=201)
def create(payload: Group, request: Request):
    state, actor = operator(request)
    values = payload.model_dump()
    validate_communities(state.db, values)
    row = dict(_id=str(uuid4()), **values)
    state.db.web_community_groups.insert_one(row)
    audit(state, actor, "community_group.create", row["_id"], **changes({}, values))
    return record(row)


@router.patch(GROUPS + "/{key}")
def update(key: str, payload: Changes, request: Request):
    state, actor = operator(request)
    row = state.db.web_community_groups.find_one({"_id": key})
    if not row:
        raise HTTPException(404, "Unknown community group")
    values = payload.model_dump(exclude_unset=True)
    validate_communities(state.db, values)
    if values:
        state.db.web_community_groups.update_one({"_id": key}, {"$set": values})
        audit(state, actor, "community_group.update", key, **changes(row, values))
    row.update(values)
    return record(row)


@router.delete(GROUPS + "/{key}", status_code=204)
def delete(key: str, request: Request):
    state, actor = operator(request)
    row = state.db.web_community_groups.find_one_and_delete({"_id": key})
    if not row:
        raise HTTPException(404, "Unknown community group")
    audit(state, actor, "community_group.delete", key, before_name=row.get("name"))
    return Response(status_code=204)


class Selection(Input):
    group_ids: list[str] = Field(max_length=1000)

    @field_validator("group_ids")
    @classmethod
    def unique_groups(cls, value):
        if any(not key for key in value) or len(value) != len(set(value)):
            raise ValueError("Group IDs must be nonempty and unique")
        return value


def transaction(db, operation):
    with db.client.start_session() as session:
        return session.with_transaction(operation)


def selection(db, key, session=None):
    rows = list(db.web_community_groups.find(session=session).sort("_id", 1))
    return dict(
        groups=[
            {
                field: value
                for field, value in record(row).items()
                if field != "community_ids"
            }
            for row in rows
        ],
        selected=[row["_id"] for row in rows if key in row["community_ids"]],
    )


@router.get("/communities/{key}/groups")
def assigned_groups(
    key: str, request: Request, scope: Literal["assigned", "global"] | None = None
):
    state, _, _ = communities.get(request, key, scope=scope)
    return selection(state.db, key)


@router.patch("/communities/{key}/groups")
def assign_groups(
    key: str,
    payload: Selection,
    request: Request,
    scope: Literal["assigned", "global"] | None = None,
):
    state, actor, community = communities.get(request, key, scope=scope)
    db = state.db
    ids = payload.group_ids

    def assign(session):
        query = {"_id": community["_id"], "community_id": key}
        live = db.chat.find_one(query, session=session)
        if not live or not communities.role(
            state, actor, live, assigned=scope == "assigned"
        ):
            raise HTTPException(403, "Community permission required")
        # Serialize even disjoint selections and conflict with authority changes.
        if not db.chat.update_one(
            query,
            {"$inc": {"community_groups_revision": 1}},
            session=session,
        ).matched_count:
            raise HTTPException(403, "Community permission required")
        groups = db.web_community_groups
        rows = list(groups.find({"_id": {"$in": ids}}, session=session))
        if {row["_id"] for row in rows} != set(ids):
            raise HTTPException(422, "Unknown community group IDs")
        if any(
            key not in row["community_ids"] and len(row["community_ids"]) >= 1000
            for row in rows
        ):
            raise HTTPException(422, "Community group has reached 1000 communities")
        groups.update_many(
            {"_id": {"$in": ids}},
            {"$addToSet": {"community_ids": key}},
            session=session,
        )
        groups.update_many(
            {"_id": {"$nin": ids}, "community_ids": key},
            {"$pull": {"community_ids": key}},
            session=session,
        )
        return selection(db, key, session)

    result = transaction(db, assign)
    audit(state, actor, "community.groups", key, group_ids=ids)
    return result
