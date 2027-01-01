"""Response shapes and synthetic examples of the documented API.

Documentation only: routes list them under `responses=`, so FastAPI never
filters or rewrites an answer. Tests compare real answers with these models.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Shape(BaseModel):
    model_config = ConfigDict(extra="forbid")


# Errors


class ApiError(Shape):
    code: str = Field(description="Stable code to branch on")
    message: str = Field(description="English text for logs")
    detail: str = Field(description="Same text as `message`")
    scopes: list[dict] | None = Field(
        None, description="Permissions to ask for, only with `consent_required`"
    )


class DetailError(Shape):
    detail: str = Field(description="English text; this error has no code")


# Student data


class Introspection(Shape):
    active: bool = Field(description="False when the token gives you nothing")
    sub: str | None = Field(None, description="Student id, pairwise in the sandbox")
    client_id: str | None = Field(None, description="App that holds the token")
    client_name: str | None = Field(None, description="Name of that app")
    scopes: list[str] | None = Field(None, description="Your actions it was granted")
    sandbox: bool | None = Field(None, description="True for test tokens")
    expires_at: datetime | None = Field(None, description="When the token expires")


class ApiStudent(Shape):
    nickname: str = Field(description="School 21 nickname")
    photo_url: str | None = Field(description="Photo link, valid for 10 minutes")
    campus: str | None = Field(description="Campus code")
    wave: str | None = Field(description="Wave name")
    parallel: Literal["core", "intensive"] | None = Field(
        description="Programme the student is in"
    )
    tribe: str | None = Field(description="Tribe name")


class ApiStudentPage(Shape):
    items: list[ApiStudent] = Field(description="Students, ordered by nickname")
    next: str | None = Field(description="Pass as `after` to get the next page")


class SandboxStudents(Shape):
    items: list[ApiStudent] = Field(description="Synthetic students")


class OtherContactView(Shape):
    label: str = Field(description="Where to reach the student")
    value: str = Field(description="Address there")


class SharingChoice(Shape):
    telegram: Literal["students", "nobody"] = Field(description="Who sees Telegram")
    phone: Literal["students", "nobody"] = Field(description="Who sees the phone")
    other: Literal["students", "nobody"] = Field(description="Who sees the rest")


class ApiContacts(Shape):
    telegram: str | None = Field(description="Telegram username")
    phone: str | None = Field(description="Phone number")
    other: list[OtherContactView] = Field(description="Other contacts")
    sharing: SharingChoice = Field(description="The student's sharing choices")


class ApiCommunity(Shape):
    id: str = Field(description="Community id")
    title: str = Field(description="Chat title")


class Communities(Shape):
    items: list[ApiCommunity] = Field(description="The student's communities")


class CardData(Shape):
    student_id: str | None = Field(description="Number printed on the card")
    document: str | None = Field(description="Card series and number")
    issued_at: datetime | None = Field(description="Issue date")


class MyCard(Shape):
    card: CardData | None = Field(description="`null` until a card is issued")


class SchoolData(Shape):
    campus: str | None = Field(description="Campus code")
    wave: str | None = Field(description="Wave name")
    parallel: Literal["core", "intensive"] | None = Field(
        description="Programme the student is in"
    )
    tribe: str | None = Field(description="Tribe name")


class Accepted(Shape):
    id: str = Field(description="Message id")
    status: Literal["accepted"] = Field(
        description="Accepted; says nothing about the recipient"
    )


class SandboxAccepted(Accepted):
    text: str = Field(description="The rendered message; nothing is sent")


class PublicMiniApp(Shape):
    slug: str = Field(description="Short name")
    name: str = Field(description="App name")
    icon_url: str = Field(description="Icon address, empty without an icon")
    description: str = Field(description="What the app does")
    url: str = Field(description="Where the app is served")
    author: str | None = Field(
        description="Owner's nickname, if their profile is public"
    )


class VisitorMiniApp(Shape):
    id: str = Field(description="App id")
    slug: str = Field(description="Short name")
    name: str = Field(description="App name")
    icon_url: str = Field(description="Icon path, empty without an icon")
    description: str = Field(description="What the app does")
    url: str = Field(description="Where the app is served")


class PublicMiniApps(Shape):
    items: list[PublicMiniApp] = Field(description="Listed mini-apps")


class PublicApp(Shape):
    id: str = Field(description="App id")
    name: str = Field(description="App name")
    description: str = Field(description="What the app does")
    icon_url: str = Field(description="Icon address, empty without an icon")
    author: str | None = Field(description="Owner with a public profile")
    has_mini: bool = Field(description="Has a listed mini-app")
    mini_slug: str | None = Field(description="Short name of the mini-app")
    open_url: str = Field(description="Address that opens the app")
    sign_in: Literal["direct", "site"] = Field(
        description="`direct` starts sign-in; `site` opens the home page"
    )
    widgets: int = Field(description="Widgets students can add")


class PublicApps(Shape):
    items: list[PublicApp] = Field(description="Approved apps, by name")


# App management


class Tester(Shape):
    nickname: str = Field(description="Invited student")
    status: str = Field(description="`pending`, `accepted`, `expired` or other")


class ClientSecret(Shape):
    client_id: str = Field(description="Client the secret belongs to")
    client_secret: str = Field(description="Shown only in this answer")


class TestToken(Shape):
    token: str = Field(description="Sandbox token, shown only here")
    expires_at: datetime = Field(description="One hour after creation")


class PreviewApp(Shape):
    name: str = Field(description="App name")
    description: str = Field(description="What the app does")
    domain: str = Field(description="Domain of the callback")
    icon_url: str = Field(description="Icon path, empty without an icon")
    privacy_url: str = Field(description="Privacy policy")
    tos_url: str = Field(description="Terms of service")
    reviewed: bool = Field(description="Code reviewed by an operator")


class Provider(Shape):
    app_id: str = Field(description="App that owns the action")
    name: str = Field(description="Its name")


class PreviewScope(Shape):
    id: str = Field(description="Permission id")
    title: str = Field(description="Title in the chosen language")
    description: str = Field(description="What it allows")
    sensitive: bool = Field(description="Highlighted on the consent screen")
    locked: bool = Field(description="Cannot be declined")
    reason: str = Field(description="The app's explanation")
    provider: Provider | None = Field(description="Set for another app's action")


class ConsentPreview(Shape):
    app: PreviewApp = Field(description="App as the student sees it")
    scopes: list[PreviewScope] = Field(description="Requested permissions")


class MiniContent(Shape):
    source: str = Field(description="`external` or `hosted`")
    url: str | None = Field(description="Address of an external app")
    slug: str = Field(description="Short name")
    scopes: list[str] = Field(description="Permissions of the mini-app")
    scope_reasons: dict[str, str] | None = Field(description="Why each is needed")
    optional_scopes: list[str] = Field(
        description="Permissions a student may decline; the rest are required"
    )


class MiniChange(MiniContent):
    revision: str = Field(description="Names the content under review")


class Mini(MiniContent):
    change: MiniChange | None = Field(description="Edit that awaits review")
    status: str = Field(description="Review state")
    submitted_at: datetime | None = Field(None, description="Sent for review at")
    reviewed_at: datetime | None = Field(None, description="Decided at")
    review_reason: str = Field(description="Reviewer's note")
    hidden: bool = Field(description="Removed from the catalogue")
    hidden_reason: str = Field(description="Why it was removed")
    position: int | None = Field(description="Place in the catalogue")
    revision: str = Field(description="Names the live content")


class App(Shape):
    id: str = Field(description="App id")
    name: str = Field(description="App name")
    description: str | None = Field(None, description="What the app does")
    url: str | None = Field(None, description="Home page")
    domain: str | None = Field(None, description="Domain of the callback")
    redirect_uri: str | None = Field(None, description="OAuth callback")
    scopes: list[str] = Field(description="Requested permissions")
    privacy_url: str | None = Field(None, description="Privacy policy")
    tos_url: str | None = Field(None, description="Terms of service")
    scope_reasons: dict[str, str] | None = Field(
        None, description="Why each permission is needed"
    )
    client_type: str | None = Field(None, description="`public` or `confidential`")
    device_flow: bool | None = Field(None, description="Device sign-in enabled")
    slug: str | None = Field(None, description="Prefix of the app's actions")
    review_reason: str | None = Field(None, description="Reviewer's note")
    submitted_at: datetime | None = Field(None, description="Sent for review at")
    reviewed_at: datetime | None = Field(None, description="Decided at")
    hosting: bool | None = Field(None, description="Hosting requested")
    subdomain: str | None = Field(None, description="Requested subdomain")
    status: str = Field(description="Review state")
    client_id: str | None = Field(None, description="Production client, empty at first")
    test_client_id: str | None = Field(None, description="Sandbox client")
    secret_rotation_required: bool = Field(
        False, description="The production secret was lost; create a new one"
    )
    mini: Mini | None = Field(None, description="Mini-app settings and review")
    login_url: str | None = Field(None, description="Page that starts sign-in")
    redirect_uris: list[str] = Field(description="Addresses the app signs in from")
    directory_hidden: bool = Field(description="Kept out of the public app list")
    icon_url: str = Field(description="Icon path, empty without an icon")
    testers: list[Tester] = Field(description="Sandbox testers")


class ScopeChoice(Shape):
    id: str = Field(description="Permission id")
    title: str = Field(description="Title in the chosen language")
    description: str = Field(description="What it allows")
    sensitive: bool = Field(description="Highlighted on the consent screen")
    locked: bool = Field(description="Cannot be declined")


class MiniSettings(Shape):
    mini: Mini | None = Field(description="`null` until the app has mini settings")
    available_scopes: list[ScopeChoice] = Field(description="What can be requested")
    special_scopes: list[str] = Field(description="Granted by an administrator")
    hosting_domain: str = Field(description="Domain of hosted apps")
    hosts_on: str = Field(description="Address of this app, empty before setup")


class DomainView(Shape):
    domain: str = Field(description="Custom domain")
    status: str = Field(description="`pending`, `verified` or `failing`")
    txt_name: str = Field(description="TXT record to create")
    txt_value: str = Field(description="Its value")
    cname_target: str = Field(description="Target of a CNAME record")
    a_records: list[str] = Field(description="Addresses for A records")
    error: str | None = Field(description="Result of the last check")
    checked_at: datetime | None = Field(description="Last DNS check")
    verified_at: datetime | None = Field(description="Last successful check")


class Domains(Shape):
    items: list[DomainView] = Field(description="Domains of the app")


class Localized(Shape):
    en: str = Field(description="English")
    ru: str = Field(description="Russian")
    uz: str = Field(description="Uzbek, old alphabet")
    uz_new: str = Field(description="Uzbek, new alphabet")
    tg: str = Field(description="Tajik")


class ActionView(Shape):
    id: str = Field(description="Permission id other apps request")
    name: str = Field(description="Action name")
    titles: Localized = Field(description="Consent titles")
    descriptions: Localized = Field(description="Consent descriptions")
    sensitive: bool = Field(description="Highlighted on the consent screen")
    status: str = Field(description="`draft`, `pending`, `approved` or `rejected`")
    withdrawn_at: datetime | None = Field(description="Set when withdrawn")
    review_reason: str | None = Field(description="Reviewer's note")
    created_at: datetime = Field(description="Declared at")
    submitted_at: datetime | None = Field(None, description="Sent for review at")
    reviewed_at: datetime | None = Field(description="Decided at")


class Actions(Shape):
    slug: str | None = Field(description="The app's action prefix")
    items: list[ActionView] = Field(description="Declared actions")


class KeyView(Shape):
    id: str = Field(description="Key id")
    mode: Literal["live", "test"] = Field(description="Which tokens it sees")
    prefix: str = Field(description="First characters of the key")
    created_at: datetime = Field(description="Created at")
    last_used_at: datetime | None = Field(description="Last request with it")
    revoked_at: datetime | None = Field(description="Set once revoked")


class NewKeyView(KeyView):
    key: str = Field(description="The secret, shown only in this answer")


class Keys(Shape):
    items: list[KeyView] = Field(description="Newest first")


class NoticeField(Shape):
    type: Literal["string", "integer", "number", "boolean"] = Field(
        description="Type of the value"
    )
    max_length: int = Field(description="Longest string")
    minimum: float = Field(description="Smallest number")
    maximum: float = Field(description="Largest number")


class NoticeTemplate(Shape):
    id: str = Field(description="Template id")
    app_id: str = Field(description="App id")
    app_name: str = Field(description="App name")
    text: str = Field(description="Text with `{{name}}` placeholders")
    fields: dict[str, NoticeField] = Field(description="One rule per placeholder")
    status: Literal["pending", "approved", "rejected", "revoked"] = Field(
        description="Review state"
    )
    revision: str = Field(description="Names the reviewed content")
    created_at: datetime | None = Field(None, description="Sent for review at")
    reviewed_at: datetime | None = Field(None, description="Decided at")
    review_reason: str | None = Field(None, description="Reviewer's note")
    replaces: str | None = Field(None, description="The template this one corrects")
    created_by_admin: bool = Field(
        False, description="Written by an administrator for this app"
    )


class Limits(Shape):
    per_sender: int = Field(description="Messages a student may send a day")
    per_app: int = Field(description="Messages of the whole app a day")
    per_recipient: int = Field(description="Messages one student may get a day")


class MessageLimits(Shape):
    limits: Limits = Field(description="Daily limits")
    used_today: int = Field(description="Messages of this app today")


# Device apps


class DeviceSubmitted(Shape):
    number: int = Field(description="Number of the device release")
    status: str = Field(description="`pending` until an administrator decides")


class DeviceRelease(Shape):
    number: int
    entry: str = Field(description="Path of the app that answers terminals")
    kinds: list[str]
    public: bool = Field(description="Opens without sign-in")
    doors: bool = Field(description="Asks for face recognition at doors")
    config: dict = Field(description="JSON Schema of the configuration")
    note: str
    status: str = Field(description="pending, approved, rejected or withdrawn")
    reason: str | None = None
    submitted_at: datetime
    decided_at: datetime | None = None
    hosting_version: int | None = None


class DeviceAssigned(Shape):
    terminal_id: str | None = Field(description="Null for a campus or location")
    name: str
    release: int
    config: dict


class DeviceReleases(Shape):
    items: list[DeviceRelease]
    assigned: list[DeviceAssigned]


class DeviceRolledBack(Shape):
    number: int = Field(description="Release the terminals now use")
    moved: int = Field(description="Assignments that changed")


# Examples. Every value is synthetic.

STUDENT_ID = "0123456789abcdef01234567"
APP_ID = "00000000-0000-4000-8000-000000000001"
CLIENT_ID = "00000000-0000-4000-8000-000000000002"
ROW_ID = "00000000-0000-4000-8000-000000000003"
WHEN = "2026-01-15T10:00:00Z"
LATER = "2026-01-15T11:00:00Z"

_STUDENT = {
    "nickname": "testanna",
    "photo_url": None,
    "campus": "Sandbox Campus",
    "wave": "SANDBOX",
    "parallel": "core",
    "tribe": "Sandbox Tribe",
}
_APP = {
    "id": APP_ID,
    "name": "Room Planner",
    "description": "Books study rooms.",
    "url": "https://rooms.example.org/",
    "domain": "rooms.example.org",
    "redirect_uri": "https://rooms.example.org/callback",
    "scopes": ["openid", "profile"],
    "privacy_url": "https://rooms.example.org/privacy",
    "tos_url": "https://rooms.example.org/terms",
    "scope_reasons": {},
    "client_type": "public",
    "device_flow": False,
    "status": "pending",
    "client_id": "",
    "test_client_id": CLIENT_ID,
    "icon_url": "",
    "mini": None,
    "login_url": None,
    "redirect_uris": ["https://rooms.example.org/callback"],
    "directory_hidden": False,
    "testers": [{"nickname": "testbek", "status": "pending"}],
}
_MINI = {
    "mini": {
        "source": "hosted",
        "url": "",
        "slug": "rooms",
        "scopes": ["openid"],
        "scope_reasons": {},
        "optional_scopes": [],
        "change": None,
        "status": "draft",
        "review_reason": "",
        "hidden": False,
        "hidden_reason": "",
        "position": None,
        "revision": "0" * 32,
    },
    "available_scopes": [
        {
            "id": "openid",
            "title": "Sign-in",
            "description": "Who you are",
            "sensitive": False,
            "locked": True,
        }
    ],
    "special_scopes": [],
    "hosting_domain": "apps.example.org",
    "hosts_on": "https://rooms.apps.example.org/",
}
_DOMAIN = {
    "domain": "rooms.example.org",
    "status": "pending",
    "txt_name": "_21id.rooms.example.org",
    "txt_value": "21id-verify=example",
    "cname_target": "rooms.apps.example.org",
    "a_records": ["192.0.2.10"],
    "error": None,
    "checked_at": None,
    "verified_at": None,
}
_TITLES = dict.fromkeys(("en", "ru", "uz", "uz_new", "tg"), "Book a room")
_ACTION = {
    "id": "app.rooms.book",
    "name": "book",
    "titles": _TITLES,
    "descriptions": dict.fromkeys(_TITLES, "Books a room for you"),
    "sensitive": False,
    "status": "draft",
    "withdrawn_at": None,
    "review_reason": None,
    "created_at": WHEN,
    "reviewed_at": None,
}
_KEY = {
    "id": ROW_ID,
    "mode": "test",
    "prefix": "21key_test_AbC123",
    "created_at": WHEN,
    "last_used_at": None,
    "revoked_at": None,
}
_TEMPLATE = {
    "id": ROW_ID,
    "app_id": APP_ID,
    "app_name": "Room Planner",
    "text": "Your room is ready at {{time}}",
    "fields": {
        "time": {
            "type": "string",
            "max_length": 200,
            "minimum": -1000000,
            "maximum": 1000000,
        }
    },
    "status": "pending",
    "revision": "0" * 32,
}

EXAMPLES: dict[type[Shape], dict] = {
    Introspection: {
        "active": True,
        "sub": STUDENT_ID,
        "client_id": CLIENT_ID,
        "client_name": "Planner",
        "scopes": ["app.rooms.book"],
        "sandbox": False,
        "expires_at": LATER,
    },
    ApiStudentPage: {"items": [_STUDENT], "next": None},
    SandboxStudents: {"items": [_STUDENT]},
    ApiContacts: {
        "telegram": "test_student",
        "phone": "+12025550100",
        "other": [{"label": "Email", "value": "student@example.org"}],
        "sharing": {"telegram": "students", "phone": "nobody", "other": "nobody"},
    },
    Communities: {"items": [{"id": "sandbox", "title": "Sandbox community"}]},
    MyCard: {
        "card": {
            "student_id": "00 000 001",
            "document": "DTST 000001",
            "issued_at": WHEN,
        }
    },
    SchoolData: {key: _STUDENT[key] for key in ("campus", "wave", "parallel", "tribe")},
    Accepted: {"id": ROW_ID, "status": "accepted"},
    SandboxAccepted: {
        "id": ROW_ID,
        "status": "accepted",
        "text": "Your room is ready at 12:00",
    },
    VisitorMiniApp: {
        "id": "6f1c2b7e-3a4d-4c55-9f0a-2b8d1e7c9a01",
        "slug": "planner",
        "name": "Planner",
        "icon_url": "",
        "description": "Plans your week",
        "url": "https://planner.21app.uz/",
    },
    PublicMiniApps: {
        "items": [
            {
                "slug": "rooms",
                "name": "Room Planner",
                "icon_url": "",
                "description": "Books study rooms.",
                "url": "https://rooms.apps.example.org/",
                "author": "testanna",
            }
        ]
    },
    PublicApps: {
        "items": [
            {
                "id": APP_ID,
                "name": "Room Planner",
                "description": "Books study rooms.",
                "icon_url": "",
                "author": "testanna",
                "has_mini": True,
                "mini_slug": "rooms",
                "open_url": "https://rooms.apps.example.org/",
                "sign_in": "direct",
                "widgets": 1,
            }
        ]
    },
    App: _APP,
    ClientSecret: {
        "client_id": CLIENT_ID,
        "client_secret": "example-secret-shown-once",
    },
    TestToken: {"token": "21test_example", "expires_at": LATER},
    ConsentPreview: {
        "app": {
            "name": "Room Planner",
            "description": "Books study rooms.",
            "domain": "rooms.example.org",
            "icon_url": "",
            "privacy_url": "https://rooms.example.org/privacy",
            "tos_url": "https://rooms.example.org/terms",
            "reviewed": False,
        },
        "scopes": [
            {
                "id": "openid",
                "title": "Sign-in",
                "description": "Who you are",
                "sensitive": False,
                "locked": True,
                "reason": "",
                "provider": None,
            }
        ],
    },
    MiniSettings: _MINI,
    DomainView: _DOMAIN,
    Domains: {"items": [_DOMAIN]},
    ActionView: _ACTION,
    Actions: {"slug": "rooms", "items": [_ACTION]},
    Keys: {"items": [_KEY]},
    NewKeyView: {**_KEY, "key": "21key_test_AbC123-example"},
    NoticeTemplate: _TEMPLATE,
    DeviceSubmitted: {"number": 2, "status": "pending"},
    DeviceReleases: {
        "items": [
            {
                "number": 1,
                "entry": "/api/device",
                "kinds": ["panel-480"],
                "public": True,
                "doors": False,
                "config": {"type": "object"},
                "note": "",
                "status": "approved",
                "reason": "",
                "submitted_at": WHEN,
                "decided_at": LATER,
                "hosting_version": 3,
            }
        ],
        "assigned": [
            {"terminal_id": ROW_ID, "name": "Hall", "release": 1, "config": {}}
        ],
    },
    DeviceRolledBack: {"number": 1, "moved": 2},
    MessageLimits: {
        "limits": {"per_sender": 10, "per_app": 100, "per_recipient": 3},
        "used_today": 4,
    },
}


# `responses=` builders


def _media(model, content, description):
    return {"model": model, "description": description, "content": content}


def ok(model, status=200):
    content = {"application/json": {"example": EXAMPLES[model]}}
    return {status: _media(model, content, "Success")}


def ok_list(model):
    content = {"application/json": {"example": [EXAMPLES[model]]}}
    return {200: _media(list[model], content, "Success")}


# The body of a success that has nothing to say.
NOTHING = {
    200: {
        "description": "Done. The body is `null`.",
        "content": {"application/json": {"schema": {"type": "null"}}},
    }
}

DESCRIPTIONS = {
    401: "Missing or invalid token",
    403: "Not allowed",
    404: "Not found",
    409: "Conflicts with the current state",
    422: "Invalid request",
    428: "A recent sign-in is required",
    429: "Limit reached",
}


def errors(coded=None, plain=None):
    """Error answers per status: `(code, message)` pairs and code-less texts."""
    coded, plain = coded or {}, plain or {}
    result = {}
    for status in sorted({*coded, *plain}):
        examples = {
            code: {"value": {"code": code, "message": text, "detail": text}}
            for code, text in coded.get(status, ())
        }
        for index, text in enumerate(plain.get(status, ())):
            examples[f"detail_{index + 1}"] = {"value": {"detail": text}}
        model = (
            ApiError | DetailError
            if status in coded and status in plain
            else ApiError
            if status in coded
            else DetailError
        )
        result[status] = _media(
            model,
            {"application/json": {"examples": examples}},
            DESCRIPTIONS[status],
        )
    return result


INVALID_TOKEN = ("invalid_token", "A valid access token is required")
BEARER = {
    401: [INVALID_TOKEN],
    403: [
        ("app_inactive", "This app is not active"),
        ("insufficient_scope", "Permission contacts:read is required"),
    ],
}
SANDBOX = {401: [("invalid_token", "A sandbox token is required")]}
SANDBOX_SCOPED = {
    **SANDBOX,
    403: [("insufficient_scope", "Permission contacts:read is required")],
}
CONSOLE = {
    401: [INVALID_TOKEN],
    403: [
        ("client_not_allowed", "This client may not manage apps"),
        ("insufficient_scope", "Permission apps:manage is required"),
    ],
}
APP_NOT_FOUND = "Application not found"
BAD_FIELD = "name: Field required"
RECENT = ("recent_sign_in_required", "Sign in again to continue.")


def console(coded=None, plain=None, *, app=True):
    """Errors of a console route; `app` when the path names an app."""
    coded, plain = coded or {}, plain or {}
    plain = {
        422: [BAD_FIELD],
        **({404: [APP_NOT_FOUND]} if app else {}),
        **plain,
    }
    merged = {
        status: [*CONSOLE.get(status, ()), *coded.get(status, ())]
        for status in {*CONSOLE, *coded}
    }
    return errors(merged, plain)
