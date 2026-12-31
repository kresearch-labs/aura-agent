"""Small JSON-Schema subset checker producing plain-sentence errors.

The allowed keyword set (plan E.7): type, properties, required,
additionalProperties:false, enum, minimum/maximum, minLength/maxLength,
pattern, items, maxItems — nothing else. No $ref, no oneOf/anyOf/allOf.
A test asserts every schema file uses only these.
"""

from __future__ import annotations

import re

ALLOWED_KEYWORDS = {
    "$schema", "title", "description",      # Documentation only, never checked
    "type", "properties", "required", "additionalProperties", "enum",
    "minimum", "maximum", "minLength", "maxLength", "pattern",
    "items", "maxItems",
}


class BadSchema(ValueError):
    """The schema FILE itself used a keyword outside the allowed list."""


def check_file(schema) -> None:
    """Raise BadSchema when a schema uses a keyword outside our subset."""
    if not isinstance(schema, dict):
        raise BadSchema("a schema must be a JSON object")
    for key, value in schema.items():
        if key not in ALLOWED_KEYWORDS:
            raise BadSchema(f"keyword not allowed: {key}")
        if key == "properties" and isinstance(value, dict):
            for sub in value.values():
                check_file(sub)
        elif key == "items" and isinstance(value, dict):
            check_file(value)


def _s(path: str, words: str) -> str:
    return f"{path}: {words}" if path else words


def validate(schema: dict, value, path: str = "") -> str | None:
    """None when the value satisfies the schema, else the first problem as a
    plain sentence (`text: must be at most 100000 characters`).

    Note: additionalProperties:false only *refuses* extra keys; when it is not
    false and not declared, extra keys pass (routes declare what they accept).
    """
    if not isinstance(schema, dict):
        return None
    t = schema.get("type")
    if t is not None:
        types = t if isinstance(t, list) else [t]
        if not any(_is_type(tt, value) for tt in types):
            want = " or ".join(str(tt) for tt in types)
            return _s(path, f"must be {want}")
    if "enum" in schema and value not in schema["enum"]:
        return _s(path, "must be one of " + ", ".join(repr(x) for x in schema["enum"]))
    if isinstance(value, str):
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            return _s(path, f"must be at most {schema['maxLength']} characters")
        if "minLength" in schema and len(value) < schema["minLength"]:
            return _s(path, f"must be at least {schema['minLength']} characters")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value, re.S):
            return _s(path, f"must match the pattern {schema['pattern']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            return _s(path, f"must be at least {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            return _s(path, f"must be at most {schema['maximum']}")
    if isinstance(value, list):
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            return _s(path, f"must be at most {schema['maxItems']} items")
        sub = schema.get("items")
        if isinstance(sub, dict):
            for i, v in enumerate(value):
                prob = validate(sub, v, f"{path}[{i}]" if path else f"[{i}]")
                if prob:
                    return prob
    if isinstance(value, dict):
        props = schema.get("properties") or {}
        for req in schema.get("required") or []:
            if req not in value:
                return _s(path + ("." if path else "") + req, "is required")
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    label = key if not path else f"{path}.{key}"
                    return _s(label, "isn't allowed here")
        for key, sub in props.items():
            if key in value:
                sub_path = f"{path}.{key}" if path else key
                prob = validate(sub, value[key], sub_path)
                if prob:
                    return prob
    return None


def _is_type(t, value) -> bool:
    if t == "object":
        return isinstance(value, dict)
    if t == "array":
        return isinstance(value, list)
    if t == "string":
        return isinstance(value, str)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if t == "boolean":
        return isinstance(value, bool)
    if t == "null":
        return value is None
    return False
