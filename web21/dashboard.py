"""The student's own main screen: which blocks and widgets, in which order and size."""

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field
from pymongo.errors import DuplicateKeyError

from . import widget_state, widgets
from .developers import Problem
from .sessions import current, now

router = APIRouter(prefix="/api/me/dashboard")
BUILTIN = ("card", "quick", "todo", "apps", "account")
DEFAULT = (("card", "wide"), ("quick", "wide"), ("todo", "wide"), ("apps", "wide"))
MAX_ITEMS, MAX_WIDGETS = 20, 12


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["builtin", "app"]
    ref: str = Field(max_length=64)
    size: widgets.Size


class Layout(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    # The real limit is checked by hand, to answer with one code.
    items: list[Item] = Field(max_length=100)


def shown(db, refs):
    """Widgets of the layout that students can see now."""
    query = {"$and": [{"_id": {"$in": refs}}, widget_state.visible(db)]}
    return {row["_id"]: row for row in db.web_widgets.find(query)} if refs else {}


def view(state, user, layout, lang):
    db = state.db
    items = (
        layout["items"]
        if layout
        else [{"kind": "builtin", "ref": r, "size": s} for r, s in DEFAULT]
    )
    rows = shown(db, [i["ref"] for i in items if i["kind"] == "app"])
    apps = widgets.allowed_apps(db, rows.values())
    result = []
    for item in items:
        entry = {"id": f"{item['kind']}:{item['ref']}", **item}
        if item["kind"] == "app":
            row = rows.get(item["ref"])
            if row:
                app, live = apps[row["app_id"]], row["live"]
                content = live["content"]
                entry["widget"] = {
                    **widgets.card(state, app, row, content, live["deployment"], lang),
                    "consent": widgets.consent_state(db, app, content, user["_id"]),
                }
                if item["size"] not in content["sizes"]:
                    entry["size"] = content["sizes"][0]
            else:
                entry["unavailable"] = True
        result.append(entry)
    return {"revision": layout["revision"] if layout else 0, "items": result}


def language(user, lang):
    return lang or user.get("language") or "en"


@router.get("")
def read(request: Request, lang: widgets.Lang | None = None):
    user = current(request)[2]
    state = request.app.state
    layout = state.db.web_dashboards.find_one({"_id": user["_id"]})
    return view(state, user, layout, language(user, lang))


@router.put("")
def save(payload: Layout, request: Request, lang: widgets.Lang | None = None):
    user = current(request)[2]
    state = request.app.state
    db = state.db
    old = db.web_dashboards.find_one({"_id": user["_id"]})
    stale = Problem(409, "stale_revision", "This changed in another tab. Reload.")
    if payload.revision != (old["revision"] if old else 0):
        raise stale
    items = [item.model_dump() for item in payload.items]
    refs = [i["ref"] for i in items if i["kind"] == "app"]
    rows = shown(db, refs)
    # What is unavailable now stays where the student left it, but cannot be added.
    kept = {i["ref"] for i in (old or {"items": []})["items"] if i["kind"] == "app"}

    def fits(item):
        if item["kind"] == "builtin":
            return item["ref"] in BUILTIN
        row = rows.get(item["ref"])
        if not row:
            return item["ref"] in kept
        return item["size"] in row["live"]["content"]["sizes"]

    if (
        len(items) > MAX_ITEMS
        or len(refs) > MAX_WIDGETS
        or len({(i["kind"], i["ref"]) for i in items}) != len(items)
        or not all(map(fits, items))
    ):
        raise Problem(422, "invalid_layout", "This layout cannot be saved")
    layout = {"revision": payload.revision + 1, "items": items, "updated_at": now()}
    if old:
        if not db.web_dashboards.replace_one(
            {"_id": user["_id"], "revision": payload.revision}, layout
        ).matched_count:
            raise stale
    else:
        try:
            db.web_dashboards.insert_one({"_id": user["_id"], **layout})
        except DuplicateKeyError:
            raise stale from None
    return view(state, user, layout, language(user, lang))


@router.delete("")
def reset(request: Request, lang: widgets.Lang | None = None):
    """Back to the default screen."""
    user = current(request)[2]
    state = request.app.state
    state.db.web_dashboards.delete_one({"_id": user["_id"]})
    return view(state, user, None, language(user, lang))
