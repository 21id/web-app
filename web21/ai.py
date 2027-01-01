"""The AI API for mini-apps: /api/v1/ai, in the OpenAI format, answered by Anthropic.

Text goes through and is never kept: not in the database, not in logs, not in errors.
The provider's own error texts never reach an app.
"""

import asyncio
import json
import logging
from collections import Counter
from typing import Any, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.requests import ClientDisconnect

from . import ai_meter, app_keys, developers, mini_apps, mini_runtime
from .administration import audit, operator
from .ai_format import Answer, Refused
from .ai_format import Request as Chat
from .developers import Problem
from .onboarding import digest
from .review_items import difference
from .sessions import now, require_recent

router = APIRouter()
log = logging.getLogger(__name__)

SCOPE = "ai:use"
PROVIDER = "https://api.anthropic.com"
MAX_BODY = 8 * 1024 * 1024
# The app host ends an answer after 120 seconds; the last words must still arrive.
DEADLINE = 110
# Silence between two parts of an answer that no proxy on the way ends.
PING = 10
# Requests at once: of one app, of one student, and in this process.
APP_SLOTS, STUDENT_SLOTS, ALL_SLOTS = 8, 2, 24
PER_MINUTE = 120
# Counted first, so one student cannot use up the app's share of the minute.
STUDENT_PER_MINUTE = 10


async def indexes(db):
    ai_meter.indexes(db)


def client(base_url=PROVIDER):
    # The time between two parts of a stream: the provider sends pings meanwhile.
    timeout = httpx.Timeout(60, connect=10)
    return httpx.AsyncClient(base_url=base_url, timeout=timeout)


async def close(state):
    """Let running answers settle before the process ends; the rest expires."""
    tasks = getattr(state, "ai_tasks", None)
    if tasks:
        await asyncio.wait(tasks, timeout=10)
    await state.ai_http.aclose()


def unavailable():
    return Problem(
        503,
        "ai_unavailable",
        "AI is unavailable",
        headers={"Retry-After": "10"},
        retry_after=10,
    )


def busy():
    return mini_runtime.too_many(1)


def refusal(error):
    """The platform's error and OpenAI's in one body."""
    if isinstance(error, Refused):
        status = {"model_not_allowed": 403, "request_too_large": 413}.get(
            error.code, 400
        )
        error = Problem(status, error.code, error.message, param=error.param)
    elif isinstance(error, ai_meter.Limit):
        error = Problem(
            429,
            error.code,
            error.message,
            headers={"Retry-After": str(error.retry_after)},
            retry_after=error.retry_after,
        )
    detail = error.detail
    if not isinstance(detail, dict):
        detail = {"code": "unavailable", "message": str(detail)}
    shown = {
        "message": detail["message"],
        "type": "invalid_request_error" if error.status_code < 429 else "api_error",
        "code": detail["code"],
        "param": detail.get("param"),
    }
    return JSONResponse(
        {**detail, "detail": detail["message"], "error": shown},
        status_code=error.status_code,
        headers=error.headers,
    )


# Who asks


def server_only():
    return Problem(403, "server_only", "Call the AI API from the app's server")


def from_browser(db, request):
    """The public URL: the session, and for an app hosted elsewhere its server key.

    The browser holds the session, so it alone proves nothing about who asks.
    """
    header = request.headers.get("Authorization", "")
    raw = header.removeprefix("Bearer ") if header.startswith("Bearer ") else ""

    def proof(row):
        if row["mini"]["source"] == "hosted":
            return False
        key = request.headers.get("X-21ID-App-Key", "")
        found = app_keys.lookup(db, key)
        return bool(found) and found[0]["_id"] == row["_id"] and found[1] == "live"

    return raw, proof


def from_host(request):
    """The host's channel, its token already checked: it says which app is asking."""
    app_id = request.headers.get("X-21ID-App", "")

    def proof(row):
        return row["_id"] == app_id and row["mini"]["source"] == "hosted"

    return request.headers.get("X-21ID-Session", ""), proof


