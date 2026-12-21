"""Native OpenAI Responses API through the governed gateway pipeline.

`responses.py` translates /v1/responses into Chat Completions, which cannot carry what Codex
sends (custom tools with grammars, tools delivered as input items, reasoning items). This
module forwards the Responses request as it is, but only after the SAME centralized
governance has run: the text of every content location is handed to the shared `prepare()`
(inspection, personal-use, masking, policy, budget, routing), and only the masked text is put
back. Nothing here decides anything: it finds text, hands it to Core, and writes the answer back.

Request: every structure is on an allow-list. A structure that is not listed is REFUSED
(UNSUPPORTED_CONTENT), never forwarded unseen. Tool DEFINITIONS (`tools`, `additional_tools`)
and opaque model state (`reasoning.encrypted_content`, compaction) are forwarded without
inspection by design: they are not employee or model text, and the limitation is recorded on
the ledger event (`details.native_responses`).

Response: every text-bearing event is held and released through the Core's output guard, one
guard per output item, so a value split across deltas is still caught, and the repeated
snapshots (`*.done`, `response.completed`) are rebuilt from the guarded text so nothing
unguarded can reach the client through them. An event that carries text but is not on the
list ends the stream (fail closed).
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

# What a spot's role means to the Core (see app._ROLES): developer instructions are system
# text, tool output is untrusted (indirect prompt injection), everything else a person typed
# or the model said.
USER, ASSISTANT, SYSTEM, TOOL = "user", "assistant", "system", "tool"

USAGE_CONTRACT = "openai_responses"

_TEXT_PARTS = {"input_text", "output_text", "text"}
# Never forwarded: they point at state Captain cannot see, or hold content it cannot inspect.
_REFUSED_TOP = {
    "previous_response_id": "server-side state cannot be inspected; send the full input",
    "conversation": "server-side state cannot be inspected; send the full input",
    "prompt": "stored prompt templates cannot be inspected; send the text in `input`",
}
# Item types whose payload is opaque to Captain (encrypted by the model provider). They only
# carry the model's earlier state, never new employee text.
_OPAQUE_ITEMS = {"reasoning", "compaction", "compaction_summary"}
# Tool definitions: forwarded unchanged and not inspected (see module docstring).
_DEFINITION_ITEMS = {"additional_tools"}

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._:-]")


class NativeRefusal(Exception):
    """The request cannot be governed as sent. Becomes an HTTP error before anything is
    reserved or forwarded."""

    def __init__(self, message: str, code: str = "UNSUPPORTED_CONTENT", status: int = 400) -> None:
        super().__init__(message)
        self.message, self.code, self.status = message, code, status


@dataclass(frozen=True)
class Spot:
    """One piece of text in the request body and where it lives."""

    path: tuple[str | int, ...]
    text: str
    role: str


@dataclass
class Extracted:
    body: dict[str, Any]
    spots: list[Spot]
    # Honest limitations of THIS request, recorded as evidence.
    opaque_items: int = 0
    definition_items: int = 0
    notes: list[str] = field(default_factory=list)

    def messages(self) -> list[dict[str, Any]]:
        """The spots as chat messages, in request order, one per spot: the shape the shared
        `prepare()` inspects. The wire format is irrelevant to inspection."""
        return [{"role": s.role, "content": s.text} for s in self.spots]


def _obj(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _name(v: Any) -> str:
    return _SAFE_NAME.sub("?", str(v))[:40]


def _add(spots: list[Spot], path: tuple[str | int, ...], text: Any, role: str) -> None:
    if isinstance(text, str) and text:
        spots.append(Spot(path, text, role))


def _content(
    spots: list[Spot], path: tuple[str | int, ...], content: Any, role: str, where: str
) -> None:
    if content is None:
        return
    if isinstance(content, str):
        _add(spots, path, content, role)
        return
    if not isinstance(content, list):
        raise NativeRefusal(f"{where}: content must be a string or a list of parts")
    for j, part in enumerate(content):
        kind = part.get("type") if isinstance(part, dict) else None
        if kind in _TEXT_PARTS:
            _add(spots, (*path, j, "text"), part.get("text"), role)
        elif kind == "refusal":
            _add(spots, (*path, j, "refusal"), part.get("refusal"), role)
        else:
            raise NativeRefusal(
                f"{where}: '{_name(kind)}' content is not governed through Captain; "
                "only text is. Images and files are refused."
            )


def _item(spots: list[Spot], i: int, it: Any, out: Extracted) -> None:
    if not isinstance(it, dict):
        raise NativeRefusal("each input item must be an object")
    base: tuple[str | int, ...] = ("input", i)
    kind = it.get("type") or ("message" if "role" in it else None)
    if kind == "message":
        role = {"developer": SYSTEM, "system": SYSTEM, "user": USER, "assistant": ASSISTANT}.get(
            str(it.get("role"))
        )
        if role is None:
            raise NativeRefusal(f"unsupported message role: {_name(it.get('role'))}")
        _content(spots, (*base, "content"), it.get("content"), role, str(it.get("role")))
    elif kind == "function_call":
        _add(spots, (*base, "arguments"), it.get("arguments"), ASSISTANT)
    elif kind == "custom_tool_call":
        _add(spots, (*base, "input"), it.get("input"), ASSISTANT)
    elif kind in ("function_call_output", "custom_tool_call_output", "local_shell_call_output"):
        _content(spots, (*base, "output"), it.get("output"), TOOL, str(kind))
    elif kind == "local_shell_call":
        action = _obj(it.get("action"))
        cmd = action.get("command")
        if isinstance(cmd, list):
            for k, c in enumerate(cmd):
                _add(spots, (*base, "action", "command", k), c, ASSISTANT)
        env = action.get("env")
        if isinstance(env, dict):
            for key, v in env.items():
                _add(spots, (*base, "action", "env", key), v, ASSISTANT)
    elif kind in _OPAQUE_ITEMS:
        out.opaque_items += 1
        # Readable parts of a reasoning item (summaries) are model text: inspect them.
        for field_name in ("summary", "content"):
            parts = it.get(field_name)
            if isinstance(parts, list):
                for j, p in enumerate(parts):
                    if isinstance(p, dict):
                        _add(spots, (*base, field_name, j, "text"), p.get("text"), ASSISTANT)
    elif kind in _DEFINITION_ITEMS:
        out.definition_items += 1
    else:
        raise NativeRefusal(f"input item type '{_name(kind)}' is not governed through Captain")


def extract(raw: Any, *, strip_encrypted_reasoning: bool = False) -> Extracted:
    """Walk the request on an allow-list and collect every piece of text to inspect."""
    if not isinstance(raw, dict):
        raise NativeRefusal("request body must be a JSON object", "invalid_request")
    if not isinstance(raw.get("model"), str) or not raw["model"]:
        raise NativeRefusal("model is required", "invalid_request")
    for k, why in _REFUSED_TOP.items():
        if raw.get(k):
            raise NativeRefusal(f"{k} is not supported through Captain: {why}")
    body = copy.deepcopy(raw)
    if strip_encrypted_reasoning and isinstance(body.get("include"), list):
        body["include"] = [x for x in body["include"] if x != "reasoning.encrypted_content"]
    out = Extracted(body=body, spots=[])
    spots = out.spots
    if isinstance(body.get("instructions"), str):
        _add(spots, ("instructions",), body["instructions"], SYSTEM)
    elif body.get("instructions") is not None:
        raise NativeRefusal("instructions must be a string")
    items = body.get("input")
    if isinstance(items, str):
        _add(spots, ("input",), items, USER)
    elif isinstance(items, list) and items:
        for i, it in enumerate(items):
            _item(spots, i, it, out)
    else:
        raise NativeRefusal(
            "input must be a string or a non-empty list of items", "invalid_request"
        )
    if not any(s.role == USER for s in spots):
        # Nothing a person typed: there is nothing for the personal-use check to judge, and
        # a request made only of tool state must not slip past it as "no prompt".
        out.notes.append("no_user_text")
    return out


def apply(ex: Extracted, texts: list[str]) -> dict[str, Any]:
    """The body with each spot's text replaced by the (masked) text Core returned."""
    if len(texts) != len(ex.spots):
        raise NativeRefusal("internal: masked text count mismatch", "INTERNAL_ERROR", 500)
    body = copy.deepcopy(ex.body)
    for s, text in zip(ex.spots, texts, strict=True):
        node: Any = body
        for step in s.path[:-1]:
            node = node[step]
        node[s.path[-1]] = text
    return body


