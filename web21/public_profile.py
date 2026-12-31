import re
from typing import Annotated, Literal

from botocore.exceptions import ClientError
from bson import ObjectId
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

from .sessions import current

router = APIRouter(prefix="/api")

Title = Annotated[str, Field(max_length=80)]
Description = Annotated[str, Field(max_length=500)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Link(Input):
    title: Title
    url: HttpUrl

    @field_validator("url")
    @classmethod
    def https_only(cls, value: HttpUrl):
        if value.scheme != "https" or value.username or value.password:
            raise ValueError("Use an HTTPS link without credentials")
        return value


class PortfolioEntry(Link):
    description: Description = ""


class SocialLinks(Input):
    type: Literal["social"]
    entries: list[Link] = Field(default_factory=list, max_length=12)


class Portfolio(Input):
    type: Literal["portfolio"]
    entries: list[PortfolioEntry] = Field(default_factory=list, max_length=12)


class Resume(Input):
    type: Literal["resume"]
    summary: Description = ""
    link: Link | None = None


class Stats(Input):
    type: Literal["stats"]


Module = Annotated[
    SocialLinks | Portfolio | Resume | Stats, Field(discriminator="type")
]


class PublicProfile(Input):
    enabled: bool = False
    show_name: bool = False
    show_photo: bool = False
    modules: list[Module] = Field(default_factory=list, max_length=4)

    @field_validator("modules")
    @classmethod
    def unique_modules(cls, modules: list[Module]):
        if len({module.type for module in modules}) != len(modules):
            raise ValueError("Use each profile module once")
        return modules


def get_settings(db, uid) -> PublicProfile:
    record = db.web_public_profiles.find_one({"_id": uid}, {"_id": 0})
    return PublicProfile.model_validate(record or {})


def student_stats(db, user):
    return {
        "campus": (user.get("campus") or {}).get("short_name") or "",
        "wave": user.get("wave_name") or "",
        "projects": db.web_apps.count_documents(
            {"owner": user["_id"], "status": "approved"}
        ),
    }


@router.get("/public-profile")
def manager(request: Request):
    user = current(request)[2]
    db = request.app.state.db
    return {
        "settings": get_settings(db, user["_id"]),
        "stats": student_stats(db, user),
    }


@router.patch("/public-profile")
def update(settings: PublicProfile, request: Request):
    uid = current(request)[2]["_id"]
    request.app.state.db.web_public_profiles.replace_one(
        {"_id": uid}, {"_id": uid, **settings.model_dump(mode="json")}, upsert=True
    )
    return settings


def public_user(db, key):
    if re.fullmatch(r"[a-zA-Z]{1,8}", key):
        query = {"nickname": key.lower()}
    elif ObjectId.is_valid(key):
        query = {"_id": ObjectId(key)}
        if not db.web_cards.find_one(query, {"_id": 1}):
            raise HTTPException(404, "Profile not found")
    else:
        raise HTTPException(404, "Profile not found")
    user = db.user.find_one({**query, "is_verified": True})
    if not user:
        raise HTTPException(404, "Profile not found")
    return user


@router.get("/p/{key}")
def public_profile(key: str, request: Request):
    db = request.app.state.db
    user = public_user(db, key)
    uid = user["_id"]
    settings = get_settings(db, uid)
    # An unpublished page must look exactly like an unknown student.
    if not settings.enabled:
        raise HTTPException(404, "Profile not found")
    data = {"nickname": user["nickname"]}
    profile = (
        db.web_profiles.find_one(
            {"_id": uid}, {"_id": 0, "name": 1, "surname": 1, "photo": 1}
        )
        or {}
    )
    if settings.show_name:
        data["name"] = " ".join(
            value
            for field in ("name", "surname")
            if (value := profile.get(field, user.get(field)))
        )
    if settings.show_photo and profile.get("photo"):
        data["photo_url"] = f"/api/p/{user['nickname']}/photo"
    data["modules"] = settings.modules
    if any(module.type == "stats" for module in settings.modules):
        data["stats"] = student_stats(db, user)
    return data


@router.get("/p/{key}/photo")
def public_photo(key: str, request: Request):
    state = request.app.state
    user = public_user(state.db, key)
    settings = get_settings(state.db, user["_id"])
    if not settings.enabled or not settings.show_photo:
        raise HTTPException(404, "Photo not found")
    profile = state.db.web_profiles.find_one({"_id": user["_id"]}, {"photo": 1}) or {}
    if not profile.get("photo"):
        raise HTTPException(404, "Photo not found")
    try:
        stream = state.s3.get_object(
            Bucket=state.settings.s3_bucket, Key=profile["photo"]
        )["Body"]
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
            raise HTTPException(404, "Photo not found") from None
        raise

    def chunks():
        try:
            yield from stream.iter_chunks()
        finally:
            stream.close()

    return StreamingResponse(
        chunks(), media_type="image/jpeg", headers={"X-Content-Type-Options": "nosniff"}
    )