def caller(state, raw, proof):
    """(app, user, limits, settings) of a student who allowed this app to use AI."""
    db = state.db
    if not raw:
        raise Problem(401, "unauthenticated", "The student has not signed in")
    ended = Problem(401, "invalid_session", "The session has ended")
    if not raw.startswith("21mini_") or len(raw) > 200:
        raise ended
    session = db.mini_sessions.find_one({"_id": digest(raw)}, {"app_id": 1})
    row = mini_apps.mini_app(db, session["app_id"]) if session else None
    if not row:
        raise ended
    if not proof(row):
        raise server_only()
    if row["status"] in ("suspended", "rejected"):
        raise Problem(403, "app_inactive", "This app is not active")
    user, scopes = mini_runtime.resolve_session(state, row, raw)
    if user.get("account_type"):
        raise Problem(403, "not_a_student", "AI is for students only")
    if not mini_apps.listed(row):
        raise Problem(403, "sandbox", "AI works after the app is approved")
    if SCOPE not in scopes:
        raise mini_runtime.insufficient(SCOPE)
    settings = ai_meter.settings(db)
    limits = ai_meter.app_settings(row, settings)
    if not limits["enabled"]:
        raise Problem(403, "ai_disabled", "An administrator turned AI off for this app")
    if not settings["enabled"] or not state.settings.anthropic_api_key:
        raise unavailable()
    return row, user, limits, settings


class Slots:
    """Requests running in this process. Used from the event loop only."""

    def __init__(self):
        self.used = Counter()

    def enter(self, app_id, user_id):
        keys = {"all": ALL_SLOTS, app_id: APP_SLOTS, user_id: STUDENT_SLOTS}
        if any(self.used[key] >= size for key, size in keys.items()):
            raise busy()
        self.used.update(keys.keys())
        left = False

        def leave():
            nonlocal left
            if not left:
                left = True
                self.used.subtract(keys.keys())
                for key in keys:
                    if not self.used[key]:
                        del self.used[key]

        return leave


slots = Slots()


async def read(request):
    """The body, refused as soon as it is too long."""
    too_large = Refused("request_too_large", "The request is over 8 MB", None)
    if int(request.headers.get("Content-Length") or 0) > MAX_BODY:
        raise too_large
    parts, size = [], 0
    async for part in request.stream():
        size += len(part)
        if size > MAX_BODY:
            raise too_large
        parts.append(part)
    try:
        return json.loads(b"".join(parts))
    except ValueError, RecursionError:
        raise Refused("invalid_request", "The body is not JSON", None) from None


# The provider


class Failed(Exception):
    """`reason`: what the app is told. `billed`: the provider may have worked on it."""

    def __init__(self, reason, *, billed):
        super().__init__(reason)
        self.reason, self.billed = reason, billed


async def events(response):
    """The JSON of each server-sent event."""
    async for line in response.aiter_lines():
        if line.startswith("data:"):
            yield json.loads(line[5:])


async def talk(state, chat, answer, emit):
    """One request to the provider, with its deltas passed on as they come."""
    headers = {
        "x-api-key": state.settings.anthropic_api_key,
        "anthropic-version": chat.version,
    }
    sent = state.ai_http.stream(
        "POST", "/v1/messages", json=chat.provider, headers=headers
    )
    try:
        async with asyncio.timeout(DEADLINE), sent as response:
            if response.status_code != 200:
                # The body may quote the request: only the number is written down.
                log.warning("AI provider answered %s", response.status_code)
                wrong = response.status_code in (400, 413, 422)
                raise Failed("refused" if wrong else "unavailable", billed=False)
            async for event in events(response):
                if event.get("type") == "error":
                    log.warning("AI provider ended a stream with an error")
                    raise Failed("unavailable", billed=answer.started)
                for delta in answer.feed(event):
                    emit(delta)
    except httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout:
        raise Failed("unavailable", billed=False) from None
    except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError) as error:
        # The name only: the text of these errors can hold parts of the answer.
        log.warning("AI request failed: %s", type(error).__name__)
        raise Failed("unavailable", billed=True) from None
    if not answer.complete or answer.finish is None:
        # Cut off, or the schema was not met: the provider says to discard it.
        raise Failed("unavailable", billed=True)


def problem_of(failure):
    if failure.reason == "refused":
        return Refused(
            "invalid_request",
            "The model did not accept this request: check the messages, tools and schema",
            None,
        )
    return unavailable()


