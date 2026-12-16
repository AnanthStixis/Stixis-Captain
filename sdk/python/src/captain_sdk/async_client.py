"""Async version of the Captain client, for apps that must not block while they wait.

    from captain_sdk import AsyncCaptainClient

    async with AsyncCaptainClient(api_key="cpt_live_...", base_url="https://...") as captain:
        result = await captain.chat("claude-sonnet", [{"role": "user", "content": "Hello"}])

        stream = await captain.stream("claude-sonnet", messages)   # refusals raise here
        async with stream:
            async for piece in stream:
                print(piece, end="")

It behaves exactly like CaptainClient: same methods, same results, same errors, same rules
(https check, idempotency key on every call, retry only a failed connection). Every rule that
is not network code lives once in client.py and is imported here, so the two cannot drift.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from types import TracebackType
from typing import Any

import httpx

from captain_sdk.client import (
    DEFAULT_URL,
    ChatResult,
    EmbeddingResult,
    GovernanceStatus,
    TokenUsage,
    Usage,
    _auth_headers,
    _budget_usage,
    _chat_body,
    _chat_result,
    _check_base_url,
    _embed_body,
    _embedding_result,
    _governance,
    _parse_json,
    _status_from,
    _usage,
)
from captain_sdk.errors import CaptainError, UnavailableError, from_response


class AsyncChatStream:
    """Text deltas of a streamed answer. Use `async for piece in stream`; afterwards `.text`,
    `.usage` and `.governance` are filled in. Use it as `async with` (or exhaust it) so the
    connection is released."""

    def __init__(self, response: httpx.Response, ctx: Any) -> None:
        self._r, self._ctx = response, ctx
        self.governance = _governance(response.headers)
        self.usage = TokenUsage()
        self.text = ""
        self.finish_reason: str | None = None
        self._closed = False

    async def __aiter__(self) -> AsyncIterator[str]:
        try:
            async for line in self._r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    return
                obj = json.loads(data)
                if "error" in obj:
                    err = obj["error"] if isinstance(obj["error"], dict) else {}
                    raise CaptainError(
                        str(err.get("message", "stream failed")),
                        code=str(err.get("code")) if err.get("code") else None,
                        request_id=self.governance.request_id,
                    )
                if obj.get("usage"):
                    self.usage = _usage(obj["usage"])
                for choice in obj.get("choices") or []:
                    piece = (choice.get("delta") or {}).get("content")
                    if choice.get("finish_reason"):
                        self.finish_reason = choice["finish_reason"]
                    if piece:
                        self.text += piece
                        yield piece
        finally:
            await self.aclose()

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._r.aclose()
        await self._ctx.__aexit__(None, None, None)

    async def __aenter__(self) -> AsyncChatStream:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()


class AsyncCaptainClient:
    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_URL,
        *,
        timeout: float = 120.0,
        connect_retries: int = 2,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("api_key is required")
        base = _check_base_url(base_url)
        self._base, self._key, self._retries = base, api_key, max(connect_retries, 0)
        self._http = http_client or httpx.AsyncClient(timeout=timeout, follow_redirects=False)

    # ---------------------------------------------------------------- plumbing
    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        return _auth_headers(self._key, extra)

    async def _send(self, method: str, path: str, **kw: Any) -> httpx.Response:
        last: Exception | None = None
        for attempt in range(self._retries + 1):
            try:
                return await self._http.request(method, self._base + path, **kw)
            except httpx.ConnectError as e:  # nothing reached Captain: safe to try again
                last = e
                await asyncio.sleep(0.2 * (attempt + 1))
            except httpx.HTTPError as e:
                raise UnavailableError(f"Captain could not be reached: {type(e).__name__}") from e
        raise UnavailableError(f"Captain could not be reached: {type(last).__name__}")

    # --------------------------------------------------------------------- API
    async def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        max_tokens: int | None = None,
        idempotency_key: str | None = None,
        retrieved: list[str] | None = None,
        **params: Any,
    ) -> ChatResult:
        """One governed model call. Raises a CaptainError subclass if Captain refuses it."""
        body = _chat_body(
            model, messages, stream=False, max_tokens=max_tokens, retrieved=retrieved,
            params=params,
        )  # fmt: skip
        r = await self._send(
            "POST",
            "/v1/chat/completions",
            json=body,
            headers=self._headers({"Idempotency-Key": idempotency_key or uuid.uuid4().hex}),
        )
        return _chat_result(_parse_json(r), r, model)

    async def stream(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        max_tokens: int | None = None,
        idempotency_key: str | None = None,
        retrieved: list[str] | None = None,
        **params: Any,
    ) -> AsyncChatStream:
        """A governed streamed call. Refusals are raised here, before the first chunk."""
        body = _chat_body(
            model, messages, stream=True, max_tokens=max_tokens, retrieved=retrieved,
            params=params,
        )  # fmt: skip
        ctx = self._http.stream(
            "POST",
            self._base + "/v1/chat/completions",
            json=body,
            headers=self._headers({"Idempotency-Key": idempotency_key or uuid.uuid4().hex}),
        )
        try:
            r = await ctx.__aenter__()
        except httpx.HTTPError as e:
            raise UnavailableError(f"Captain could not be reached: {type(e).__name__}") from e
        if r.status_code >= 400:
            try:
                await r.aread()
                err = from_response(r.status_code, r.json(), r.headers.get("x-captain-request-id"))
            finally:
                await ctx.__aexit__(None, None, None)
            raise err
        return AsyncChatStream(r, ctx)

    async def embed(
        self,
        model: str,
        input: str | list[str],  # noqa: A002 - the wire field is called "input"
        *,
        dimensions: int | None = None,
        idempotency_key: str | None = None,
    ) -> EmbeddingResult:
        """Embeddings, governed like a chat call. Texts only: token-id inputs are refused."""
        r = await self._send(
            "POST",
            "/v1/embeddings",
            json=_embed_body(model, input, dimensions),
            headers=self._headers({"Idempotency-Key": idempotency_key or uuid.uuid4().hex}),
        )
        return _embedding_result(_parse_json(r), r, model)

    async def models(self) -> list[str]:
        """The model names this key may use."""
        data = _parse_json(await self._send("GET", "/v1/models", headers=self._headers()))
        return [str(m["id"]) for m in data.get("data", [])]

    async def status(self) -> GovernanceStatus:
        r = await self._send("GET", "/v1/governance/status", headers=self._headers())
        return _status_from(_parse_json(r))

    async def usage(self) -> Usage:
        r = await self._send("GET", "/v1/usage", headers=self._headers())
        return _budget_usage(_parse_json(r))

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> AsyncCaptainClient:
        return self

    async def __aexit__(
        self, et: type[BaseException] | None, e: BaseException | None, tb: TracebackType | None
    ) -> None:
        await self.aclose()
