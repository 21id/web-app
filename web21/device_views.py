"""The views of 21ID Screen: validation of what an app sends, and of its configuration.

`device_views.schema.json` is the format (a subset of Adaptive Cards 1.5). Only the JSON
Schema keywords read here exist for us, so an app's own schema may use no others.
"""

import json
import re
from pathlib import Path

MAX_VIEW_BYTES = 32 * 1024
MAX_ELEMENTS = 80
MAX_DEPTH = 5
SYSTEM_PREFIX = "21id."
SCHEMA = json.loads(Path(__file__).with_name("device_views.schema.json").read_text())

TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "integer": int,
    "number": (int, float),
    "null": type(None),
}
# What an app may write in the schema of its configuration. No `pattern`: a regular
# expression of a stranger can take the server's time.
CONFIG_KEYWORDS = frozenset(
    "type title description properties required additionalProperties items enum const "
    "default minLength maxLength minimum maximum minItems maxItems".split()
)


class Invalid(ValueError):
    pass


def is_type(value, name):
    if isinstance(value, bool) and name in ("integer", "number"):
        return False
    return isinstance(value, TYPES[name])


def check(value, schema, root, path="$"):
    """Raise `Invalid` with the first place where `value` does not match `schema`."""
    if "$ref" in schema:
        return check(value, root["$defs"][schema["$ref"].rsplit("/", 1)[1]], root, path)
    if "anyOf" in schema:
        return check_any(value, schema["anyOf"], root, path)
    if "type" in schema:
        names = schema["type"]
        names = [names] if isinstance(names, str) else names
        if not any(is_type(value, name) for name in names):
            raise Invalid(f"{path}: expected {' or '.join(names)}")
    if "const" in schema and value != schema["const"]:
        raise Invalid(f"{path}: must be {json.dumps(schema['const'])}")
    if "enum" in schema and value not in schema["enum"]:
        raise Invalid(f"{path}: not one of the allowed values")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            raise Invalid(f"{path}: too short")
        if len(value) > schema.get("maxLength", len(value)):
            raise Invalid(f"{path}: too long")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            raise Invalid(f"{path}: has a form that is not allowed")
    elif isinstance(value, int | float) and not isinstance(value, bool):
        if value < schema.get("minimum", value) or value > schema.get("maximum", value):
            raise Invalid(f"{path}: out of range")
    elif isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", 10**6):
            raise Invalid(f"{path}: wrong number of items")
        if "items" in schema:
            for index, item in enumerate(value):
                check(item, schema["items"], root, f"{path}[{index}]")
    elif isinstance(value, dict):
        check_object(value, schema, root, path)


def check_object(value, schema, root, path):
    if len(value) > schema.get("maxProperties", len(value)):
        raise Invalid(f"{path}: too many properties")
    for name in schema.get("required", ()):
        if name not in value:
            raise Invalid(f"{path}: {name} is required")
    properties = schema.get("properties", {})
    extra = schema.get("additionalProperties", True)
    for name, item in value.items():
        if name in properties:
            check(item, properties[name], root, f"{path}.{name}")
        elif extra is False:
            raise Invalid(f"{path}: unknown property {name[:40]}")
        elif isinstance(extra, dict):
            check(item, extra, root, f"{path}.{name[:40]}")


def check_any(value, branches, root, path):
    """Pick by the `type` constant where there is one, so that the error is useful."""
    if isinstance(value, dict) and "type" in value:
        for branch in branches:
            resolved = branch
            while "$ref" in resolved:
                resolved = root["$defs"][resolved["$ref"].rsplit("/", 1)[1]]
            if "anyOf" in resolved:
                continue
            kind = resolved.get("properties", {}).get("type", {}).get("const")
            if kind == value["type"]:
                return check(value, resolved, root, path)
    for branch in branches:
        try:
            return check(value, branch, root, path)
        except Invalid:
            pass
    raise Invalid(f"{path}: not a supported element or value")


def walk(node, depth=1):
    """Every element and action of a view with its depth."""
    if isinstance(node, list):
        for item in node:
            yield from walk(item, depth)
    elif isinstance(node, dict) and "type" in node:
        yield node, depth
        for key in ("body", "items", "columns", "actions", "selectAction"):
            if key in node:
                yield from walk(node[key], depth + (node["type"] != "AdaptiveCard"))


def validate(view, *, system=False):
    """The view as it may reach a terminal. `system`: written by 21ID itself."""
    try:
        size = len(json.dumps(view, ensure_ascii=False, allow_nan=False).encode())
    except TypeError, ValueError, RecursionError:
        raise Invalid("$: not JSON") from None
    if size > MAX_VIEW_BYTES and not system:
        raise Invalid("$: larger than 32 KB")
    try:
        check(view, SCHEMA, SCHEMA)
    except RecursionError:
        raise Invalid("$: nested too deeply") from None
    count, inputs = 0, set()
    for node, depth in walk(view):
        count += 1
        if depth > MAX_DEPTH:
            raise Invalid("$: nested too deeply")
        if node["type"].startswith("Input."):
            if node["id"] in inputs:
                raise Invalid(f"$: input id {node['id']} is used twice")
            inputs.add(node["id"])
        # Only 21ID's own buttons, such as the consent, carry the reserved prefix.
        if not system and str(node.get("verb", "")).startswith(SYSTEM_PREFIX):
            raise Invalid("$: verbs starting with 21id. belong to 21ID")
    if count > MAX_ELEMENTS:
        raise Invalid("$: too many elements")
    return view


def check_config_schema(schema, depth=0):
    """An app's schema for its configuration uses only what `check` enforces."""
    if not isinstance(schema, dict) or depth > 4:
        raise Invalid("config: not a supported schema")
    unknown = set(schema) - CONFIG_KEYWORDS
    if unknown:
        raise Invalid(f"config: keyword {sorted(unknown)[0][:30]} is not supported")
    names = schema.get("type", [])
    names = [names] if isinstance(names, str) else names
    if not isinstance(names, list) or any(name not in TYPES for name in names):
        raise Invalid("config: unknown type")
    properties = schema.get("properties", {})
    required = schema.get("required", [])
    if not isinstance(properties, dict) or not isinstance(required, list):
        raise Invalid("config: properties or required has a wrong form")
    if not isinstance(schema.get("enum", []), list):
        raise Invalid("config: enum must be a list")
    for key in ("minLength", "maxLength", "minimum", "maximum", "minItems", "maxItems"):
        if key in schema and not is_type(schema[key], "number"):
            raise Invalid(f"config: {key} must be a number")
    for child in properties.values():
        check_config_schema(child, depth + 1)
    for key in ("items", "additionalProperties"):
        if key in schema and not isinstance(schema[key], bool):
            check_config_schema(schema[key], depth + 1)


def check_config(config, schema):
    if len(json.dumps(config).encode()) > 8192:
        raise Invalid("config: larger than 8 KB")
    check(config, schema, schema, "config")