async def work(state, chat, model, reservation, leave, queue):
    """Runs to its end even when the app stops listening, so the real use is known."""
    answer = Answer()
    status, outcome = "failed", None
    # What an interrupted request may have cost at most.
    cost = reservation.cost
    try:
        await talk(state, chat, answer, queue.put_nowait)
        status, outcome = "ok", answer
    except Failed as failure:
        outcome = problem_of(failure)
        if not failure.billed:
            cost = 0
        elif answer.started:
            cost = ai_meter.price(model, answer.input_tokens, chat.max_tokens)
    finally:
        if status == "ok":
            cost = ai_meter.price(model, answer.input_tokens, answer.output_tokens)
        used = (answer.input_tokens, answer.output_tokens)
        try:
            await asyncio.to_thread(reservation.close, status, cost, *used)
        finally:
            leave()
            # Last, so an app that asks again at once finds its limits settled.
            queue.put_nowait(outcome or unavailable())


def start(state, *args):
    tasks = state.ai_tasks = getattr(state, "ai_tasks", None) or set()
    task = asyncio.create_task(work(state, *args))
    tasks.add(task)
    task.add_done_callback(tasks.discard)


def chunk(chat, reservation, created, delta, finish=None, **extra):
    choice = {"index": 0, "delta": delta, "finish_reason": finish}
    body = {
        "id": "chatcmpl-" + reservation.rid,
        "object": "chat.completion.chunk",
        "created": created,
        "model": chat.model,
        "choices": [choice],
        **extra,
    }
    return f"data: {json.dumps(body, ensure_ascii=False)}\n\n"


async def stream(chat, reservation, created, first, queue):
    item = first
    while isinstance(item, dict):
        yield chunk(chat, reservation, created, item)
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), PING)
                break
            except TimeoutError:
                yield ": ping\n\n"
    if isinstance(item, Answer):
        yield chunk(chat, reservation, created, {}, item.finish, usage=item.usage())
        yield "data: [DONE]\n\n"
    else:
        body = json.loads(bytes(refusal(item).body))
        yield f"data: {json.dumps({'error': body['error']})}\n\n"


CHAT_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "application/json": {
                "schema": {
                    "type": "object",
                    "required": ["model", "messages"],
                    "additionalProperties": False,
                    "properties": {
                        "model": {"type": "string", "enum": list(ai_meter.MODELS)},
                        "messages": {"type": "array", "items": {"type": "object"}},
                        "stream": {"type": "boolean"},
                        "max_tokens": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 4096,
                            "default": 1024,
                        },
                        "temperature": {"type": "number"},
                        "stop": {
                            "anyOf": [
                                {"type": "string"},
                                {"type": "array", "items": {"type": "string"}},
                            ]
                        },
                        "tools": {"type": "array", "items": {"type": "object"}},
                        "tool_choice": {},
                        "response_format": {"type": "object"},
                    },
                },
                "example": {
                    "model": "21id-fast",
                    "messages": [{"role": "user", "content": "Say hello"}],
                },
            }
        },
    }
}
ANSWER = {
    "id": "chatcmpl-5f0c",
    "object": "chat.completion",
    "created": 1798761600,
    "model": "21id-fast",
    "choices": [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "Hello!"},
            "finish_reason": "stop",
        }
    ],
    "usage": {"prompt_tokens": 9, "completion_tokens": 3, "total_tokens": 12},
}
LISTED = {
    "object": "list",
    "data": [{"id": "21id-fast", "object": "model", "created": 0, "owned_by": "21id"}],
}


def answers(description, example):
    """OpenAI's own shapes: an example says more here than a schema of ours."""
    fields = {
        key: {"type": "array", "items": {"type": "object"}}
        if isinstance(value, list)
        else {"type": "object"}
        if isinstance(value, dict)
        else {"type": "integer" if isinstance(value, int) else "string"}
        for key, value in example.items()
    }
    schema = {"type": "object", "required": list(fields), "properties": fields}
    content = {"application/json": {"schema": schema, "example": example}}
    return {200: {"description": description, "content": content}, **ERRORS}


