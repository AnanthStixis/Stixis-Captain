"""Claude Enterprise "Inference hooks" adapter: the wire protocol only.

Anthropic POSTs the conversation to a URL the organisation owns before a governed prompt
reaches the model, and waits for `allow` or `deny`. This module is the protocol side of that
(verify the signature, read the frame, build the verdict). Every decision is made by the
Captain Core through the route in `app.py`; nothing here inspects, scores or decides.

Source of truth for the protocol (beta; field names may change):
  https://platform.claude.com/docs/en/manage-claude/inference-hooks-endpoint
  https://platform.claude.com/docs/en/manage-claude/inference-hooks-configuration

What the protocol does and does not allow (so the adapter never claims more):
- The verdict is `allow` or `deny` only. A prompt cannot be rewritten or masked. Where policy
  needs masking, the only honest answer is deny, and the reason must say it was not sent.
- The caller is Anthropic, not the employee. Who the person is comes from `actor`
  (account email), which Captain maps to a principal; there is no employee credential.
- The frame has no tokens, cost or usage. Usage comes from the vendor importers.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from captain.core.models import ContentRef

TOLERANCE_SECONDS = 300  # Standard Webhooks: reject a timestamp further than this from now
MAX_DENY_REASON = 500  # Anthropic truncates longer reasons
MAX_REFERENCE_ID = 50
CONFIG_TEST = "config-test"  # `source.application` of "Test connection" and breaker recovery


def verify_signature(
    secrets: Sequence[str],
    headers: Mapping[str, str],
    body: bytes,
    now: float | None = None,
) -> bool:
    """Standard Webhooks check: HMAC-SHA256 over `{webhook-id}.{webhook-timestamp}.{raw body}`
    with the signing secret (the base64 value after `whsec_`), compared in constant time.
    Any of `secrets` may match (a rotation overlaps for about a minute). Unsigned or stale
    requests are refused. Header names are looked up case-insensitively."""
    h = {k.lower(): v for k, v in headers.items()}
    msg_id, ts, sigs = h.get("webhook-id"), h.get("webhook-timestamp"), h.get("webhook-signature")
    if not (msg_id and ts and sigs):
        return False
    try:
        signed_at = int(ts)
    except ValueError:
        return False
    if abs((time.time() if now is None else now) - signed_at) > TOLERANCE_SECONDS:
        return False
    payload = f"{msg_id}.{ts}.".encode() + body
    offered = [s.split(",", 1)[1] for s in sigs.split() if s.startswith("v1,") and "," in s]
    for secret in secrets:
        try:
            key = base64.b64decode(secret.removeprefix("whsec_"), validate=True)
        except ValueError:
            continue  # a misconfigured secret never matches; it must not crash the check
        if not key:
            continue  # an empty key would let anyone forge a signature
        expected = base64.b64encode(hmac.new(key, payload, hashlib.sha256).digest()).decode()
        if any(hmac.compare_digest(expected, o) for o in offered):
            return True
    return False


def parse_frame(raw: bytes) -> dict[str, Any] | None:
    try:
        frame = json.loads(raw)
    except ValueError:
        return None
    return frame if isinstance(frame, dict) else None


def actor_of(frame: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """(email, tagged account id) of the person the request is attributed to. Either can be
    missing; `actor.type` other than "user" (none is sent today) gives no person."""
    actor = frame.get("actor")
    if not isinstance(actor, dict) or actor.get("type", "user") != "user":
        return None, None
    email, ident = actor.get("email_address"), actor.get("id")
    return (
        email.strip() if isinstance(email, str) and email.strip() else None,
        ident if isinstance(ident, str) and ident else None,
    )


def source_of(frame: Mapping[str, Any]) -> str:
    src = frame.get("source")
    app = src.get("application") if isinstance(src, dict) else None
    return app if isinstance(app, str) and app else "unknown"


def _blocks(message: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    content = message.get("content")
    if isinstance(content, str):  # not in the documented schema; tolerate it
        return [{"type": "text", "text": content}]
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def contents_from_frame(frame: Mapping[str, Any]) -> tuple[ContentRef, ...]:
    """What to inspect, as Core content.

    A prompt frame carries the whole conversation up to this model call, every time. Earlier
    turns were inspected when they were sent, so only what is NEW is inspected now: the
    messages after the last assistant message (the person's new message, and any tool results
    returned to the model). The person's own newest text is the "prompt" (the personal-use
    check reads only that); attachments and tool results are untrusted documents (an
    injection can hide there); a tool-call frame is the model's own arguments.

    Tool results arrive under the `user` role in this protocol, so the role comes from the
    block type, not the message. Unknown block types and null fields are skipped, never
    rejected (forward compatibility)."""
    messages = [m for m in (frame.get("messages") or []) if isinstance(m, dict)]
    if frame.get("type") == "tool_call":
        new = messages[-1:]  # only the assistant message the model just produced
    else:
        last_assistant = max(
            (i for i, m in enumerate(messages) if m.get("role") == "assistant"), default=-1
        )
        new = messages[last_assistant + 1 :]
    out: list[ContentRef] = []
    prompt_at = -1  # the person's newest typed text is the prompt
    for m in new:
        for b in _blocks(m):
            kind = b.get("type")
            if kind == "text" and isinstance(b.get("text"), str) and b["text"].strip():
                if m.get("role") == "user":
                    prompt_at = len(out)
                    out.append(ContentRef(text=b["text"], trusted=True, role="user"))
                else:
                    out.append(ContentRef(text=b["text"], trusted=False, role="assistant"))
            elif kind == "attachment" and isinstance(b.get("text"), str) and b["text"].strip():
                out.append(ContentRef(text=b["text"], trusted=False, role="tool"))
            elif kind == "tool_result" and isinstance(b.get("content"), str):
                if b["content"].strip():
                    out.append(ContentRef(text=b["content"], trusted=False, role="tool"))
            elif kind == "tool_use" and "input" in b:
                args = json.dumps(b["input"], ensure_ascii=False, default=str)
                out.append(ContentRef(text=args, trusted=False, role="assistant"))
    if prompt_at >= 0:
        out[prompt_at] = out[prompt_at].model_copy(update={"is_prompt": True})
    return tuple(out)


@dataclass(frozen=True, slots=True)
class HookVerdict:
    allow: bool
    reason: str = ""  # shown to the employee when denied; never echoes their content
    reference_id: str | None = None  # opaque join key to Anthropic's denial activity

    def body(self) -> dict[str, Any]:
        if self.allow:
            return {"action": "allow"}
        out: dict[str, Any] = {"action": "deny", "deny_reason": self.reason[:MAX_DENY_REASON]}
        if self.reference_id:
            out["reference_id"] = self.reference_id[:MAX_REFERENCE_ID]
        return out


@dataclass(frozen=True, slots=True)
class ClaudeHookConfig:
    """How one organisation's Claude Enterprise connects to this gateway.

    `signing_secrets`: the `whsec_...` value Anthropic shows once when the endpoint is saved
    (two while a rotation overlaps). `tenant_id`: Anthropic's id for the organisation; when
    set, frames from any other organisation are refused. `actors`: Claude account email (or
    tagged account id) -> Captain principal id; the SAME map the vendor importers use, so a
    prompt check and that person's imported usage land on one person.
    `fail_closed`: when Captain itself cannot decide (an internal fault), answer `deny`
    instead of an error, so the organisation's own failure setting (which defaults to ALLOW)
    cannot let an uninspected prompt through."""

    signing_secrets: tuple[str, ...]
    tenant_id: str | None = None
    actors: Mapping[str, str] = field(default_factory=dict)
    fail_closed: bool = True
