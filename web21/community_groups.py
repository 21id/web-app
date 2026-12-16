"""Administrative labels for existing communities; never grant community access."""

from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field, field_validator

from .administration import Input, audit, operator

router = APIRouter(prefix="/api/admin/community-groups")

Kind = Literal["project", "campus", "tribe", "other"]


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
    community_ids: list[str] = Field(max_length=1000)


class Changes(GroupInput):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    kind: Kind | None = None
    community_ids: list[str] | None = Field(default=None, max_length=1000)

    @field_validator("name", "kind", "community_ids", mode="before")
    @classmethod
    def no_null(cls, value):
        if value is None:
            raise ValueError("Group fields cannot be null")
        return value


def record(row):
    return dict(
        id=row["_id"],
        name=row["name"],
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


@router.get("")
def listing(request: Request):
    state, _ = operator(request)
    return [record(row) for row in state.db.web_community_groups.find().sort("_id", 1)]


@router.post("", status_code=201)
def create(payload: Group, request: Request):
    state, actor = operator(request)
    values = payload.model_dump()
    validate_communities(state.db, values)
    row = dict(_id=str(uuid4()), **values)
    state.db.web_community_groups.insert_one(row)
    audit(state, actor, "community_group.create", row["_id"])
    return record(row)


@router.patch("/{key}")
def update(key: str, payload: Changes, request: Request):
    state, actor = operator(request)
    row = state.db.web_community_groups.find_one({"_id": key})
    if not row:
        raise HTTPException(404, "Unknown community group")
    values = payload.model_dump(exclude_unset=True)
    validate_communities(state.db, values)
    if values:
        state.db.web_community_groups.update_one({"_id": key}, {"$set": values})
        audit(state, actor, "community_group.update", key)
    row.update(values)
    return record(row)


@router.delete("/{key}", status_code=204)
def delete(key: str, request: Request):
    state, actor = operator(request)
    if not state.db.web_community_groups.delete_one({"_id": key}).deleted_count:
        raise HTTPException(404, "Unknown community group")
    audit(state, actor, "community_group.delete", key)
    return Response(status_code=204)
