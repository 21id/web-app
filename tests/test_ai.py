"""The AI API against a local stand-in for the provider. Synthetic only.

Portal, provider and client are separate servers on real sockets: streams, disconnects and
parallel requests behave as they do in production. With TEST_MONGO_URI the limits run on
a real MongoDB, in a database of their own.
"""

import base64
import json
import logging
import os
import socket
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import httpx
import pytest
import uvicorn
from bson import ObjectId
from pymongo import MongoClient

from web21 import account_deletion, ai, ai_format, ai_meter, data_export
from web21.main import app
from web21.sessions import now

from .test_mini_apps import RUNTIME
from .test_mini_apps import admin as make_admin
from .test_mini_apps import client as client
from .test_mini_apps import world as world

SECRET = "the-secret-words-of-a-student"
# What the host of the apps calls, on a path the proxy never serves.
HOSTED = "/api/internal/mini/ai"
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 64).decode()
USAGE = {"input_tokens": 100, "output_tokens": 1}


def sse(kind, **data):
    return f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n"


def opening(usage=USAGE):
    return sse("message_start", message={"id": "msg_x", "usage": usage})


def ending(reason="end_turn", output=20):
    return [
        sse(
            "message_delta",
            delta={"stop_reason": reason},
            usage={"output_tokens": output},
        ),
        sse("message_stop"),
    ]


def says(*parts, **end):
    return [
        opening(),
        sse("content_block_start", index=0, content_block={"type": "text", "text": ""}),
        sse("ping"),
        *(
            sse("content_block_delta", index=0, delta={"type": "text_delta", "text": p})
            for p in parts
        ),
        sse("content_block_stop", index=0),
        *ending(**end),
    ]


class Provider(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.seen = []
        self.status = 200
        self.script = says("Hello", " there")
        self.delay = 0.0
        # Held until set, to keep requests open together.
        self.gate = threading.Event()
        self.gate.set()
        self.finished = 0


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        server = self.server
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        server.seen.append((self.path, dict(self.headers), body))
        self.send_response(server.status)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if server.status != 200:
            error = {"message": "quoted: " + json.dumps(body)}
            self.wfile.write(json.dumps({"type": "error", "error": error}).encode())
            return
        for index, part in enumerate(server.script):
            if index == 1:
                server.gate.wait(10)
            self.wfile.write(part.encode())
            self.wfile.flush()
            time.sleep(server.delay)
        server.finished += 1


class Ai:
    """A mini-app whose student may use AI, and its server's calls."""

    def __init__(self, world, provider, url):
        self.world, self.provider, self.url = world, provider, url
        self.db = world.db
        self.key = world.app("ai:use", "contacts:read")
        world.consent(self.key, "ai:use", "contacts:read")
        self.session = world.session(self.key)

    def post(self, session=None, **body):
        body = {
            "model": "21id-fast",
            "messages": [{"role": "user", "content": SECRET}],
            **body,
        }
        return httpx.post(
            self.url + HOSTED + "/chat/completions",
            # Escaped, so that broken characters can be sent too.
            content=json.dumps(body),
            headers=self.host(session),
            timeout=20,
        )

    def host(self, session=None, key=None):
        """The headers of the host, asking for one of its apps."""
        session = session or self.session
        if key is None:
            row = self.db.mini_sessions.find_one({"_id": ai.digest(session)})
            key = row["app_id"] if row else self.key
        return {**RUNTIME, "X-21ID-App": key, "X-21ID-Session": session}

    def limits(self, **values):
        self.db.web_apps.update_one({"_id": self.key}, {"$set": {"ai": values}})

    def total(self, key=None):
        key = f"{key or 'app:' + self.key}:{ai_meter.month_of(now())}"
        return self.db.ai_totals.find_one({"_id": key}) or {}

    def student(self):
        """Another signed-in student of the same app."""
        uid = ObjectId()
        raw = "21mini_" + uuid4().hex
        self.db.user.insert_one(
            {"_id": uid, "is_verified": True, "nickname": "other", "telegram_id": 5}
        )
        self.db.mini_consents.insert_one(
            {
                "_id": uuid4().hex,
                "app_id": self.key,
                "user_id": uid,
                "scopes": ["ai:use"],
                "asked": ["ai:use", "contacts:read"],
            }
        )
        self.db.mini_sessions.insert_one(
            {
                "_id": ai.digest(raw),
                "app_id": self.key,
                "user_id": uid,
                "account": [5, "other"],
                "scopes": ["openid", "ai:use"],
                "via": "launch",
                "expires_at": now() + timedelta(hours=1),
            }
        )
        return raw


@pytest.fixture
def provider():
    server = Provider()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.gate.set()
    server.shutdown()
    server.server_close()


@pytest.fixture
def chat(world, provider):
    app.state.settings.anthropic_api_key = "<API_KEY>"
    app.state.ai_http = ai.client(f"http://127.0.0.1:{provider.server_port}")
    app.state.ai_tasks = set()
    ai.slots.used.clear()
    ai_meter.indexes(world.db)
    listener = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
    thread = threading.Thread(target=server.run, args=([listener],), daemon=True)
    thread.start()
    until(lambda: server.started)
    yield Ai(world, provider, f"http://127.0.0.1:{listener.getsockname()[1]}")
    provider.gate.set()
    server.should_exit = True
    thread.join(10)


def until(ready):
    for _ in range(500):
        if ready():
            return
        time.sleep(0.01)
    raise AssertionError("Timed out")


def code(response):
    body = response.json()
    assert body["error"]["code"] == body["code"]
    return response.status_code, body["code"]


def chunks(text):
    data = [line[6:] for line in text.splitlines() if line.startswith("data: ")]
    assert data[-1] == "[DONE]"
    return [json.loads(item) for item in data[:-1]]


# The format


def test_an_answer_and_its_price(chat):
    answer = chat.post(max_tokens=50)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["object"] == "chat.completion" and body["model"] == "21id-fast"
    assert body["choices"] == [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "Hello there"},
            "finish_reason": "stop",
        }
    ]
    assert body["usage"]["total_tokens"] == 120
    path, headers, sent = chat.provider.seen[0]
    assert path == "/v1/messages" and headers["anthropic-version"] == "2026-10-21"
    assert sent == {
        "model": "claude-haiku-5-5",
        "max_tokens": 50,
        "stream": True,
        "thinking": {"type": "disabled"},
        "messages": [{"role": "user", "content": [{"type": "text", "text": SECRET}]}],
    }
    (row,) = chat.db.ai_usage.find()
    # 100 tokens at $0.10 and 20 at $0.50 a million.
    assert (row["cost_usd_micros"], row["status"]) == (20, "ok")
    assert (row["input_tokens"], row["output_tokens"]) == (100, 20)
    for key in (None, "all"):
        total = chat.total(key)
        assert (total["spent"], total["held"], total["open"]) == (20, 20, {})


