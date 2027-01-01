"""OpenAI chat requests as Anthropic Messages requests, and the answer back.

No network and no storage. Everything that is not supported is refused by name, never
dropped. Checked against the Anthropic documentation of API version 2026-10-21:
https://platform.claude.com/docs/en/build-with-claude/streaming (events),
https://platform.claude.com/docs/en/agents-and-tools/tool-use/define-tools (tools),
https://platform.claude.com/docs/en/build-with-claude/vision (images),
https://platform.claude.com/docs/en/build-with-claude/structured-outputs (JSON schema),
https://platform.claude.com/docs/en/api/migration-2026-10-21 (no temperature).
"""

import base64
import binascii
import json
import re

MAX_TOKENS, DEFAULT_TOKENS = 4096, 1024
MAX_MESSAGES, MAX_TOOLS, MAX_STOPS = 200, 64, 4
MAX_IMAGES, IMAGE_BYTES = 4, 5 * 1024 * 1024
# A token is at least one byte of text, so bytes bound tokens from above. The dearer price
# of claude-haiku-5-5 starts over 100,000 input tokens; no request may reach it.
MAX_INPUT = 100_000
# An image costs at most 4,784 tokens; tools and schemas bring a system prompt of their own.
IMAGE_TOKENS, OVERHEAD = 4_784, 2_000

PARAMETERS = frozenset(
    "model messages stream max_tokens temperature stop tools tool_choice "
    "response_format".split()
)
IMAGE = re.compile(r"data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/]+={0,2})")
NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
CALL_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
ONLY_JSON = (
    "Answer with one JSON object and nothing else: no explanation and no Markdown."
)
FINISH = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "model_context_window_exceeded": "length",
    "tool_use": "tool_calls",
    "refusal": "content_filter",
}


class Refused(Exception):
    def __init__(self, code, message, param):
        super().__init__(message)
        self.code, self.message, self.param = code, message, param


def unsupported(param, hint=""):
    message = f"`{param}` is not supported. {hint or 'Leave it out.'}"
    return Refused("unsupported_parameter", message, param)


def invalid(param, message):
    return Refused("invalid_request", f"`{param}`: {message}", param)


def only(value, allowed, where):
    """`value` as an object holding nothing but `allowed`; null means absent."""
    if not isinstance(value, dict):
        raise invalid(where or "body", "an object is expected")
    present = {k: v for k, v in value.items() if v is not None}
    for key in present:
        if key not in allowed:
            # Named by the caller, so shortened before it is repeated.
            raise unsupported(f"{where}.{key[:60]}" if where else key[:60])
    return present


def text_of(value, where):
    if not isinstance(value, str) or not value.strip():
        raise invalid(where, "text is expected")
    return value


def sniff(data):
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