# ============================================================================= response


def _texts_of_item(item: dict[str, Any]) -> list[tuple[tuple[str | int, ...], str]]:
    """The text-bearing locations of one OUTPUT item, as (path inside the item, text)."""
    kind = item.get("type")
    out: list[tuple[tuple[Any, ...], str]] = []
    if kind == "message":
        for j, p in enumerate(item.get("content") or []):
            if isinstance(p, dict):
                for k in ("text", "refusal"):
                    if isinstance(p.get(k), str):
                        out.append((("content", j, k), p[k]))
    elif kind == "function_call":
        if isinstance(item.get("arguments"), str):
            out.append((("arguments",), item["arguments"]))
    elif kind == "custom_tool_call":
        if isinstance(item.get("input"), str):
            out.append((("input",), item["input"]))
    elif kind == "local_shell_call":
        for n, c in enumerate(_obj(item.get("action")).get("command") or []):
            if isinstance(c, str):
                out.append((("action", "command", n), c))
    elif kind == "reasoning":
        for f in ("summary", "content"):
            for j, p in enumerate(item.get(f) or []):
                if isinstance(p, dict) and isinstance(p.get("text"), str):
                    out.append(((f, j, "text"), p["text"]))
    return out


def _set(node: Any, path: tuple[str | int, ...], value: str) -> None:
    for step in path[:-1]:
        node = node[step]
    node[path[-1]] = value