ERRORS: dict[int | str, dict[str, Any]] = {
    400: {"description": "`unsupported_parameter` or `invalid_request`"},
    401: {"description": "`unauthenticated` or `invalid_session`"},
    403: {
        "description": "`server_only`, `not_a_student`, `insufficient_scope`, "
        "`model_not_allowed`, `ai_disabled`, `sandbox` or `app_inactive`"
    },
    413: {"description": "`request_too_large`"},
    429: {
        "description": "`student_limit`, `app_budget`, `ai_budget` or `rate_limited`, "
        "with Retry-After"
    },
    503: {"description": "`ai_unavailable`"},
}


@router.post(
    "/api/v1/ai/chat/completions",
    openapi_extra=CHAT_BODY,
    responses=answers(
        "The answer. With `stream`, server-sent events of `chat.completion.chunk` "
        "instead, ended by `[DONE]`; the last chunk holds `usage`.",
        ANSWER,
    ),
)
async def completions(request: Request):
    """OpenAI's chat completions, for the server of an app hosted elsewhere."""
    return await answered(request, from_browser(request.app.state.db, request))


@router.post(
    "/api/internal/mini/ai/chat/completions",
    dependencies=[Depends(mini_runtime.runtime)],
    openapi_extra=CHAT_BODY,
    responses=answers("As `/api/v1/ai/chat/completions`", ANSWER),
)
async def hosted_completions(request: Request):
    """The same for a hosted app, asked by the host on its behalf."""
    return await answered(request, from_host(request))


async def answered(request, asking):
    try:
        return await complete(request, *asking)
    except (HTTPException, Refused, ai_meter.Limit) as error:
        return refusal(error)
    except RecursionError:
        return refusal(Refused("invalid_request", "The body is nested too deep", None))
    except ClientDisconnect:
        return JSONResponse(None, status_code=400)


async def complete(request, raw, proof):
    state = request.app.state
    row, user, limits, settings = await asyncio.to_thread(caller, state, raw, proof)
    allowed = {
        name: model
        for name, model in settings["models"].items()
        if name in limits["models"]
    }
    for key, limit in (
        (f"ai:{row['_id']}:{user['_id']}", STUDENT_PER_MINUTE),
        ("ai:" + row["_id"], PER_MINUTE),
    ):
        if not await asyncio.to_thread(mini_runtime.spend, state.redis, key, limit):
            raise mini_runtime.too_many(60)
    leave = slots.enter(row["_id"], str(user["_id"]))
    queue: asyncio.Queue = asyncio.Queue()
    try:
        body = await read(request)
        chat = await asyncio.to_thread(Chat, body, allowed)
        model = allowed[chat.model]
        reservation = await asyncio.to_thread(
            ai_meter.Reservation,
            state.db,
            row["_id"],
            user["_id"],
            chat.model,
            ai_meter.price(model, chat.tokens, chat.max_tokens),
            limits,
            settings["cap_usd"],
        )
    except BaseException:
        leave()
        raise
    start(state, chat, model, reservation, leave, queue)
    created = int(now().timestamp())
    # Waiting for the first part lets a refusal keep its own status.
    first = await queue.get()
    if not isinstance(first, (dict, Answer)):
        raise first
    if chat.stream:
        return StreamingResponse(
            stream(chat, reservation, created, first, queue),
            media_type="text/event-stream",
            # nginx would hold the parts back.
            headers={"X-Accel-Buffering": "no"},
        )
    while isinstance(first, dict):
        first = await queue.get()
    if not isinstance(first, Answer):
        raise first
    message = first.message(json_object=chat.json_object)
    return {
        "id": "chatcmpl-" + reservation.rid,
        "object": "chat.completion",
        "created": created,
        "model": chat.model,
        "choices": [{"index": 0, "message": message, "finish_reason": first.finish}],
        "usage": first.usage(),
    }


@router.get("/api/v1/ai/models", responses=answers("Models this app may use", LISTED))
def models(request: Request):
    """The models this app may use."""
    return listing(request, from_browser(request.app.state.db, request))


@router.get(
    "/api/internal/mini/ai/models",
    dependencies=[Depends(mini_runtime.runtime)],
    responses=answers("Models this app may use", LISTED),
)
def hosted_models(request: Request):
    """The same for a hosted app, asked by the host on its behalf."""
    return listing(request, from_host(request))


