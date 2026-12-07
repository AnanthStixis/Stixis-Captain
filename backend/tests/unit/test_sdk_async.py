"""The async Python SDK (sdk/python) against the real gateway app, in process.

Mirrors test_sdk.py: the async client must give the same answers and the same errors as the
sync one. Each test runs its own event loop with asyncio.run, so no pytest plugin is needed.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Awaitable
from pathlib import Path
from typing import Any, TypeVar

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "sdk" / "python" / "src"))

from captain_sdk import (  # noqa: E402
    AsyncCaptainClient,
    AuthenticationError,
    BudgetExceededError,
    DuplicateRequestError,
    RefusedError,
    UnavailableError,
)

from tests.unit.test_gateway import gateway  # noqa: E402

MSG = [{"role": "user", "content": "hello"}]
T = TypeVar("T")


def run(coro: Awaitable[T]) -> T:
    return asyncio.run(coro)  # type: ignore[arg-type]


def aclient(key: str | None = None, **kw: Any) -> tuple[AsyncCaptainClient, Any]:
    h, tc, hdr = gateway(**kw)
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=tc.app))
    api_key = key or hdr["Authorization"][7:]
    return AsyncCaptainClient(api_key, "http://testserver", http_client=http), h


def test_chat_returns_text_usage_and_what_captain_decided() -> None:
    async def go() -> None:
        c, _ = aclient()
        r = await c.chat("claude-sonnet", MSG, max_tokens=50)
        assert r.text == "Mock reply to: hello" and r.model == "claude-sonnet"
        assert r.usage.total_tokens > 0 and r.finish_reason == "stop"
        assert r.decision == "ALLOW" and r.governance.risk and r.request_id

    run(go())


def test_a_reused_idempotency_key_is_refused() -> None:
    async def go() -> None:
        c, _ = aclient()
        await c.chat("claude-sonnet", MSG, idempotency_key="once-1")
        with pytest.raises(DuplicateRequestError) as e:
            await c.chat("claude-sonnet", MSG, idempotency_key="once-1")
        assert e.value.status == 409 and e.value.code == "IDEMPOTENCY_REPLAY"

    run(go())


def test_refusals_bad_key_and_budget_are_typed() -> None:
    async def go() -> None:
        c, _ = aclient()
        with pytest.raises(RefusedError) as e:
            await c.chat("not-in-registry", MSG)
        assert e.value.status == 403 and e.value.code == "MODEL_NOT_REGISTERED"
        bad, _ = aclient(key="cpt_live_wrong")
        with pytest.raises(AuthenticationError):
            await bad.chat("claude-sonnet", MSG)
        poor, _ = aclient(budget=1)
        with pytest.raises(BudgetExceededError) as b:
            await poor.chat("claude-sonnet", MSG, max_tokens=500)
        assert b.value.status == 429 and b.value.code == "BUDGET_EXHAUSTED"

    run(go())


def test_streaming_collects_text_and_usage_and_refuses_before_the_first_chunk() -> None:
    async def go() -> None:
        c, _ = aclient()
        stream = await c.stream("claude-sonnet", MSG)
        async with stream:
            pieces = [p async for p in stream]
        assert "".join(pieces) == "Mock reply to: hello" == stream.text
        assert stream.usage.total_tokens > 0 and stream.governance.decision == "ALLOW"
        assert stream.finish_reason == "stop"
        await stream.aclose()  # closing twice is harmless
        with pytest.raises(RefusedError):
            await c.stream("not-in-registry", MSG)

    run(go())


def test_models_status_usage_and_embeddings() -> None:
    async def go() -> None:
        c, h = aclient()
        assert "claude-sonnet" in await c.models()
        st = await c.status()
        assert st.principal == "app" and st.risk_tier == "TIER_3"
        h.set_budget("principal:app", 2_000_000)
        await c.chat("claude-sonnet", MSG)
        u = await c.usage()
        (b,) = u.budgets
        assert b.scope == "principal:app" and b.spent > 0 and b.remaining == b.limit - b.spent
        r = await c.embed("claude-sonnet", ["one", "two"], dimensions=4)
        assert len(r.vectors) == 2 and len(r.vectors[0]) == 4 and r.governance.decision == "ALLOW"
        with pytest.raises(RefusedError):
            await c.embed("not-in-registry", "x")

    run(go())


def test_only_a_failed_connection_is_retried() -> None:
    async def go() -> None:
        calls: list[str] = []

        def flaky(req: httpx.Request) -> httpx.Response:
            calls.append(req.url.path)
            if len(calls) < 3:
                raise httpx.ConnectError("refused")
            return httpx.Response(200, json={"data": [{"id": "m1"}]})

        c = AsyncCaptainClient(
            "k",
            "https://captain.example.com",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(flaky)),
            connect_retries=2,
        )
        assert await c.models() == ["m1"] and len(calls) == 3

        calls.clear()

        def slow(req: httpx.Request) -> httpx.Response:
            calls.append("x")
            raise httpx.ReadTimeout("slow")

        c2 = AsyncCaptainClient(
            "k",
            "https://captain.example.com",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(slow)),
        )
        with pytest.raises(UnavailableError):  # may have reached the server: never repeated
            await c2.chat("m", MSG)
        assert calls == ["x"]

    run(go())


def test_the_key_is_never_sent_over_plain_http_to_another_machine() -> None:
    with pytest.raises(ValueError):
        AsyncCaptainClient("k", "http://captain.example.com")
    with pytest.raises(ValueError):
        AsyncCaptainClient("", "https://captain.example.com")
    AsyncCaptainClient("k", "http://127.0.0.1:8000")  # this machine is fine