def test_a_stream_arrives_in_parts(chat):
    chat.provider.delay = 0.05
    began, times, text = time.monotonic(), [], ""
    with httpx.stream(
        "POST",
        chat.url + HOSTED + "/chat/completions",
        json={
            "model": "21id-fast",
            "stream": True,
            "messages": [{"role": "user", "content": "x"}],
        },
        headers=chat.host(),
    ) as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        for part in response.iter_text():
            times.append(time.monotonic() - began)
            text += part
    assert times[-1] - times[0] > 0.15
    parts = chunks(text)
    assert parts[0]["choices"][0]["delta"]["role"] == "assistant"
    words = [p["choices"][0]["delta"].get("content", "") for p in parts]
    assert "".join(words) == "Hello there"
    assert parts[-1]["choices"][0]["finish_reason"] == "stop"
    assert parts[-1]["usage"]["completion_tokens"] == 20
    assert {p["object"] for p in parts} == {"chat.completion.chunk"}


TOOL = {
    "type": "function",
    "function": {
        "name": "weather",
        "description": "Weather of a city",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}}},
    },
}


def test_tools_round_trip(chat):
    chat.provider.script = [
        opening(),
        sse(
            "content_block_start",
            index=0,
            content_block={"type": "thinking", "thinking": ""},
        ),
        sse(
            "content_block_delta",
            index=0,
            delta={"type": "thinking_delta", "thinking": "hidden"},
        ),
        sse("content_block_stop", index=0),
        sse(
            "content_block_start",
            index=1,
            content_block={
                "type": "tool_use",
                "id": "toolu_1",
                "name": "weather",
                "input": {},
            },
        ),
        *(
            sse(
                "content_block_delta",
                index=1,
                delta={"type": "input_json_delta", "partial_json": part},
            )
            for part in ("", '{"city":', ' "Tashkent"}')
        ),
        sse("content_block_stop", index=1),
        *ending("tool_use"),
    ]
    asked = {"tools": [TOOL], "tool_choice": "required"}
    first = chat.post(**asked).json()["choices"][0]
    assert first["finish_reason"] == "tool_calls"
    call = {
        "id": "toolu_1",
        "type": "function",
        "function": {"name": "weather", "arguments": '{"city": "Tashkent"}'},
    }
    assert first["message"] == {
        "role": "assistant",
        "content": None,
        "tool_calls": [call],
    }
    assert chat.provider.seen[0][2]["tool_choice"] == {"type": "any"}

    streamed = chunks(chat.post(stream=True, **asked).text)
    assert "hidden" not in json.dumps(streamed)
    calls = [
        part
        for p in streamed
        for part in p["choices"][0]["delta"].get("tool_calls", [])
    ]
    assert calls[0]["id"] == "toolu_1" and calls[0]["function"]["name"] == "weather"
    text = "".join(c["function"]["arguments"] for c in calls)
    assert json.loads(text) == {"city": "Tashkent"}

    chat.provider.script = says("Sunny")
    done = chat.post(
        tools=[TOOL],
        messages=[
            {"role": "system", "content": "Be short"},
            {"role": "user", "content": "Weather?"},
            first["message"],
            {"role": "tool", "tool_call_id": "toolu_1", "content": "30 degrees"},
        ],
    )
    assert done.json()["choices"][0]["message"]["content"] == "Sunny"
    sent = chat.provider.seen[-1][2]
    assert sent["system"] == "Be short"
    assert sent["messages"][1:] == [
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "weather",
                    "input": {"city": "Tashkent"},
                }
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_1",
                    "content": [{"type": "text", "text": "30 degrees"}],
                }
            ],
        },
    ]


