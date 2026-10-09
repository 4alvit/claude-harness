"""Bounded, transport-neutral operation contracts and strict JSON validation."""
from __future__ import annotations

from dataclasses import dataclass
import copy
import json
import math
import re
from typing import Callable

MAX_INPUT_BYTES = 128 * 1024
MAX_RESPONSE_BYTES = 64 * 1024
MAX_EXPLICIT_RESPONSE_BYTES = 4 * 1024 * 1024
_TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}
_KEYWORDS = {"$schema", "title", "description", "type", "properties", "required", "additionalProperties",
             "minProperties", "maxProperties", "items", "minItems", "maxItems", "uniqueItems", "minLength",
             "maxLength", "pattern", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
             "enum", "const", "anyOf", "oneOf"}


def dumps(value):
    """Deterministic JSON; non-JSON objects and nonfinite numbers never pass."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def parse_json(raw):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("Duplicate JSON field")
            value[key] = item
        return value
    return json.loads(raw, object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Nonfinite JSON number")))


def _check_schema(definition, depth=0):
    if not isinstance(definition, dict) or depth > 32 or set(definition) - _KEYWORDS:
        raise ValueError("Unsupported operation schema")
    kinds = definition.get("type", [])
    kinds = [kinds] if isinstance(kinds, str) else kinds
    if not isinstance(kinds, (list, tuple)) or any(not isinstance(kind, str) or kind not in _TYPES for kind in kinds):
        raise ValueError("Unsupported schema type")
    for key in ("anyOf", "oneOf"):
        if key in definition:
            if not isinstance(definition[key], (list, tuple)) or not definition[key]:
                raise ValueError("Schema alternatives must be nonempty")
            for child in definition[key]:
                _check_schema(child, depth + 1)
    properties = definition.get("properties", {})
    if not isinstance(properties, dict) or any(not isinstance(key, str) for key in properties):
        raise ValueError("Invalid schema properties")
    for child in properties.values():
        _check_schema(child, depth + 1)
    required = definition.get("required", [])
    if not isinstance(required, (list, tuple)) or any(key not in properties for key in required):
        raise ValueError("Required schema fields must be declared")
    if "items" in definition:
        _check_schema(definition["items"], depth + 1)
    extra = definition.get("additionalProperties", True)
    if isinstance(extra, dict):
        _check_schema(extra, depth + 1)
    elif type(extra) is not bool:
        raise ValueError("Invalid additionalProperties schema")
    if "pattern" in definition:
        re.compile(definition["pattern"])
    # These declarations must themselves be JSON, including tuple-backed enums.
    dumps(definition)


def validate(value, definition, *, path="$", allow_nul=False, _depth=0):
    """Validate the supported JSON Schema subset without weakening unknown fields."""
    if _depth > 64:
        raise ValueError("Operation JSON nesting exceeds its bound")
    for keyword in ("anyOf", "oneOf"):
        if keyword in definition:
            matches = 0
            for child in definition[keyword]:
                try:
                    validate(value, child, path=path, allow_nul=allow_nul, _depth=_depth + 1)
                    matches += 1
                except ValueError:
                    pass
            if not matches or keyword == "oneOf" and matches != 1:
                raise ValueError(f"{path}: does not match the documented schema alternatives")
    if "const" in definition and dumps(value) != dumps(definition["const"]):
        raise ValueError(f"{path}: unsupported constant")
    if "enum" in definition and not any(dumps(value) == dumps(item) for item in definition["enum"]):
        raise ValueError(f"{path}: unsupported selection")
    actual = ("null" if value is None else "boolean" if type(value) is bool else "integer" if type(value) is int
              else "number" if type(value) is float else "string" if isinstance(value, str)
              else "array" if isinstance(value, list) else "object" if isinstance(value, dict) else None)
    kinds = definition.get("type")
    kinds = [kinds] if isinstance(kinds, str) else kinds
    if actual is None or kinds is not None and actual not in kinds and not (actual == "integer" and "number" in kinds):
        raise ValueError(f"{path}: unexpected JSON type")
    if actual == "object":
        if any(not isinstance(key, str) for key in value):
            raise ValueError(f"{path}: object keys must be strings")
        properties = definition.get("properties", {})
        if not set(definition.get("required", ())).issubset(value):
            raise ValueError(f"{path}: missing required fields")
        if not definition.get("minProperties", 0) <= len(value) <= definition.get("maxProperties", MAX_INPUT_BYTES):
            raise ValueError(f"{path}: object exceeds its documented bound")
        for key, item in value.items():
            child = properties.get(key, definition.get("additionalProperties", True))
            if child is False:
                raise ValueError(f"{path}: undocumented object field")
            validate(item, child if isinstance(child, dict) else {}, path=f"{path}.{key}", allow_nul=allow_nul, _depth=_depth + 1)
    elif actual == "array":
        if not definition.get("minItems", 0) <= len(value) <= definition.get("maxItems", MAX_INPUT_BYTES):
            raise ValueError(f"{path}: array exceeds its documented bound")
        for item in value:
            validate(item, definition.get("items", {}), path=f"{path}[]", allow_nul=allow_nul, _depth=_depth + 1)
        if definition.get("uniqueItems") and len({dumps(item) for item in value}) != len(value):
            raise ValueError(f"{path}: array items must be unique")
    elif actual == "string":
        if (not allow_nul and "\x00" in value or not definition.get("minLength", 0) <= len(value) <= definition.get("maxLength", MAX_INPUT_BYTES)
                or "pattern" in definition and re.search(definition["pattern"], value) is None):
            raise ValueError(f"{path}: string is invalid or outside its documented bound")
    elif actual in {"number", "integer"}:
        if (actual == "number" and not math.isfinite(value)
                or value < definition.get("minimum", -math.inf) or value > definition.get("maximum", math.inf)
                or "exclusiveMinimum" in definition and value <= definition["exclusiveMinimum"]
                or "exclusiveMaximum" in definition and value >= definition["exclusiveMaximum"]):
            raise ValueError(f"{path}: number is outside its documented bound")


@dataclass(frozen=True)
class Operation:
    name: str
    description: str
    input_schema: dict
    output_schema: dict
    handler: Callable | None
    read_only: bool = False
    idempotent: bool = False


class Registry:
    def __init__(self, operations, *, max_response_bytes=MAX_RESPONSE_BYTES):
        self._operations = {}
        self.max_response_bytes = max_response_bytes
        if type(max_response_bytes) is not int or not 1 <= max_response_bytes <= MAX_EXPLICIT_RESPONSE_BYTES:
            raise ValueError("Invalid operation response bound")
        for operation in operations:
            if (not isinstance(operation, Operation) or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,119}", operation.name)
                    or operation.name in self._operations or len(self._operations) >= 128
                    or not isinstance(operation.description, str) or not 1 <= len(operation.description) <= 1000
                    or type(operation.read_only) is not bool or type(operation.idempotent) is not bool
                    or operation.handler is not None and not callable(operation.handler)):
                raise ValueError("Invalid or duplicate operation definition")
            for definition in (operation.input_schema, operation.output_schema):
                _check_schema(definition)
            self._operations[operation.name] = Operation(operation.name, operation.description,
                copy.deepcopy(operation.input_schema), copy.deepcopy(operation.output_schema), operation.handler,
                operation.read_only, operation.idempotent)
            self.describe(operation.name)

    def _bounded(self, value):
        try:
            raw = dumps(value)
            size = len(raw.encode("utf-8"))
        except (TypeError, ValueError, UnicodeError, RecursionError) as error:
            raise ValueError("Operation result is not valid bounded JSON") from error
        if size > self.max_response_bytes:
            raise ValueError("Operation result exceeds its byte bound; narrow the request")
        # Python backends may return tuples; their JSON representation is an
        # array. Validate and return the actual wire value on every transport.
        return parse_json(raw)

    def _lookup(self, name):
        if not isinstance(name, str) or name not in self._operations:
            raise ValueError("Operation is absent from this registry")
        return self._operations[name]

    @staticmethod
    def _metadata(operation):
        return {"name": operation.name, "description": operation.description,
                "read_only": operation.read_only, "idempotent": operation.idempotent}

    def list(self, *, query="", limit=10, offset=0):
        validate({"query": query, "limit": limit, "offset": offset}, {
            "type": "object", "additionalProperties": False,
            "properties": {"query": {"type": "string", "maxLength": 256},
                           "limit": {"type": "integer", "minimum": 1, "maximum": 10},
                           "offset": {"type": "integer", "minimum": 0, "maximum": 10000}}})
        matches = [operation for name, operation in sorted(self._operations.items())
                   if query.casefold() in (name + " " + operation.description).casefold()]
        page = matches[offset:offset + limit]
        return self._bounded({"operations": [self._metadata(operation) for operation in page],
                              "next_offset": offset + len(page) if offset + len(page) < len(matches) else None,
                              "total": len(matches)})

    def describe(self, name):
        operation = self._lookup(name)
        return self._bounded({**self._metadata(operation), "input_schema": copy.deepcopy(operation.input_schema),
                              "output_schema": copy.deepcopy(operation.output_schema)})

    def execute(self, name, arguments):
        operation = self._lookup(name)
        if not isinstance(arguments, dict):
            raise ValueError("Operation arguments must be a JSON object")
        try:
            if len(dumps(arguments).encode("utf-8")) > MAX_INPUT_BYTES:
                raise ValueError("Operation input exceeds 128 KiB")
        except (TypeError, UnicodeError, RecursionError) as error:
            raise ValueError("Operation input is not valid bounded JSON") from error
        validate(arguments, operation.input_schema)
        if operation.handler is None:
            raise ValueError("Operation execution requires its configured host backend")
        value = self._bounded(operation.handler(**arguments))
        try:
            validate(value, operation.output_schema, allow_nul=True)
        except (TypeError, ValueError, RecursionError) as error:
            raise ValueError("Operation result does not match its documented output schema; inspect existing evidence before retrying") from error
        return value
