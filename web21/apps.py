import re
from urllib.parse import parse_qs, quote, urlsplit

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

SCOPES = {
    "openid",
    "profile",
    "s21:campus",
    "email",
    "phone",
    "telegram",
    "offline_access",
}
LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"


class Application(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=2000)
    url: str = Field(max_length=1024)
    domain: str = Field(max_length=253)
    redirect_uri: str = Field(max_length=1024)
    scopes: list[str] = Field(min_length=1, max_length=32)
    hosting: bool = False
    subdomain: str = ""

    @model_validator(mode="after")
    def validate_request(self):
        if not re.fullmatch(rf"(?:{LABEL}\.)+[a-z]{{2,63}}", self.domain):
            raise ValueError("Use a plain DNS domain")
        if self.subdomain and not re.fullmatch(LABEL, self.subdomain):
            raise ValueError("Use a single subdomain label")
        for value in (self.url, self.redirect_uri):
            parts = urlsplit(value)
            if (
                parts.scheme != "https"
                or not parts.hostname
                or parts.username is not None
                or re.search(r'[\s\\<>"\x00-\x1f#]', value)
            ):
                raise ValueError("Invalid HTTPS URL")
        if set(parse_qs(urlsplit(self.redirect_uri).query, keep_blank_values=True)) & {
            "code",
            "scope",
            "state",
            "iss",
            "session_state",
            "error",
            "error_description",
            "error_uri",
        }:
            raise ValueError("Reserved OAuth callback parameter")
        if not self.redirect_uri.startswith("https://" + self.domain + "/"):
            raise ValueError("Callback must match domain")
        if (
            "openid" not in self.scopes
            or any(
                not re.fullmatch(r"[A-Za-z0-9:._-]{1,80}", scope)
                for scope in self.scopes
            )
            or len(set(self.scopes)) != len(self.scopes)
        ):
            raise ValueError("Invalid scopes")
        return self


def client_definition(app, app_id):
    return {
        "client_id": app_id,
        "client_name": app["name"],
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code"]
        + (["refresh_token"] if "offline_access" in app["scopes"] else []),
        "response_types": ["code"],
        "scope": " ".join(app["scopes"]),
        "redirect_uris": [app["redirect_uri"]],
        "allowed_cors_origins": ["https://" + app["domain"]],
    }


def client_path(client_id: str) -> str:
    if not isinstance(client_id, str) or not re.fullmatch(
        r"[A-Za-z0-9_-]{1,128}", client_id
    ):
        raise ValueError("Invalid client id")
    return "/admin/clients/" + quote(client_id, safe="")


def approve(db, hydra, app_id):
    app = db.web_apps.find_one_and_update(
        {"_id": app_id, "status": {"$in": ["pending", "approving"]}},
        {"$set": {"status": "approving"}},
    )
    if not app:
        raise ValueError("No pending application")
    client = client_definition(app, app_id)
    response = hydra.post("/admin/clients", json=client)
    if response.status_code == 409:
        stored = hydra.get(client_path(app_id)).raise_for_status().json()
        if any(stored.get(k) != v for k, v in client.items()):
            raise ValueError("Existing client differs")
    else:
        response.raise_for_status()
    db.web_apps.update_one(
        {"_id": app_id, "status": "approving"},
        {"$set": {"status": "approved", "client_id": app_id}},
    )


CONSENTS = "/admin/oauth2/auth/sessions/consent"


def grants(hydra: httpx.Client, subject: str):
    result = {}
    try:
        params = {"subject": subject}
        for _ in range(100):
            response = hydra.get(CONSENTS, params=params).raise_for_status()
            for row in response.json() or []:
                if not row.get("grant_scope") or not (
                    row.get("remember") or "offline_access" in row["grant_scope"]
                ):
                    continue
                client = row["consent_request"]["client"]
                key = client["client_id"]
                item = result.setdefault(
                    key,
                    {
                        "client_id": key,
                        "name": client.get("client_name") or key,
                        "scopes": [],
                    },
                )
                item["scopes"] = sorted(
                    set(item["scopes"]) | set(row.get("grant_scope") or [])
                )
            if "next" not in response.links:
                break
            params["page_token"] = parse_qs(
                urlsplit(response.links["next"]["url"]).query
            )["page_token"][0]
        else:
            raise ValueError("Too many pages")
    except httpx.HTTPError, KeyError, ValueError, TypeError:
        raise HTTPException(503, "OAuth access list unavailable") from None
    return list(result.values())


def set_security_review(hydra: httpx.Client, client_id: str, reviewed: bool):
    """Only operators can mark a specific registered client as code-reviewed."""
    path = client_path(client_id)
    current = hydra.get(path).raise_for_status().json()
    metadata = current.get("metadata") or {}
    hydra.patch(
        path,
        json=[
            {
                "op": "add",
                "path": "/metadata",
                "value": {**metadata, "security_reviewed": reviewed},
            }
        ],
    ).raise_for_status()