def test_json_answers(chat):
    schema = {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}},
        "required": ["ok"],
        "additionalProperties": False,
    }
    given = {"name": "answer", "schema": schema, "strict": True}
    chat.provider.script = says('{"ok": true}')
    form = {"type": "json_schema", "json_schema": given}
    answer = chat.post(response_format=form).json()
    assert json.loads(answer["choices"][0]["message"]["content"]) == {"ok": True}
    sent = chat.provider.seen[-1][2]
    assert sent["output_config"]["format"] == {"type": "json_schema", "schema": schema}
    # The schema was not met: the provider says to discard such an answer.
    chat.provider.script = says("{", reason="schema_enforcement_failed")
    assert code(chat.post(response_format=form)) == (503, "ai_unavailable")
    chat.provider.script = says('```json\n{"a": 1}\n```')
    answer = chat.post(response_format={"type": "json_object"}).json()
    assert answer["choices"][0]["message"]["content"] == '{"a": 1}'
    assert "JSON" in chat.provider.seen[-1][2]["system"]


def picture(data=PNG, kind="image/png"):
    url = f"data:{kind};base64,{data}"
    return {"type": "image_url", "image_url": {"url": url}}


def test_images(chat):
    content = [{"type": "text", "text": "What is it?"}, picture()]
    answer = chat.post(messages=[{"role": "user", "content": content}])
    assert answer.status_code == 200
    block = chat.provider.seen[0][2]["messages"][0]["content"][1]
    source = {"type": "base64", "media_type": "image/png", "data": PNG}
    assert block == {"type": "image", "source": source}
    big = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * (5 * 1024 * 1024)).decode()
    remote = {"type": "image_url", "image_url": {"url": "https://x.test/a.png"}}
    for parts, expected in (
        ([remote], "unsupported_parameter"),
        ([picture(kind="image/gif")], "unsupported_parameter"),
        ([picture(kind="image/jpeg")], "invalid_request"),
        ([picture()] * 5, "invalid_request"),
        ([picture(big)], "invalid_request"),
    ):
        refused = chat.post(messages=[{"role": "user", "content": parts}])
        assert code(refused) == (400, expected)
    assert len(chat.provider.seen) == 1


@pytest.mark.parametrize(
    ("body", "param"),
    [
        ({"top_p": 0.5}, "top_p"),
        ({"n": 1}, "n"),
        ({"user": "x"}, "user"),
        ({"temperature": 0.2}, "temperature"),
        ({"response_format": {"type": "grammar"}}, "response_format.type"),
        ({"messages": [{"role": "developer", "content": "x"}]}, "messages[0].role"),
        (
            {"messages": [{"role": "user", "content": "x", "name": "a"}]},
            "messages[0].name",
        ),
        (
            {"messages": [{"role": "user", "content": [{"type": "input_audio"}]}]},
            "messages[0].content[0].type",
        ),
        ({"tools": [{"type": "web_search"}]}, "tools[0].type"),
        (
            {
                "model": "21id-smart",
                "tools": [TOOL],
                "tool_choice": "required",
            },
            "tool_choice",
        ),
    ],
)
def test_unsupported_parameters_are_named(chat, body, param):
    chat.limits(models=["21id-fast", "21id-smart"])
    refused = chat.post(**body)
    assert code(refused) == (400, "unsupported_parameter")
    assert refused.json()["error"]["param"] == param
    assert f"`{param}`" in refused.json()["message"]
    assert chat.provider.seen == [] and chat.db.ai_usage.count_documents({}) == 0