class Request:
    """One checked request. `tokens` is the most the input can cost."""

    def __init__(self, body, models):
        """`models`: the settings of each model this app may use, by our name."""
        body = only(body, PARAMETERS, "")
        self.images = 0
        self.image_bytes = 0
        self.model = body.get("model")
        if not isinstance(self.model, str) or self.model not in models:
            raise Refused(
                "model_not_allowed", "This app may not use this model", "model"
            )
        settings = models[self.model]
        self.stream = body.get("stream", False)
        if not isinstance(self.stream, bool):
            raise invalid("stream", "true or false is expected")
        self.max_tokens = body.get("max_tokens", DEFAULT_TOKENS)
        if type(self.max_tokens) is not int or not 1 <= self.max_tokens <= MAX_TOKENS:
            raise invalid("max_tokens", f"a number from 1 to {MAX_TOKENS} is expected")
        self.json_object = False
        self.version = "2026-10-21"
        self.provider = {
            "model": settings["provider_id"],
            "max_tokens": self.max_tokens,
            "stream": True,
        }
        self._temperature(body.get("temperature"), settings)
        if "stop" in body:
            self._stop(body["stop"])
        self._tools(body, settings)
        system, messages = self._messages(body.get("messages"))
        config = self._output(body.get("response_format"))
        if self.json_object:
            system.append(ONLY_JSON)
        if system:
            self.provider["system"] = "\n\n".join(system)
        # Hidden reasoning is billed as output, so it is off, or low where it cannot be off.
        if settings["thinking"] == "off":
            self.provider["thinking"] = {"type": "disabled"}
        elif settings["thinking"] == "low":
            config["effort"] = "low"
        if config:
            self.provider["output_config"] = config
        # Measured without the pictures, which cost by size and not by bytes.
        text = json.dumps({**self.provider, "messages": messages}, ensure_ascii=False)
        self.provider["messages"] = messages
        try:
            size = len(text.encode()) - self.encoded
        except UnicodeEncodeError:
            raise invalid("messages", "half of a character is missing") from None
        self.tokens = size + self.images * IMAGE_TOKENS + OVERHEAD
        if self.tokens > MAX_INPUT:
            raise Refused(
                "request_too_large",
                "The messages are too long: send less text or fewer images",
                "messages",
            )

    def _temperature(self, value, settings):
        if value is None:
            return
        if type(value) not in (int, float):
            raise invalid("temperature", "a number is expected")
        if settings["sampling"]:
            if not 0 <= value <= 1:
                raise unsupported("temperature", "This model takes 0 to 1.")
            # Removed from newer versions of the provider's API.
            self.version = "2023-06-01"
            self.provider["temperature"] = value
        elif value != 1:
            raise unsupported("temperature", "Leave it out: this model always uses 1.")

    def _stop(self, value):
        stops = [value] if isinstance(value, str) else value
        if (
            not isinstance(stops, list)
            or not 1 <= len(stops) <= MAX_STOPS
            or not all(
                isinstance(s, str) and s.strip() and len(s) <= 200 for s in stops
            )
        ):
            raise invalid("stop", f"1 to {MAX_STOPS} texts are expected")
        self.provider["stop_sequences"] = stops

    def _tools(self, body, settings):
        tools = body.get("tools")
        choice = body.get("tool_choice")
        self.tool_names = set()
        if tools is None:
            if choice not in (None, "none"):
                raise invalid("tool_choice", "it needs `tools`")
            return
        if not isinstance(tools, list) or not 1 <= len(tools) <= MAX_TOOLS:
            raise invalid("tools", f"a list of 1 to {MAX_TOOLS} tools is expected")
        self.provider["tools"] = [
            self._tool(tool, f"tools[{i}]") for i, tool in enumerate(tools)
        ]
        if choice is None:
            return
        if choice in ("auto", "none"):
            self.provider["tool_choice"] = {"type": choice}
            return
        if choice == "required":
            forced = {"type": "any"}
        else:
            chosen = only(choice, {"type", "function"}, "tool_choice")
            function = only(chosen.get("function"), {"name"}, "tool_choice.function")
            name = function.get("name")
            if chosen.get("type") != "function" or name not in self.tool_names:
                raise invalid("tool_choice", "name one of `tools`")
            forced = {"type": "tool", "name": name}
        if not settings["forced_tools"]:
            raise unsupported(
                "tool_choice",
                'This model cannot be made to call a tool: use "auto", or 21id-fast.',
            )
        self.provider["tool_choice"] = forced

    def _tool(self, tool, where):
        tool = only(tool, {"type", "function"}, where)
        if tool.get("type") != "function":
            raise unsupported(where + ".type", 'Only "function" tools work.')
        where += ".function"
        function = only(
            tool.get("function"), {"name", "description", "parameters", "strict"}, where
        )
        name = function.get("name")
        if (
            not isinstance(name, str)
            or not NAME.fullmatch(name)
            or name in self.tool_names
        ):
            raise invalid(where + ".name", "a new name of letters, digits, _ and -")
        self.tool_names.add(name)
        schema = function.get("parameters", {"type": "object", "properties": {}})
        if not isinstance(schema, dict) or schema.get("type") != "object":
            raise invalid(where + ".parameters", 'a schema of type "object"')
        result = {"name": name, "input_schema": schema}
        if "description" in function:
            result["description"] = text_of(
                function["description"], where + ".description"
            )
        if "strict" in function:
            if not isinstance(function["strict"], bool):
                raise invalid(where + ".strict", "true or false is expected")
            if function["strict"]:
                result["strict"] = True
        return result

    def _output(self, value):
        if value is None:
            return {}
        where = "response_format"
        value = only(value, {"type", "json_schema"}, where)
        kind = value.get("type")
        if kind != "json_schema" and "json_schema" in value:
            raise invalid(where, 'set type to "json_schema"')
        if kind == "text":
            return {}
        if kind == "json_object":
            self.json_object = True
            return {}
        if kind != "json_schema":
            raise unsupported(where + ".type")
        where += ".json_schema"
        given = only(
            value.get("json_schema"), {"name", "description", "schema", "strict"}, where
        )
        if not isinstance(given.get("schema"), dict):
            raise invalid(where + ".schema", "a JSON schema is expected")
        if given.get("strict") is False:
            raise unsupported(where + ".strict", "The schema is always followed.")
        return {"format": {"type": "json_schema", "schema": given["schema"]}}

    def _messages(self, value):
        if not isinstance(value, list) or not 1 <= len(value) <= MAX_MESSAGES:
            raise invalid("messages", f"1 to {MAX_MESSAGES} messages are expected")
        self.encoded = 0
        system: list[str] = []
        messages: list[dict] = []

        def add(role, blocks):
            # The provider wants the results of one round of tools in one message.
            if messages and messages[-1]["role"] == role:
                messages[-1]["content"] += blocks
            else:
                messages.append({"role": role, "content": blocks})

        for index, message in enumerate(value):
            where = f"messages[{index}]"
            if not isinstance(message, dict):
                raise invalid(where, "an object is expected")
            role = message.get("role")
            if role == "system":
                message = only(message, {"role", "content"}, where)
                system += [
                    block["text"]
                    for block in self._content(message.get("content"), where)
                ]
            elif role == "user":
                message = only(message, {"role", "content"}, where)
                add("user", self._content(message.get("content"), where, pictures=True))
            elif role == "assistant":
                add("assistant", self._assistant(message, where))
            elif role == "tool":
                message = only(message, {"role", "content", "tool_call_id"}, where)
                key = message.get("tool_call_id")
                if not isinstance(key, str) or not CALL_ID.fullmatch(key):
                    raise invalid(where + ".tool_call_id", "the id of a tool call")
                content = message.get("content")
                blocks = [] if content == "" else self._content(content, where)
                add(
                    "user",
                    [{"type": "tool_result", "tool_use_id": key, "content": blocks}],
                )
            else:
                raise unsupported(where + ".role", "Use system, user, assistant, tool.")
        if not messages or messages[-1]["role"] != "user":
            raise invalid("messages", "the last message must be from user or tool")
        return system, messages

    def _assistant(self, message, where):
        message = only(message, {"role", "content", "tool_calls"}, where)
        blocks = []
        # An answer that only calls tools comes back with empty content.
        if message.get("content") not in (None, ""):
            blocks = self._content(message["content"], where)
        calls = message.get("tool_calls", [])
        if not isinstance(calls, list):
            raise invalid(where + ".tool_calls", "a list is expected")
        for number, call in enumerate(calls):
            at = f"{where}.tool_calls[{number}]"
            call = only(call, {"id", "type", "function"}, at)
            function = only(call.get("function"), {"name", "arguments"}, at)
            key, name = call.get("id"), function.get("name")
            try:
                arguments = json.loads(function.get("arguments") or "{}")
            except TypeError, ValueError:
                arguments = None
            if (
                call.get("type", "function") != "function"
                or not isinstance(key, str)
                or not CALL_ID.fullmatch(key)
                or not isinstance(name, str)
                or not NAME.fullmatch(name)
                or not isinstance(arguments, dict)
            ):
                raise invalid(at, "send the call back as it came")
            blocks.append(
                {"type": "tool_use", "id": key, "name": name, "input": arguments}
            )
        if not blocks:
            raise invalid(where + ".content", "text is expected")
        return blocks

    def _content(self, value, where, *, pictures=False):
        where += ".content"
        if isinstance(value, str):
            return [{"type": "text", "text": text_of(value, where)}]
        if not isinstance(value, list) or not value:
            raise invalid(where, "text is expected")
        blocks = []
        for index, part in enumerate(value):
            at = f"{where}[{index}]"
            kind = part.get("type") if isinstance(part, dict) else None
            if kind == "text":
                part = only(part, {"type", "text"}, at)
                blocks.append(
                    {"type": "text", "text": text_of(part.get("text"), at + ".text")}
                )
            elif kind == "image_url" and pictures:
                part = only(part, {"type", "image_url"}, at)
                image = only(part.get("image_url"), {"url"}, at + ".image_url")
                blocks.append(self._image(image.get("url"), at + ".image_url.url"))
            else:
                raise unsupported(at + ".type")
        return blocks

    def _image(self, url, where):
        match = IMAGE.fullmatch(url) if isinstance(url, str) else None
        if not match:
            raise unsupported(
                where, "Send a data: URL of a JPEG, PNG or WebP image in base64."
            )
        self.images += 1
        if self.images > MAX_IMAGES:
            raise invalid("messages", f"at most {MAX_IMAGES} images")
        kind, encoded = match.groups()
        try:
            data = base64.b64decode(encoded, validate=True)
        except binascii.Error:
            raise invalid(where, "the image is not base64") from None
        self.image_bytes += len(data)
        if self.image_bytes > IMAGE_BYTES:
            raise invalid("messages", "the images are over 5 MB together")
        if sniff(data) != kind:
            raise invalid(where, "the image is not of the type it says")
        self.encoded += len(encoded)
        source = {"type": "base64", "media_type": kind, "data": encoded}
        return {"type": "image", "source": source}


