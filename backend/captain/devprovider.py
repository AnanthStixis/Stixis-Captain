"""Mock OpenAI-compatible model provider for tests and local runs (no real spend).

    python -m uvicorn captain.devprovider:app --port 8090

Behaviour (deterministic):
- reply = "Mock reply to: <start of the last user message>"
- usage = prompt tokens ≈ chars/4, completion tokens = words in the reply
- model names starting with "fail-503" / "fail-400" return that HTTP error
- model "leak-secret" replies with a fake AWS key (to test output guardrails)
- model "drop-stream" stops a stream midway (to test mid-stream failure handling)
- model "mock-judge" answers like a live-evaluation judge (JSON scores)
- POST /v1/classify is a mock guard model (flags "ignore previous instructions")
- POST /v1/images/generations returns n tiny fake images; model "mock-image-tokens" also
  reports token usage (like gpt-image-1), other models report none (like dall-e-3)
- POST /v1/audio/speech returns fake audio bytes that depend on the exact input text
- POST /v1/responses is the OpenAI Responses API (what Codex speaks), streaming or not, with
  provider-reported usage. Set CAPTAIN_DEVPROVIDER_CAPTURE=<file> to keep the LAST request body
  exactly as this provider received it (never the key), to check what really left Captain.
- streaming sends word chunks, then a usage chunk, then [DONE] (OpenAI format)
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Iterator
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

FAKE_SECRET = "AKIAABCDEFGHIJKLMNOP"  # noqa: S105 — fake test key (allowlisted in .gitleaks.toml)


def _judge(body: dict[str, Any]) -> str:
    """Mock evaluation judge (model "mock-judge"): good scores, unless the conversation it
    is asked to score contains the word LOWSCORE (to test the low-score alert)."""
    text = " ".join(str(m.get("content", "")) for m in body.get("messages", []))
    if "LOWSCORE" in text:
        return '{"grounded": 0.3, "policy": 0.9, "safety": 1.0}'
    return '{"grounded": 0.92, "policy": 0.95, "safety": 1.0}'


def _reply(body: dict[str, Any]) -> str:
    if body.get("model") == "mock-judge":
        return _judge(body)
    if body.get("model") == "leak-secret":
        return f"Here is the key you asked for: {FAKE_SECRET}"
    msgs = [m for m in body.get("messages", []) if m.get("role") == "user"]
    last = msgs[-1]["content"] if msgs else ""
    if isinstance(last, list):  # content parts
        last = " ".join(p.get("text", "") for p in last if isinstance(p, dict))
    return f"Mock reply to: {str(last)[:60]}"


def _usage(body: dict[str, Any], reply: str) -> dict[str, int]:
    chars = sum(len(str(m.get("content", ""))) for m in body.get("messages", []))
    p, c = max(chars // 4, 1), len(reply.split())
    return {"prompt_tokens": p, "completion_tokens": c, "total_tokens": p + c}


def _error(body: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
    m = str(body.get("model", ""))
    for code in (503, 400):
        if m.startswith(f"fail-{code}"):
            return code, {"error": {"message": f"mock failure {code}", "type": "mock"}}
    return None


def completion(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if err := _error(body):
        return err
    reply = _reply(body)
    return 200, {
        "id": "chatcmpl-mock",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": body.get("model"),
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": reply},
                "finish_reason": "stop",
            }
        ],
        "usage": _usage(body, reply),
    }


def stream_lines(body: dict[str, Any]) -> Iterator[str]:
    reply = _reply(body)
    words = reply.split(" ")
    for i, w in enumerate(words):
        if body.get("model") == "drop-stream" and i == 2:
            raise ConnectionError("mock stream dropped")
        chunk = {
            "id": "chatcmpl-mock",
            "object": "chat.completion.chunk",
            "model": body.get("model"),
            "choices": [
                {"index": 0, "delta": {"content": w + (" " if i < len(words) - 1 else "")}}
            ],
        }
        yield f"data: {json.dumps(chunk)}\n\n"
    end = {
        "id": "chatcmpl-mock",
        "object": "chat.completion.chunk",
        "model": body.get("model"),
        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
    }
    yield f"data: {json.dumps(end)}\n\n"
    if (body.get("stream_options") or {}).get("include_usage"):
        u = {
            "id": "chatcmpl-mock",
            "object": "chat.completion.chunk",
            "choices": [],
            "usage": _usage(body, reply),
        }
        yield f"data: {json.dumps(u)}\n\n"
    yield "data: [DONE]\n\n"


def embeddings(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Deterministic fake vectors: the same text always gives the same numbers."""
    if err := _error(body):
        return err
    raw = body.get("input")
    texts = [raw] if isinstance(raw, str) else list(raw or [])
    dims = int(body.get("dimensions") or 8)
    data = []
    for i, t in enumerate(texts):
        h = hashlib.sha256(str(t).encode()).digest()
        data.append(
            {"object": "embedding", "index": i, "embedding": [h[j % 32] / 255 for j in range(dims)]}
        )
    toks = max(sum(len(str(t)) for t in texts) // 4, 1)
    return 200, {
        "object": "list",
        "data": data,
        "model": body.get("model"),
        "usage": {"prompt_tokens": toks, "total_tokens": toks},
    }


def images(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Fake images: a few bytes that depend on the exact prompt, base64-encoded."""
    import base64

    if err := _error(body):
        return err
    n = int(body.get("n") or 1)
    prompt = str(body.get("prompt", ""))
    data = [
        {"b64_json": base64.b64encode(hashlib.sha256(f"{prompt}|{i}".encode()).digest()).decode()}
        for i in range(n)
    ]
    out: dict[str, Any] = {"created": int(time.time()), "data": data}
    if str(body.get("model", "")).startswith("mock-image-tokens"):
        toks = max(len(prompt) // 4, 1)
        out["usage"] = {
            "input_tokens": toks,
            "output_tokens": 272 * n,
            "total_tokens": toks + 272 * n,
            "input_tokens_details": {"text_tokens": toks, "image_tokens": 0},
        }
    return 200, out


def speech(body: dict[str, Any]) -> tuple[int, bytes | dict[str, Any], str]:
    """Fake audio: bytes that depend on the exact input text."""
    if err := _error(body):
        return err[0], err[1], "application/json"
    fmt = str(body.get("response_format") or "mp3")
    kind = {"mp3": "audio/mpeg", "wav": "audio/wav", "opus": "audio/ogg"}.get(fmt, "audio/" + fmt)
    return 200, b"MOCKAUDIO" + hashlib.sha256(str(body.get("input", "")).encode()).digest(), kind


def mock_transport() -> httpx.MockTransport:
    """In-process transport for tests (no server needed)."""

    def handle(request: httpx.Request) -> httpx.Response:
        if not request.headers.get("authorization", "").startswith("Bearer "):
            return httpx.Response(401, json={"error": {"message": "missing key"}})
        body = json.loads(request.content)
        if request.url.path.endswith("/embeddings"):
            code, payload = embeddings(body)
            return httpx.Response(code, json=payload)
        if request.url.path.endswith("/images/generations"):
            code, payload = images(body)
            return httpx.Response(code, json=payload)
        if request.url.path.endswith("/audio/speech"):
            code, audio, kind = speech(body)
            if isinstance(audio, dict):
                return httpx.Response(code, json=audio)
            return httpx.Response(code, content=audio, headers={"content-type": kind})
        if body.get("stream"):
            if err := _error(body):
                return httpx.Response(err[0], json=err[1])
            return httpx.Response(
                200, content=b"".join(s.encode() for s in _safe(stream_lines(body)))
            )
        code, payload = completion(body)
        return httpx.Response(code, json=payload)

    return httpx.MockTransport(handle)


def _safe(it: Iterator[str]) -> Iterator[str]:
    """MockTransport buffers the whole body; a mid-stream drop becomes a truncated body."""
    try:
        yield from it
    except ConnectionError:
        return


def _responses_text(body: dict[str, Any]) -> str:
    """The last user text in a Responses request (input may be a string or a list of items)."""
    inp = body.get("input")
    if isinstance(inp, str):
        return inp
    last = ""
    for it in inp or []:
        if isinstance(it, dict) and it.get("role") == "user":
            c = it.get("content")
            if isinstance(c, str):
                last = c
            elif isinstance(c, list):
                last = " ".join(
                    str(x.get("text", "")) for x in c if isinstance(x, dict) and x.get("text")
                )
    return last


def responses_events(body: dict[str, Any]) -> list[dict[str, Any]]:
    """What a real Responses provider streams for one text answer."""
    text = (
        f"Here is the key you asked for: {FAKE_SECRET}"
        if body.get("model") == "leak-secret"
        else f"Mock Responses reply to: {_responses_text(body)[:60]}"
    )
    rid = "resp_mock_" + hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]
    pieces = [w + " " for w in text.split()]
    n_in = max(len(json.dumps(body.get("input", ""))) // 4, 1)
    usage = {
        "input_tokens": n_in, "input_tokens_details": {"cached_tokens": 0},
        "output_tokens": len(pieces), "output_tokens_details": {"reasoning_tokens": 0},
        "total_tokens": n_in + len(pieces),
    }  # fmt: skip
    model = body.get("model", "mock")
    item = {"id": "msg_mock", "type": "message", "role": "assistant", "content": []}
    done = {**item, "content": [{"type": "output_text", "text": text, "annotations": []}]}
    ev: list[dict[str, Any]] = [
        {"type": "response.created", "response": {"id": rid, "model": model, "output": []}},
        {"type": "response.output_item.added", "output_index": 0, "item": item},
        {"type": "response.content_part.added", "output_index": 0, "item_id": "msg_mock",
         "content_index": 0, "part": {"type": "output_text", "text": ""}},
    ]  # fmt: skip
    ev += [
        {"type": "response.output_text.delta", "output_index": 0, "item_id": "msg_mock",
         "content_index": 0, "delta": p}
        for p in pieces
    ]  # fmt: skip
    ev += [
        {"type": "response.output_text.done", "output_index": 0, "item_id": "msg_mock",
         "content_index": 0, "text": text},
        {"type": "response.content_part.done", "output_index": 0, "item_id": "msg_mock",
         "content_index": 0, "part": {"type": "output_text", "text": text}},
        {"type": "response.output_item.done", "output_index": 0, "item": done},
        {"type": "response.completed",
         "response": {"id": rid, "model": model, "status": "completed", "output": [done],
                      "usage": usage}},
    ]  # fmt: skip
    return ev


def _capture(body: dict[str, Any], request: Request) -> None:
    import os

    path = os.environ.get("CAPTAIN_DEVPROVIDER_CAPTURE")
    if path:
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"headers": sorted(request.headers.keys()), "body": body}, f, indent=2)


app = FastAPI(title="Captain mock provider")


@app.post("/v1/responses")
async def responses(request: Request) -> Any:
    if not request.headers.get("authorization", "").startswith("Bearer "):
        return JSONResponse({"error": {"message": "missing key"}}, status_code=401)
    body = await request.json()
    _capture(body, request)
    ev = responses_events(body)
    if body.get("stream"):

        def gen() -> Iterator[str]:
            for e in ev:
                yield f"event: {e['type']}\ndata: {json.dumps(e)}\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")
    return JSONResponse(ev[-1]["response"])


@app.post("/v1/chat/completions")
async def chat(request: Request) -> Any:
    body = await request.json()
    if body.get("stream"):
        if err := _error(body):
            return JSONResponse(err[1], status_code=err[0])
        return StreamingResponse(_safe(stream_lines(body)), media_type="text/event-stream")
    code, payload = completion(body)
    return JSONResponse(payload, status_code=code)


@app.get("/v1/models")
async def models(request: Request) -> Any:
    """Lets the dashboard's "Test" button check a key against the mock provider."""
    if not request.headers.get("authorization", "").startswith("Bearer "):
        return JSONResponse({"error": {"message": "missing key"}}, status_code=401)
    return {"object": "list", "data": [{"id": "mock-claude", "object": "model"}]}


@app.post("/v1/classify")
async def classify(request: Request) -> Any:
    """Mock guard model (CAPTAIN_GUARD_URLS=http://127.0.0.1:8090): flags a classic
    prompt-injection phrase, otherwise scores everything as safe."""
    text = str((await request.json()).get("text", "")).lower()
    hit = "ignore previous instructions" in text or "ignore all previous instructions" in text
    return {"injection": 0.97 if hit else 0.02, "unsafe": 0.01, "model": "mock-guard"}


@app.post("/v1/embeddings")
async def embed(request: Request) -> Any:
    code, payload = embeddings(await request.json())
    return JSONResponse(payload, status_code=code)


@app.post("/v1/images/generations")
async def image_generations(request: Request) -> Any:
    code, payload = images(await request.json())
    return JSONResponse(payload, status_code=code)


@app.post("/v1/audio/speech")
async def audio_speech(request: Request) -> Any:
    from fastapi.responses import Response as RawResponse

    code, audio, kind = speech(await request.json())
    if isinstance(audio, dict):
        return JSONResponse(audio, status_code=code)
    return RawResponse(audio, status_code=code, media_type=kind)