@pytest.mark.parametrize(
    "body",
    [
        {"max_tokens": 4097},
        {"max_tokens": True},
        {"messages": []},
        {"messages": [{"role": "user", "content": " "}]},
        {"messages": [{"role": "user", "content": "\ud800"}]},
        {"messages": [{"role": "user", "content": "x"}] * 201},
        {"messages": [{"role": "assistant", "content": "x"}]},
        {"stop": []},
        {"tool_choice": "auto"},
        {"tools": [TOOL, TOOL]},
        {"stream": "yes"},
    ],
)
def test_wrong_requests(chat, body):
    assert code(chat.post(**body)) == (400, "invalid_request")
    assert chat.provider.seen == []


def test_a_long_request_never_reaches_the_dearer_price(chat):
    text = "ж" * 50_000
    assert code(chat.post(messages=[{"role": "user", "content": text}])) == (
        413,
        "request_too_large",
    )
    huge = [{"role": "user", "content": "x" * (8 * 1024 * 1024)}]
    assert code(chat.post(messages=huge)) == (413, "request_too_large")


def test_capabilities_follow_the_settings(chat):
    models = {
        "21id-fast": {
            "provider_id": "claude-haiku-4-5",
            "sampling": True,
            "thinking": "default",
        },
        "21id-smart": {"forced_tools": True},
    }
    chat.db.ai_settings.insert_one({"_id": "ai", "models": models})
    chat.limits(models=["21id-fast", "21id-smart"])
    assert chat.post(temperature=0.2).status_code == 200
    _, headers, sent = chat.provider.seen[-1]
    assert headers["anthropic-version"] == "2023-06-01"
    assert (sent["model"], sent["temperature"]) == ("claude-haiku-4-5", 0.2)
    assert "thinking" not in sent
    chosen = {"type": "function", "function": {"name": "weather"}}
    answer = chat.post(model="21id-smart", tools=[TOOL], tool_choice=chosen)
    assert answer.status_code == 200
    sent = chat.provider.seen[-1][2]
    assert sent["tool_choice"] == {"type": "tool", "name": "weather"}
    assert sent["output_config"] == {"effort": "low"}


# Who may ask


def test_who_is_refused(chat):
    url = chat.url + HOSTED + "/chat/completions"
    visitor = httpx.post(url, json={}, headers=RUNTIME)
    assert code(visitor) == (401, "unauthenticated")
    assert code(chat.post(session="21mini_nope")) == (401, "invalid_session")
    assert code(chat.post(session="oauth-token")) == (401, "invalid_session")
    other = chat.world.app("contacts:read")
    chat.world.consent(other, "contacts:read")
    plain = chat.post(session=chat.world.session(other))
    assert code(plain) == (403, "insufficient_scope")
    draft = chat.world.app("ai:use", owner=chat.world.me, mini={"status": "draft"})
    chat.world.consent(draft, "ai:use")
    assert code(chat.post(session=chat.world.session(draft))) == (403, "sandbox")
    assert code(chat.post(model="21id-smart")) == (403, "model_not_allowed")
    assert code(chat.post(model="gpt-4o")) == (403, "model_not_allowed")
    assert chat.provider.seen == [] and chat.db.ai_usage.count_documents({}) == 0


def test_a_declined_permission_is_refused(chat):
    chat.db.web_apps.update_one(
        {"_id": chat.key}, {"$set": {"mini.optional_scopes": ["ai:use"]}}
    )
    url = f"/api/mini-apps/{chat.key}/consent"
    body = {"scopes": ["contacts:read"], "asked": ["ai:use", "contacts:read"]}
    assert chat.world.client.post(url, json=body).status_code == 204
    # Withdrawn from a session opened before, and absent from the next one.
    assert code(chat.post()) == (401, "invalid_session")
    session = chat.world.session(chat.key)
    assert code(chat.post(session=session)) == (403, "insufficient_scope")


