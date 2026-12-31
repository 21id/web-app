"""Owner-private join links; Telegram creation is delegated to the bot worker."""

from datetime import timedelta
from typing import Annotated, Literal

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, StrictStr, field_validator

from .administration import Input, audit, oid, operator
from .sessions import now

router = APIRouter(prefix="/api/admin/communities")
RuleValue = Annotated[StrictStr, Field(min_length=1, max_length=100)]


class Rules(Input):
    campuses: list[RuleValue] = Field(default_factory=list, max_length=1000)
    tribes: list[RuleValue] = Field(default_factory=list, max_length=1000)
    waves: list[RuleValue] = Field(default_factory=list, max_length=1000)
    student_ids: list[StrictStr] = Field(default_factory=list, max_length=1000)

    nicknames: list[Annotated[StrictStr, Field(pattern=r"^@?[A-Za-z0-9_]{1,32}$")]] = (
        Field(default_factory=list, max_length=1000)
    )
    education: list[Literal["core", "intensive"]] = Field(
        default_factory=list, max_length=2
    )

    @field_validator("nicknames")
    @classmethod
    def plain_nicknames(cls, values):
        return [value.lstrip("@").lower() for value in values]

    @field_validator("student_ids")
    @classmethod
    def valid_students(cls, values):
        if any(not ObjectId.is_valid(value) for value in values):
            raise ValueError("Student IDs must be ObjectIds")
        return values

    def stored(self):
        return {
            **self.model_dump(),
            "student_ids": [ObjectId(value) for value in self.student_ids],
        }


class Creation(Input):
    label: str = Field(min_length=1, max_length=32)
    rules: Rules
    expires_in_days: int | None = Field(None, ge=1, le=365)
    max_uses: int | None = Field(None, ge=1, le=100000)


class Changes(Input):
    rules: Rules | None = None
    enabled: Literal[False] | None = None

    @field_validator("rules", "enabled", mode="before")
    @classmethod
    def not_null(cls, value):
        if value is None:
            raise ValueError("Join link changes cannot be null")
        return value


def current_owner(request, key):
    state, actor = operator(request, required=False)
    if not state.db.chat.find_one({"community_id": key, "owner_id": actor}):
        raise HTTPException(403, "Current community owner required")
    return state, actor


def link_origin(state):
    return getattr(state.settings, "community_link_origin", "https://community.21id.uz")


def rules_record(row):
    rules = row.get("rules", {})
    return dict(
        campuses=rules.get("campuses", []),
        tribes=rules.get("tribes", []),
        waves=rules.get("waves", []),
        student_ids=[str(value) for value in rules.get("student_ids", [])],
        nicknames=rules.get("nicknames", []),
        education=rules.get("education", []),
    )


def link_record(row, origin):
    # The Telegram link itself is only ever handed out by the bot.
    return dict(
        id=str(row["_id"]),
        label=row.get("label", ""),
        url=f"{origin.rstrip('/')}/{row['code']}" if row.get("code") else None,
        expires_at=row.get("expires_at"),
        max_uses=row.get("max_uses"),
        uses=len(row.get("used_by", [])),
        enabled=row.get("enabled", False),
        rules=rules_record(row),
    )


def job_record(row):
    return dict(
        id=str(row["_id"]),
        label=row["label"],
        rules=rules_record(row),
        status=row["status"],
        created_at=row["created_at"],
    )


@router.get("/{key}/join-links")
def listing(key: str, request: Request):
    state, _ = current_owner(request, key)
    query = {"community_id": key}
    return dict(
        links=[
            link_record(row, link_origin(state))
            for row in state.db.web_community_join_links.find(query)
        ],
        jobs=[
            job_record(row)
            for row in state.db.web_community_join_link_jobs.find(query).sort(
                "created_at", -1
            )
        ],
    )


@router.post("/{key}/join-links", status_code=202)
def create(key: str, payload: Creation, request: Request):
    state, actor = current_owner(request, key)
    row = dict(
        community_id=key,
        actor_id=actor,
        label=payload.label,
        rules=payload.rules.stored(),
        expires_at=now() + timedelta(days=payload.expires_in_days)
        if payload.expires_in_days
        else None,
        max_uses=payload.max_uses,
        status="pending",
        created_at=now(),
    )
    state.db.web_community_join_link_jobs.insert_one(row)
    audit(state, actor, "community.join_link.request", key)
    return job_record(row)


@router.patch("/{key}/join-links/{link_id}")
def update(key: str, link_id: str, payload: Changes, request: Request):
    state, actor = current_owner(request, key)
    query = {"_id": oid(link_id), "community_id": key}
    row = state.db.web_community_join_links.find_one(query)
    if not row:
        raise HTTPException(404, "Unknown join link")
    values = payload.model_dump(exclude_unset=True)
    if payload.rules is not None:
        values["rules"] = payload.rules.stored()
    if values:
        state.db.web_community_join_links.update_one(query, {"$set": values})
        audit(state, actor, "community.join_link.update", key, link_id=link_id)
    row.update(values)
    return link_record(row, link_origin(state))