def listing(request, asking):
    try:
        limits = caller(request.app.state, *asking)[2]
    except HTTPException as error:
        return refusal(error)
    return {
        "object": "list",
        "data": [
            {"id": name, "object": "model", "created": 0, "owned_by": "21id"}
            for name in ai_meter.MODELS
            if name in limits["models"]
        ],
    }


# Administrators and developers


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


Dollars = Field(ge=0, le=10_000, allow_inf_nan=False)
Price = Field(gt=0, le=1_000, allow_inf_nan=False)
ModelName = Literal["21id-fast", "21id-smart"]


class Model(Strict):
    provider_id: str = Field(pattern=r"^claude-[a-z0-9.-]{1,80}$")
    input_usd: float = Price
    output_usd: float = Price
    sampling: bool
    forced_tools: bool
    thinking: Literal["off", "low", "default"]


class Settings(Strict):
    enabled: bool
    cap_usd: float = Dollars
    app_budget_usd: float = Dollars
    student_day: int = Field(ge=0, le=10_000)
    models: dict[ModelName, Model] = Field(min_length=2)
    reason: str = Field(min_length=4, max_length=240)


class AppLimits(Strict):
    """Null keeps what is set for all apps."""

    enabled: bool
    budget_usd: float | None = Dollars
    student_day: int | None = Field(ge=0, le=10_000)
    models: list[ModelName] = Field(max_length=2)
    reason: str = Field(min_length=4, max_length=240)


def settings_view(state):
    return {
        **ai_meter.settings(state.db),
        # Whether the server has a key, never the key.
        "configured": bool(state.settings.anthropic_api_key),
        "usage": ai_meter.total(state.db, ai_meter.ALL),
    }


@router.get("/api/admin/ai")
def get_settings(request: Request):
    return settings_view(operator(request)[0])


@router.put("/api/admin/ai")
def save_settings(payload: Settings, request: Request):
    state, actor = operator(request)
    require_recent(request)
    before = ai_meter.settings(state.db)
    after = payload.model_dump(exclude={"reason"})
    state.db.ai_settings.update_one({"_id": "ai"}, {"$set": after}, upsert=True)
    audit(
        state,
        actor,
        "ai.settings",
        "ai",
        reason=payload.reason,
        **difference(before, after),
    )
    return settings_view(state)


def app_view(state, app):
    """Limits and use of one app; the same for its developer and administrators."""
    common = ai_meter.settings(state.db)
    own = app.get("ai") or {}
    return {
        **ai_meter.app_settings(app, common),
        "available": common["enabled"] and bool(state.settings.anthropic_api_key),
        "declared": SCOPE in (app.get("mini") or {}).get("scopes", []),
        "own": {key: own.get(key) for key in ("budget_usd", "student_day")},
        "usage": ai_meter.total(state.db, "app:" + app["_id"]),
        "days": ai_meter.days(state.db, app["_id"]),
    }


@router.get("/api/admin/apps/{key}/ai")
def get_app(key: UUID, request: Request):
    state, _ = operator(request)
    app = state.db.web_apps.find_one({"_id": str(key)})
    if not app:
        raise Problem(404, "app_not_found", "Application not found")
    return app_view(state, app)


@router.put("/api/admin/apps/{key}/ai")
def save_app(key: UUID, payload: AppLimits, request: Request):
    state, actor = operator(request)
    require_recent(request)
    chosen = payload.model_dump(exclude={"reason"}, exclude_none=True)
    chosen["models"] = [m for m in ai_meter.MODELS if m in chosen["models"]]
    old = state.db.web_apps.find_one_and_update(
        {"_id": str(key)}, {"$set": {"ai": chosen}}
    )
    if not old:
        raise Problem(404, "app_not_found", "Application not found")
    common = ai_meter.settings(state.db)
    app = {**old, "ai": chosen}
    audit(
        state,
        actor,
        "app.ai",
        key,
        subject=old["owner"],
        app_id=old["_id"],
        reason=payload.reason,
        **difference(
            ai_meter.app_settings(old, common), ai_meter.app_settings(app, common)
        ),
    )
    return app_view(state, app)


@router.get("/api/apps/{key}/ai")
def own_app(key: UUID, request: Request):
    return app_view(request.app.state, developers.own(request, key))