def test_turned_off_by_an_administrator(chat):
    chat.limits(enabled=False)
    assert code(chat.post()) == (403, "ai_disabled")
    chat.limits(enabled=True)
    chat.db.ai_settings.insert_one({"_id": "ai", "enabled": False})
    refused = chat.post()
    assert code(refused) == (503, "ai_unavailable")
    assert refused.headers["Retry-After"] == "10"
    chat.db.ai_settings.delete_many({})
    app.state.settings.anthropic_api_key = ""
    assert code(chat.post()) == (503, "ai_unavailable")
    assert chat.provider.seen == []


def test_models(chat):
    url = chat.url + HOSTED + "/models"
    assert httpx.get(url, headers=RUNTIME).status_code == 401
    listed = httpx.get(url, headers=chat.host())
    assert [m["id"] for m in listed.json()["data"]] == ["21id-fast"]


# Limits


def test_the_student_limit_of_a_day(chat):
    chat.limits(student_day=2)
    assert [chat.post().status_code for _ in range(2)] == [200, 200]
    refused = chat.post()
    assert code(refused) == (429, "student_limit")
    assert 0 < int(refused.headers["Retry-After"]) <= 86400
    assert chat.post(session=chat.student()).status_code == 200


@pytest.mark.parametrize("scope", ["app", "all"])
def test_a_budget_holds_the_highest_price(chat, scope):
    body = {"messages": [{"role": "user", "content": "x"}], "max_tokens": 4096}
    # 4,096 tokens of output alone may cost $0.002048.
    if scope == "app":
        chat.limits(budget_usd=0.002)
    else:
        chat.db.ai_settings.insert_one({"_id": "ai", "cap_usd": 0.002})
    refused = chat.post(**body)
    assert code(refused) == (429, scope.replace("all", "ai") + "_budget")
    assert int(refused.headers["Retry-After"]) > 0
    # Nothing stays held, and the day's count is given back.
    assert chat.total().get("held", 0) == chat.total("all").get("held", 0) == 0
    assert chat.db.ai_days.find_one()["count"] == 0
    assert chat.post(**{**body, "max_tokens": 10}).status_code == 200


def reserve(db, app_id="a", user=None, cost=10, budget=0.000095, day=1000, cap=1):
    limits = {"student_day": day, "budget_usd": budget}
    try:
        return ai_meter.Reservation(
            db, app_id, user or ObjectId(), "21id-fast", cost, limits, cap
        )
    except ai_meter.Limit as limit:
        return limit.code


def one_at_a_time(monkeypatch, collection):
    """mongomock copies documents without a lock; a server changes one at a time."""
    lock = threading.RLock()
    for name in ("find", "find_one", "update_one", "update_many", "insert_one"):
        real = getattr(collection, name)

        def locked(self, *args, real=real, **kwargs):
            with lock:
                return real(self, *args, **kwargs)

        monkeypatch.setattr(collection, name, locked)


@pytest.fixture(params=["memory", "mongo"])
def meter_db(request, world, monkeypatch):
    if request.param == "memory":
        one_at_a_time(monkeypatch, type(world.db.ai_totals))
        ai_meter.indexes(world.db)
        yield world.db
        return
    if not os.getenv("TEST_MONGO_URI"):
        pytest.skip("Requires MongoDB")
    with MongoClient(os.environ["TEST_MONGO_URI"], tz_aware=True) as mongo:
        db = mongo["ai_test_" + uuid4().hex]
        try:
            ai_meter.indexes(db)
            yield db
        finally:
            mongo.drop_database(db.name)


@pytest.mark.parametrize("limit", ["app_budget", "ai_budget", "student_limit"])
def test_parallel_requests_never_pass_a_limit(meter_db, limit):
    values = {
        "app_budget": {},
        "ai_budget": {"budget": 1, "cap": 0.000095},
        "student_limit": {"budget": 1, "day": 9, "user": ObjectId()},
    }[limit]
    with ThreadPoolExecutor(16) as pool:
        found = list(pool.map(lambda _: reserve(meter_db, **values), range(40)))
    # Nine holds of 10 fit into 95; a tenth never does.
    counted = Counter(f if isinstance(f, str) else "ok" for f in found)
    assert counted == {"ok": 9, limit: 31}
    held = [row["held"] for row in meter_db.ai_totals.find({"app_id": "a"})]
    assert held == [90]
    passed = [f for f in found if not isinstance(f, str)]
    with ThreadPoolExecutor(8) as pool:
        # Twice each: settling is done once.
        list(pool.map(lambda r: r.close("ok", 4, 1, 1), passed * 2))
    for row in meter_db.ai_totals.find():
        assert (row["held"], row["spent"], row["requests"]) == (36, 36, 9)
        assert row["open"] == {}