def count_chars(item: dict[str, Any]) -> int:
    return sum(len(t) for _, t in _texts_of_item(item))


def output_texts_of_response(resp: dict[str, Any]) -> list[tuple[int, tuple[str | int, ...], str]]:
    out: list[tuple[int, tuple[str | int, ...], str]] = []
    for i, it in enumerate(resp.get("output") or []):
        if isinstance(it, dict):
            out.extend((i, p, t) for p, t in _texts_of_item(it))
    return out


def count_chars_of(resp: dict[str, Any]) -> int:
    return sum(len(t) for _, _, t in output_texts_of_response(resp))


def is_json_object_text(text: str) -> bool:
    try:
        json.loads(text)
    except ValueError:
        return False
    return True


# ----------------------------------------------------------------- stream event model

# Events that only describe structure. They carry no model text and are forwarded as they are.
_STRUCTURAL = {
    "response.created",
    "response.in_progress",
    "response.queued",
    "response.content_part.added",
    "response.reasoning_summary_part.added",
    "response.web_search_call.in_progress",
    "response.web_search_call.searching",
    "response.web_search_call.completed",
}
_TEXT_DELTA = {
    "response.output_text.delta": "text",
    "response.refusal.delta": "refusal",
    "response.reasoning_summary_text.delta": "summary",
    "response.reasoning_text.delta": "reasoning",
}
_TEXT_DONE = {
    "response.output_text.done": ("text", "text"),
    "response.refusal.done": ("refusal", "refusal"),
    "response.reasoning_summary_text.done": ("summary", "text"),
    "response.reasoning_text.done": ("reasoning", "text"),
}
# Tool-call text is released whole: arguments are only meaningful (and only safely
# maskable) as a complete document, and a command must not run half-inspected.
_WHOLE_DELTA = {
    "response.function_call_arguments.delta",
    "response.custom_tool_call_input.delta",
}
_WHOLE_DONE = {
    "response.function_call_arguments.done": "arguments",
    "response.custom_tool_call_input.done": "input",
}
_TERMINAL = {"response.completed", "response.incomplete", "response.failed"}
_TEXT_KEYS = ("delta", "text", "arguments", "input", "output", "part", "item", "response")


def error_event(code: str, message: str) -> dict[str, Any]:
    return {"type": "response.failed", "response": {"status": "failed",
            "error": {"code": code, "message": message}}}  # fmt: skip


class UnsupportedEvent(Exception):
    """A stream event that may carry text but is not one this module can guard."""


