"""Attributes and attribute rules (ADR-011).

People and AI systems carry attributes: short facts such as a person's department or
location, or a system's data classification. Attribute rules in the policy bundle
(`data.captain.attribute_rules`, evaluated by OPA in `policies/captain/decision.rego`)
block a request, or hold a tool call for approval, when their conditions match.

This module checks both: attributes when an administrator saves them, and rules before a
policy bundle is built and signed, so a mistyped rule is caught in review rather than
silently never matching in production.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

ATTRIBUTE_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
MAX_ATTRIBUTES = 20
MAX_VALUE = 100

# Facts every request has. Their names cannot be used for attributes.
BUILTIN_FACTS = (
    "principal.id",
    "principal.type",
    "principal.role",
    "principal.team",
    "register.id",
    "register.tier",
    "register.autonomy",
    "request.channel",
    "request.action",
    "request.model",
    "request.tool",
    "environment",
    "project",
    "application",
)
RESERVED_PERSON_KEYS = frozenset({"id", "type", "role", "team"})
RESERVED_SYSTEM_KEYS = frozenset({"id", "tier", "autonomy"})

RULE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
EFFECTS = ("block", "require_approval")
MAX_RULES = 200
MAX_CONDITIONS = 10
MAX_RULE_VALUES = 100


def clean_attributes(raw: Mapping[str, Any] | None, reserved: frozenset[str]) -> dict[str, str]:
    """Attributes as stored: names lower-case, values trimmed, empty values dropped.
    Raises ValueError with a sentence an administrator can act on."""
    if not raw:
        return {}
    if len(raw) > MAX_ATTRIBUTES:
        raise ValueError(f"at most {MAX_ATTRIBUTES} attributes")
    out: dict[str, str] = {}
    for k, v in raw.items():
        key = str(k).strip().lower()
        if not ATTRIBUTE_KEY.fullmatch(key):
            raise ValueError(
                f"attribute name '{str(k)[:40]}' must start with a letter and use only "
                "a-z, 0-9 and _ (at most 40 characters)"
            )
        if key in reserved:
            raise ValueError(f"'{key}' is built in and cannot be used as an attribute name")
        if not isinstance(v, str):
            raise ValueError(f"attribute '{key}' must be text")
        value = v.strip()
        if len(value) > MAX_VALUE:
            raise ValueError(f"attribute '{key}' is longer than {MAX_VALUE} characters")
        if value:
            out[key] = value
    return dict(sorted(out.items()))


def fact_name_ok(name: object) -> bool:
    """A name a rule condition may test: a built-in fact, or `principal.<attribute>` /
    `register.<attribute>`."""
    if not isinstance(name, str):
        return False
    if name in BUILTIN_FACTS:
        return True
    for prefix, reserved in (
        ("principal.", RESERVED_PERSON_KEYS),
        ("register.", RESERVED_SYSTEM_KEYS),
    ):
        if name.startswith(prefix):
            key = name[len(prefix) :]
            return bool(ATTRIBUTE_KEY.fullmatch(key)) and key not in reserved
    return False


def _values_problem(where: str, values: object) -> str | None:
    if not isinstance(values, list) or not values:
        return f"{where}: needs a non-empty list of values"
    if len(values) > MAX_RULE_VALUES:
        return f"{where}: at most {MAX_RULE_VALUES} values"
    for v in values:
        if not isinstance(v, str) or not v.strip() or len(v) > MAX_VALUE:
            return f"{where}: every value must be text of 1 to {MAX_VALUE} characters"
    return None


def rule_problems(rules: object) -> list[str]:
    """Everything wrong with `attribute_rules`, as sentences. Empty means valid."""
    if rules is None:
        return []
    if not isinstance(rules, list):
        return ["attribute_rules must be a list"]
    if len(rules) > MAX_RULES:
        return [f"at most {MAX_RULES} attribute rules"]
    problems: list[str] = []
    seen: set[str] = set()
    for i, rule in enumerate(rules):
        where = f"attribute_rules[{i}]"
        if not isinstance(rule, dict):
            problems.append(f"{where}: must be an object")
            continue
        rid = rule.get("id")
        if isinstance(rid, str):
            where = f"rule '{rid}'"
        extra = sorted(set(rule) - {"id", "effect", "message", "when", "description"})
        if extra:
            problems.append(f"{where}: unknown field(s) {', '.join(extra)}")
        if not isinstance(rid, str) or not RULE_ID.fullmatch(rid):
            problems.append(f"{where}: id must be lower-case letters, digits and dashes")
        elif rid in seen:
            problems.append(f"{where}: id is used twice")
        else:
            seen.add(rid)
        if rule.get("effect") not in EFFECTS:
            problems.append(f"{where}: effect must be one of {', '.join(EFFECTS)}")
        msg = rule.get("message")
        if not isinstance(msg, str) or not 3 <= len(msg.strip()) <= 300:
            problems.append(f"{where}: message must be 3 to 300 characters")
        desc = rule.get("description")
        if desc is not None and (not isinstance(desc, str) or len(desc) > 500):
            problems.append(f"{where}: description must be text of at most 500 characters")
        when = rule.get("when")
        if not isinstance(when, list) or not when:
            problems.append(f"{where}: needs at least one condition in 'when'")
            continue
        if len(when) > MAX_CONDITIONS:
            problems.append(f"{where}: at most {MAX_CONDITIONS} conditions")
        for j, c in enumerate(when):
            cw = f"{where}, condition {j + 1}"
            if not isinstance(c, dict):
                problems.append(f"{cw}: must be an object")
                continue
            extra = sorted(set(c) - {"attr", "any_of", "none_of"})
            if extra:
                problems.append(f"{cw}: unknown field(s) {', '.join(extra)}")
            if not fact_name_ok(c.get("attr")):
                problems.append(
                    f"{cw}: attr must be a built-in fact ({', '.join(BUILTIN_FACTS)}) "
                    "or principal.<attribute> / register.<attribute>"
                )
            ops = [k for k in ("any_of", "none_of") if k in c]
            if len(ops) != 1:
                problems.append(f"{cw}: needs exactly one of any_of or none_of")
                continue
            p = _values_problem(f"{cw} ({ops[0]})", c[ops[0]])
            if p:
                problems.append(p)
    return problems


def describe_rule(rule: Mapping[str, Any]) -> str:
    """One line for the console, e.g. "principal.department is HR and
    register.data_classification is not public"."""
    parts = []
    for c in rule.get("when") or []:
        if "any_of" in c:
            parts.append(f"{c.get('attr')} is {' or '.join(map(str, c['any_of']))}")
        elif "none_of" in c:
            parts.append(f"{c.get('attr')} is not {' or '.join(map(str, c['none_of']))}")
    return " and ".join(parts)