def test_what_a_crash_leaves_open_expires_and_counts(meter_db, monkeypatch):
    first = reserve(meter_db, cost=60)
    assert reserve(meter_db, cost=60) == "app_budget"
    later = now() + ai_meter.ABANDONED + timedelta(seconds=5)
    monkeypatch.setattr(ai_meter, "now", lambda: later)
    second = reserve(meter_db, cost=30)
    assert not isinstance(second, str)
    row = meter_db.ai_totals.find_one({"app_id": "a"})
    # The provider may have billed it, so it counts in full, and only once.
    assert (row["spent"], row["held"], list(row["open"])) == (60, 90, [second.rid])
    assert meter_db.ai_usage.find_one({"_id": first.rid})["status"] == "expired"
    first.close("ok", 1)
    assert meter_db.ai_totals.find_one({"app_id": "a"})["held"] == 90


def test_parallel_http_requests_at_the_edge_of_the_budget(chat):
    body = {"messages": [{"role": "user", "content": "x"}], "max_tokens": 1000}
    cost = ai_meter.price(
        ai_meter.DEFAULTS["models"]["21id-fast"],
        ai_format.Request(
            {"model": "21id-fast", **body}, ai_meter.DEFAULTS["models"]
        ).tokens,
        1000,
    )
    chat.limits(budget_usd=(cost * 2 + cost // 2) / 1_000_000)
    sessions = [chat.student() for _ in range(6)]
    chat.provider.gate.clear()
    with ThreadPoolExecutor(6) as pool:
        running = [pool.submit(chat.post, session=s, **body) for s in sessions]
        until(lambda: sum(r.done() for r in running) == 4)
        assert chat.total()["held"] == cost * 2
        chat.provider.gate.set()
        answers = [r.result() for r in running]
    assert Counter(a.status_code for a in answers) == {200: 2, 429: 4}
    assert len(chat.provider.seen) == 2
    assert chat.total()["held"] == chat.total()["spent"] == 40


def test_one_student_runs_two_at_once(chat):
    chat.provider.gate.clear()
    with ThreadPoolExecutor(2) as pool:
        running = [pool.submit(chat.post) for _ in range(2)]
        until(lambda: len(chat.provider.seen) == 2)
        assert code(chat.post()) == (429, "rate_limited")
        chat.provider.gate.set()
        assert [r.result().status_code for r in running] == [200, 200]
    assert chat.post().status_code == 200


# Failures


def test_leaving_in_the_middle_settles_the_real_use(chat):
    chat.provider.delay = 0.05
    with httpx.stream(
        "POST",
        chat.url + HOSTED + "/chat/completions",
        json={
            "model": "21id-fast",
            "stream": True,
            "messages": [{"role": "user", "content": "x"}],
        },
        headers=chat.host(),
    ) as response:
        next(response.iter_text())
    until(lambda: chat.db.ai_usage.find_one()["status"] != "open")
    row = chat.db.ai_usage.find_one()
    assert (row["status"], row["cost_usd_micros"]) == ("ok", 20)
    assert chat.total()["held"] == chat.total()["spent"] == 20
    until(lambda: not ai.slots.used)


def test_a_provider_that_refuses_costs_nothing_and_says_nothing(chat, caplog):
    for status, expected in (
        (500, (503, "ai_unavailable")),
        (429, (503, "ai_unavailable")),
        (401, (503, "ai_unavailable")),
        (400, (400, "invalid_request")),
    ):
        chat.provider.status = status
        for stream in (False, True):
            refused = chat.post(stream=stream)
            assert code(refused) == expected
            assert "quoted" not in refused.text and SECRET not in refused.text
    assert chat.total()["held"] == chat.total()["spent"] == 0
    assert chat.db.ai_days.find_one()["count"] == 0


def test_a_stream_that_breaks_is_an_error_and_counts_in_full(chat):
    broken = says("Hel")[:-2]
    overloaded = {"type": "overloaded_error", "message": "internal words"}
    for script in (broken, [*broken, sse("error", error=overloaded)]):
        chat.provider.script = script
        streamed = chat.post(stream=True, max_tokens=100).text
        assert "[DONE]" not in streamed and "internal words" not in streamed
        last = json.loads(streamed.strip().splitlines()[-1][6:])
        assert last["error"]["code"] == "ai_unavailable"
        row = chat.db.ai_usage.find_one(sort=[("created_at", -1)])
        # Its real input, and all the output it could have had.
        assert (row["status"], row["cost_usd_micros"]) == ("failed", 60)
    assert code(chat.post(max_tokens=100)) == (503, "ai_unavailable")
    assert chat.total()["held"] == chat.total()["spent"] == 180


def test_an_unreachable_provider(chat):
    app.state.ai_http = ai.client("http://127.0.0.1:1")
    assert code(chat.post()) == (503, "ai_unavailable")
    assert chat.total()["spent"] == 0


def test_no_text_is_kept_or_logged(chat, caplog):
    caplog.set_level(logging.DEBUG)
    answer = "the-answer-of-the-model"
    chat.provider.script = says(answer)
    chat.post(stream=True)
    chat.post(messages=[{"role": "user", "content": [picture()]}], top_p=1)
    chat.provider.script = [opening(), "data: {broken " + answer + "\n\n"]
    chat.post()
    chat.provider.status = 400
    chat.post()
    database = repr(
        {name: list(chat.db[name].find()) for name in chat.db.list_collection_names()}
    )
    for text in (SECRET, answer, PNG):
        assert text not in database
        assert text not in caplog.text
    assert "<API_KEY>" not in database + caplog.text


# Administration, developers and the account


def test_settings_of_an_administrator(chat):
    client = chat.world.client
    url, own = "/api/admin/ai", f"/api/admin/apps/{chat.key}/ai"
    assert client.get(url).status_code == client.get(own).status_code == 403
    make_admin(chat.world)
    shown = client.get(url).json()
    assert shown["configured"] is True and "<API_KEY>" not in json.dumps(shown)
    assert shown["models"]["21id-fast"]["provider_id"] == "claude-haiku-5-5"
    fields = {k: shown[k] for k in ai_meter.DEFAULTS}
    change = {**fields, "app_budget_usd": 7, "reason": "New term"}
    devices = chat.db.web_devices
    proof = devices.find_one()["face_reauth"]
    old = {"face_reauth.at": now() - timedelta(hours=1)}
    devices.update_one({}, {"$set": old})
    assert client.put(url, json=change).status_code == 428
    devices.update_one({}, {"$set": {"face_reauth": proof}})
    assert client.put(url, json=change).json()["app_budget_usd"] == 7
    for bad in (
        {"cap_usd": -1},
        {"models": {"21id-fast": fields["models"]["21id-fast"]}},
        {"reason": "x"},
    ):
        assert client.put(url, json={**change, **bad}).status_code == 422
    limits = {"enabled": True, "budget_usd": None, "student_day": 3}
    saved = client.put(
        own, json={**limits, "models": ["21id-smart"], "reason": "A contest"}
    ).json()
    assert (saved["budget_usd"], saved["student_day"]) == (7, 3)
    assert saved["own"] == {"budget_usd": None, "student_day": 3}
    assert code(chat.post()) == (403, "model_not_allowed")
    assert chat.post(model="21id-smart").status_code == 200
    use = client.get(own).json()
    # 100 tokens at $2 and 20 at $10 a million.
    assert use["usage"]["spent_usd"] == 0.0004
    assert [(d["requests"], d["cost_usd"]) for d in use["days"]] == [(1, 0.0004)]
    history = client.get(f"/api/admin/apps/{chat.key}/history").json()["items"]
    entry = next(row for row in history if row["action"] == "app.ai")
    assert entry["after"] == {"student_day": 3, "models": ["21id-smart"]}


def test_a_developer_sees_the_use_of_their_app_only(chat):
    url = f"/api/apps/{chat.key}/ai"
    assert chat.world.client.get(url).status_code == 404
    chat.db.web_apps.update_one({"_id": chat.key}, {"$set": {"owner": chat.world.me}})
    chat.post()
    shown = chat.world.client.get(url).json()
    assert shown["usage"]["requests"] == 1 and shown["budget_usd"] == 5
    assert shown["declared"] is True and shown["available"] is True
    assert str(chat.world.me) not in json.dumps(shown)


def test_the_account_holds_what_was_used(chat):
    chat.post()
    app.state.s3 = None
    user = chat.db.user.find_one({"_id": chat.world.me})
    exported = data_export.apps(app.state, user["_id"])["ai_use"]
    assert [row["model"] for row in exported] == ["21id-fast"]
    assert "user_id" not in exported[0]
    job = {
        "_id": "job",
        "subject": user["_id"],
        "nickname": user["nickname"],
        "tombstone": ObjectId(),
        "alias": "deleted",
    }
    account_deletion.erase_records(app.state, job, account_deletion.Target(job))
    assert chat.db.ai_usage.count_documents({}) == 0
    assert chat.db.ai_days.count_documents({}) == 0
    # The money of the app was still spent.
    assert chat.total()["spent"] == 20


# Only the app's server


def public(chat, path="/chat/completions", **headers):
    """What anyone can send from outside with the session of their browser."""
    body = {"model": "21id-fast", "messages": [{"role": "user", "content": SECRET}]}
    return httpx.post(
        chat.url + "/api/v1/ai" + path,
        json=body,
        headers={"Authorization": "Bearer " + chat.session, **headers},
    )


def test_a_session_from_the_browser_opens_nothing_for_a_hosted_app(chat):
    assert code(public(chat)) == (403, "server_only")
    models = httpx.get(
        chat.url + "/api/v1/ai/models",
        headers={"Authorization": "Bearer " + chat.session},
    )
    assert code(models) == (403, "server_only")
    key = "21key_live_" + uuid4().hex
    chat.db.app_api_keys.insert_one(
        {"_id": "k", "app_id": chat.key, "hash": ai.digest(key), "revoked_at": None}
    )
    assert code(public(chat, **{"X-21ID-App-Key": key})) == (403, "server_only")
    assert chat.provider.seen == []


def test_a_forged_host_header_is_refused(chat):
    forged = {"X-21ID-App": chat.key, "X-21ID-Session": chat.session}
    assert code(public(chat, **forged)) == (403, "server_only")
    for token in ({}, {"Authorization": "Bearer guess"}):
        answer = httpx.post(
            chat.url + HOSTED + "/chat/completions",
            json={},
            headers={**forged, **token},
        )
        assert answer.status_code == 401
    # The host cannot spend a session of one app in the name of another.
    other = chat.world.app("ai:use")
    refused = httpx.post(
        chat.url + HOSTED + "/chat/completions",
        json={},
        headers=chat.host(key=other),
    )
    assert code(refused) == (403, "server_only")
    assert chat.provider.seen == []


def test_an_app_hosted_elsewhere_sends_its_server_key(chat):
    chat.db.web_apps.update_one(
        {"_id": chat.key}, {"$set": {"mini.source": "external"}}
    )
    keys = {name: "21key_live_" + uuid4().hex for name in ("own", "other", "old")}
    for name, key in keys.items():
        chat.db.app_api_keys.insert_one(
            {
                "_id": name,
                "app_id": chat.world.app() if name == "other" else chat.key,
                "mode": "live",
                "hash": ai.digest(key),
                "revoked_at": now() if name == "old" else None,
            }
        )
    for sent in ({}, *({"X-21ID-App-Key": keys[name]} for name in ("other", "old"))):
        assert code(public(chat, **sent)) == (403, "server_only")
    assert public(chat, **{"X-21ID-App-Key": keys["own"]}).status_code == 200


def test_staff_are_not_students(chat):
    chat.db.user.update_one({"_id": chat.world.me}, {"$set": {"account_type": "sup"}})
    session = chat.world.session(chat.key)
    assert code(chat.post(session=session)) == (403, "not_a_student")
    assert chat.provider.seen == []


def test_one_student_cannot_use_up_the_minute_of_an_app(chat, monkeypatch):
    monkeypatch.setattr(ai, "PER_MINUTE", 11)
    other = chat.student()
    assert [chat.post().status_code for _ in range(10)] == [200] * 10
    assert [code(chat.post()) for _ in range(3)] == [(429, "rate_limited")] * 3
    assert chat.post(session=other).status_code == 200


@pytest.mark.parametrize("full", ["ai_totals", "ai_days"])
def test_a_lost_race_for_the_first_row_is_not_a_used_up_limit(chat, monkeypatch, full):
    from pymongo.errors import DuplicateKeyError

    kind = type(chat.db.ai_totals)
    real, lost = kind.update_one, []

    def racing(self, query, change, *args, **kwargs):
        if self.name == full and kwargs.get("upsert") and query["_id"] not in lost:
            # The other request makes the row between our look and our insert.
            lost.append(query["_id"])
            start = {"held": 0} if full == "ai_totals" else {"count": 0}
            self.insert_one({"_id": query["_id"], **start})
            raise DuplicateKeyError("raced")
        return real(self, query, change, *args, **kwargs)

    monkeypatch.setattr(kind, "update_one", racing)
    answer = chat.post()
    assert answer.status_code == 200, answer.text
    assert lost
