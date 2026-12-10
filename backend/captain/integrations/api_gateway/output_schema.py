"""Check a model's JSON answer against the schema the caller asked for (FR-10)."""

from __future__ import annotations

import json
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

MAX_SCHEMA_CHARS = 100_000


def _safe(node: Any) -> Any:
    """The caller's schema runs inside Captain: no references outside the schema (it would
    make Captain fetch an address) and no regular expressions (they can be made to hang)."""
    if isinstance(node, list):
        return [_safe(v) for v in node]
    if not isinstance(node, dict):
        return node
    ref = node.get("$ref") or node.get("$dynamicRef")
    if ref is not None and not str(ref).startswith("#"):
        raise ValueError("response_format schema may only use references inside itself")
    out = {k: _safe(v) for k, v in node.items() if k not in ("pattern", "patternProperties")}
    if "patternProperties" in node:  # without them these would refuse allowed fields
        out.pop("additionalProperties", None)
        out.pop("unevaluatedProperties", None)
    return out


def output_schema(response_format: Any) -> dict[str, Any] | None:
    """The schema to check against, or None when the caller asked for none. Raises
    ValueError for a schema Captain will not run."""
    if not isinstance(response_format, dict) or response_format.get("type") != "json_schema":
        return None
    wrapper = response_format.get("json_schema")
    schema = wrapper.get("schema") if isinstance(wrapper, dict) else None
    if schema is None:
        return None
    if not isinstance(schema, dict) or len(json.dumps(schema)) > MAX_SCHEMA_CHARS:
        raise ValueError("response_format schema must be an object under 100 KB")
    try:
        safe: dict[str, Any] = _safe(schema)
        Draft202012Validator.check_schema(safe)
    except (SchemaError, RecursionError) as e:
        raise ValueError("response_format schema is not a valid JSON schema") from e
    return safe


def matches(text: str, schema: dict[str, Any]) -> bool:
    try:
        return bool(Draft202012Validator(schema).is_valid(json.loads(text)))
    except Exception:  # noqa: BLE001 - bad JSON, unresolvable or endless references
        return False