class Answer:
    """Collects the provider's events; `feed` returns the OpenAI deltas of each."""

    def __init__(self):
        self.started = False
        self.finish: str | None = None
        self.complete = False
        self.input_tokens = 0
        self.output_tokens = 0
        self.text: list[str] = []
        self.calls: list[dict] = []
        self._open: dict[int, dict] = {}

    def feed(self, event):
        kind = event.get("type")
        if kind == "message_start":
            self.started = True
            self._count(event["message"].get("usage") or {})
            return [{"role": "assistant", "content": ""}]
        if kind == "content_block_start":
            return self._start(event["index"], event["content_block"])
        if kind == "content_block_delta":
            return self._delta(event["index"], event["delta"])
        if kind == "content_block_stop":
            call = self._open.pop(event["index"], None)
            if call and not call["function"]["arguments"]:
                return self._arguments(call, "{}")
        elif kind == "message_delta":
            self._count(event.get("usage") or {})
            reason = event["delta"].get("stop_reason")
            self.finish = FINISH.get(reason)
        elif kind == "message_stop":
            self.complete = True
        # Pings, hidden reasoning and events added later say nothing to the app.
        return []

    def _count(self, usage):
        # Cumulative, and the last ones count.
        given = [
            usage.get(name) or 0
            for name in (
                "input_tokens",
                "cache_creation_input_tokens",
                "cache_read_input_tokens",
            )
        ]
        self.input_tokens = max(self.input_tokens, sum(given))
        self.output_tokens = max(self.output_tokens, usage.get("output_tokens") or 0)

    def _start(self, index, block):
        if block["type"] == "text" and block.get("text"):
            self.text.append(block["text"])
            return [{"content": block["text"]}]
        if block["type"] != "tool_use":
            return []
        call = {
            "index": len(self.calls),
            "id": block["id"],
            "type": "function",
            "function": {"name": block["name"], "arguments": ""},
        }
        self.calls.append(call)
        self._open[index] = call
        return [{"tool_calls": [{**call, "function": {**call["function"]}}]}]

    def _delta(self, index, delta):
        if delta["type"] == "text_delta":
            self.text.append(delta["text"])
            return [{"content": delta["text"]}]
        if delta["type"] == "input_json_delta" and delta["partial_json"]:
            return self._arguments(self._open[index], delta["partial_json"])
        return []

    def _arguments(self, call, text):
        call["function"]["arguments"] += text
        part = {"index": call["index"], "function": {"arguments": text}}
        return [{"tool_calls": [part]}]

    def usage(self):
        return {
            "prompt_tokens": self.input_tokens,
            "completion_tokens": self.output_tokens,
            "total_tokens": self.input_tokens + self.output_tokens,
        }

    def message(self, *, json_object=False):
        content = "".join(self.text)
        if json_object:
            fenced = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", content, re.S)
            content = fenced[1] if fenced else content
        message: dict = {"role": "assistant", "content": content or None}
        if self.calls:
            message["tool_calls"] = [
                {k: v for k, v in call.items() if k != "index"} for call in self.calls
            ]
        return message