class StreamRewriter:
    """Turns the provider's event stream into the guarded one. `guard()` makes a fresh Core
    output guard; `block(entity)` is raised through as OutputBlockedError by the guard itself.

    Per output item (and content part) one guard sees the text in order; each delta is
    released only as far as the guard allows; the matching `.done` event and the final
    `response.completed` snapshot carry the guarded text, never the provider's."""

    def __init__(self, make_guard: Any, alias: str) -> None:
        self._make = make_guard
        self._alias = alias
        self._guards: dict[tuple[Any, ...], Any] = {}
        self._said: dict[tuple[Any, ...], list[str]] = {}
        self._held: dict[tuple[Any, ...], list[str]] = {}
        self.usage: dict[str, Any] | None = None
        self.out_chars = 0
        self.first_text_seen = False
        self.terminal: str | None = None
        self.response_id: str | None = None

    # -- helpers
    def _g(self, key: tuple[Any, ...]) -> Any:
        if key not in self._guards:
            self._guards[key] = self._make()
            self._said[key] = []
        return self._guards[key]

    def _whole(self, text: str) -> str:
        g = self._make()
        return "".join(g.feed(text)) + "".join(g.finish())

    def _finish(self, key: tuple[Any, ...]) -> str:
        """Everything the guard still holds for `key`, then the guarded text in full."""
        g = self._g(key)
        rest = "".join(g.finish())
        if rest:
            self._said[key].append(rest)
        self._rest = rest
        return "".join(self._said[key])

    def _model(self, ev: dict[str, Any]) -> dict[str, Any]:
        r = ev.get("response")
        if isinstance(r, dict) and "model" in r:
            r["model"] = self._alias
        return ev

    # -- the one entry point
    def feed(self, ev: dict[str, Any]) -> Iterator[dict[str, Any]]:
        t = ev.get("type")
        if not isinstance(t, str):
            raise UnsupportedEvent("event without a type")
        if t in _STRUCTURAL:
            yield self._model(ev)
        elif t == "response.output_item.added":
            yield self._item_added(ev)
        elif t in _TEXT_DELTA:
            yield from self._delta(ev, t)
        elif t in _TEXT_DONE:
            yield from self._done(ev, t)
        elif t in _WHOLE_DELTA:
            self._held.setdefault(self._ikey(ev), []).append(str(ev.get("delta", "")))
            self.out_chars += len(str(ev.get("delta", "")))
        elif t in _WHOLE_DONE:
            yield from self._whole_done(ev, t)
        elif t in ("response.content_part.done", "response.reasoning_summary_part.done"):
            yield self._part_done(ev)
        elif t == "response.output_item.done":
            yield self._item_done(ev)
        elif t in _TERMINAL:
            self.terminal = t
            yield self._terminal(ev)
        elif any(k in ev for k in _TEXT_KEYS):
            raise UnsupportedEvent(t)
        else:
            yield ev  # e.g. a rate-limit notice: no text, nothing to guard

    @staticmethod
    def _ikey(ev: dict[str, Any]) -> tuple[Any, ...]:
        return ("item", ev.get("output_index"), ev.get("item_id"))

    @staticmethod
    def _pkey(ev: dict[str, Any], kind: str) -> tuple[Any, ...]:
        return (kind, ev.get("output_index"), ev.get("item_id"), ev.get("content_index",
                ev.get("summary_index")))  # fmt: skip

    def _item_added(self, ev: dict[str, Any]) -> dict[str, Any]:
        item = ev.get("item")
        if isinstance(item, dict):
            for path, text in _texts_of_item(item):
                _set(item, path, self._whole(text) if text else text)
        return ev

    def _delta(self, ev: dict[str, Any], t: str) -> Iterator[dict[str, Any]]:
        key = self._pkey(ev, _TEXT_DELTA[t])
        text = str(ev.get("delta", ""))
        self.out_chars += len(text)
        for piece in self._g(key).feed(text):
            self._said[key].append(piece)
            self.first_text_seen = True
            yield {**ev, "delta": piece}

    def _done(self, ev: dict[str, Any], t: str) -> Iterator[dict[str, Any]]:
        kind, field_name = _TEXT_DONE[t]
        key = self._pkey(ev, kind)
        if key not in self._guards:  # a provider that sent only the final text
            self.out_chars += len(str(ev.get(field_name, "")))
            self._g(key).feed(str(ev.get(field_name, "")))
        full = self._finish(key)
        if self._rest:
            yield self._delta_of(ev, t, field_name, self._rest)
        yield {**ev, field_name: full}

    @staticmethod
    def _delta_of(ev: dict[str, Any], t: str, field_name: str, text: str) -> dict[str, Any]:
        """A delta event for `text`, built from a `.done` event WITHOUT its full-text field:
        the provider's unguarded text must not ride along on the event that carries ours."""
        base = {k: v for k, v in ev.items() if k != field_name}
        return {**base, "type": t.rsplit(".", 1)[0] + ".delta", "delta": text}

    def _whole_done(self, ev: dict[str, Any], t: str) -> Iterator[dict[str, Any]]:
        field_name = _WHOLE_DONE[t]
        held = "".join(self._held.pop(self._ikey(ev), []))
        text = str(ev.get(field_name, held))
        guarded = self._whole(text)
        if (
            t == "response.function_call_arguments.done"
            and text
            and not is_json_object_text(guarded)
            and is_json_object_text(text)
        ):
            # Masking must not turn a valid tool call into an invalid one: stop instead.
            raise UnsupportedEvent("masked tool-call arguments are not valid JSON")
        self.first_text_seen = True
        yield self._delta_of(ev, t, field_name, guarded)
        yield {**ev, field_name: guarded}

    def _part_done(self, ev: dict[str, Any]) -> dict[str, Any]:
        part = ev.get("part")
        if isinstance(part, dict):
            for k in ("text", "refusal"):
                if isinstance(part.get(k), str):
                    kind = "text" if k == "text" else "refusal"
                    key = self._pkey(ev, kind)
                    part[k] = (
                        "".join(self._said[key]) if key in self._said else self._whole(part[k])
                    )
        return ev

    def _item_done(self, ev: dict[str, Any]) -> dict[str, Any]:
        item = ev.get("item")
        if isinstance(item, dict):
            self._rewrite_item(item, ev.get("output_index"))
        return ev

    def _rewrite_item(self, item: dict[str, Any], index: Any) -> None:
        iid = item.get("id")
        for path, text in _texts_of_item(item):
            if item.get("type") == "message":
                key: tuple[Any, ...] = (
                    "refusal" if path[-1] == "refusal" else "text",
                    index,
                    iid,
                    path[1],
                )
                guarded = "".join(self._said[key]) if key in self._said else self._whole(text)
            elif item.get("type") == "reasoning":
                key = ("summary" if path[0] == "summary" else "reasoning", index, iid, path[1])
                guarded = "".join(self._said[key]) if key in self._said else self._whole(text)
            else:  # tool-call text was released whole: guard it again, identically
                guarded = self._whole(text)
            _set(item, path, guarded)

    def _terminal(self, ev: dict[str, Any]) -> dict[str, Any]:
        r = ev.get("response")
        if isinstance(r, dict):
            if isinstance(r.get("id"), str):
                self.response_id = r["id"]
            if isinstance(r.get("usage"), dict):
                self.usage = r["usage"]
            for i, it in enumerate(r.get("output") or []):
                if isinstance(it, dict):
                    self._rewrite_item(it, i)
            self._model(ev)
        return ev


def guard_response(resp: dict[str, Any], make_guard: Any, alias: str) -> tuple[dict[str, Any], int]:
    """Non-streaming: the response with every text location guarded, and how many characters
    of model output it held (for estimating usage the provider did not report)."""
    out = copy.deepcopy(resp)
    chars = 0
    for it in out.get("output") or []:
        if not isinstance(it, dict):
            continue
        for path, text in _texts_of_item(it):
            chars += len(text)
            g = make_guard()
            guarded = "".join(g.feed(text)) + "".join(g.finish())
            if (
                it.get("type") == "function_call"
                and not is_json_object_text(guarded)
                and is_json_object_text(text)
            ):
                raise UnsupportedEvent("masked tool-call arguments are not valid JSON")
            _set(it, path, guarded)
    if "model" in out:
        out["model"] = alias
    return out, chars
