"""Captain API Gateway — OpenAI-compatible endpoint for applications and agents.

Apps change only their base URL and key:

    client = OpenAI(base_url="https://captain.example.com/v1", api_key="cpt_live_…")

Per call (all Core operations go through the public Core API):
  authenticate → resolve context → decide (kill switch, registry, guardrails, risk,
  OPA) → apply masking and output cap → estimate + reserve budget → call provider
  (primary, then fallbacks on retryable errors before any output) → check output by
  tier → settle actual cost → evidence.

Errors use the OpenAI error shape with Captain's reason code, so existing SDKs surface
them naturally. Image generation and text-to-speech are governed like chat: their TEXT is
inspected before the provider sees it (ADR-012). Image or audio INPUT (chat parts, image
edits, transcription), realtime and batch are refused explicitly (Captain cannot inspect
them first), so they cannot become a silent bypass.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, TypeVar, cast
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import FastAPI, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from captain.api.limits import DEFAULT_MAX_BODY_BYTES, BodyLimitMiddleware
from captain.api.state import InMemoryStateStore, StateStore
from captain.core.decision_api import (
    AuthenticationError,
    BudgetExceededError,
    ContextUnresolvedError,
    CoreError,
    EvidenceUnavailableError,
    GatewayCoreAPI,
    OutputBlockedError,
)
from captain.core.models import (
    BLOCKED_MESSAGE,
    GUARDRAIL_REASONS,
    ActionType,
    ActualUsage,
    Channel,
    ContentRef,
    ContextHints,
    CostEstimate,
    CoverageClass,
    Credential,
    Decision,
    DecisionType,
    EventType,
    GovernanceRequest,
    PricedUsage,
    ProviderTarget,
    ReasonCode,
    Reservation,
    ResolvedContext,
    TokenUsage,
    UsageEvent,
    UsageOutcome,
)
from captain.integrations.api_gateway.output_schema import matches, output_schema
from captain.integrations.api_gateway.provider import ProviderClient, ProviderError
from captain.integrations.telemetry.base import ActorMap, import_records
from captain.integrations.telemetry.desktop_agent import DesktopReport, records_from_report

# Request fields forwarded to the provider. Anything else is dropped (not silently
# forwarded): new parameters are added deliberately after review.
PASSTHROUGH = {
    "temperature",
    "top_p",
    "stop",
    "presence_penalty",
    "frequency_penalty",
    "seed",
    "response_format",
    "tools",
    "tool_choice",
    "parallel_tool_calls",
    "logit_bias",
    "user",
}
DEFAULT_MAX_OUTPUT = 1024
SCHEMA_MESSAGE = "The model response did not match the requested JSON schema."
log = logging.getLogger("captain.gateway")
if not logging.getLogger().handlers:  # under uvicorn nothing shows our lines, so add a console handler
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(levelname)s:     %(message)s"))
    log.addHandler(_h)
    log.setLevel(logging.INFO)
    log.propagate = False


class GatewayError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"error": {"message": message, "type": "captain_governance", "code": code}},
        status_code=status,
    )


def _status_for(e: CoreError) -> int:
    if isinstance(e, AuthenticationError):
        return 401
    if isinstance(e, ContextUnresolvedError):
        return 403
    if isinstance(e, BudgetExceededError):
        return 429
    if isinstance(e, EvidenceUnavailableError):
        return 503
    return 403


class ChatBody(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str = Field(min_length=1, max_length=200)
    messages: list[dict[str, Any]] = Field(min_length=1, max_length=500)
    stream: bool = False
    max_tokens: int | None = Field(default=None, gt=0)
    max_completion_tokens: int | None = Field(default=None, gt=0)
    n: int = 1
    stream_options: dict[str, Any] | None = None


MAX_EMBEDDING_INPUTS = 256
MAX_EMBEDDING_CHARS = 400_000


BROWSER_HISTORY_CHARS = 2000  # how much of an earlier prompt is kept as context


class BrowserHistoryItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    receipt: str = Field(min_length=20, max_length=800)
    text: str = Field(min_length=1, max_length=BROWSER_HISTORY_CHARS)


class BrowserCheckBody(BaseModel):
    """What the browser extension asks before a prompt is submitted to an AI website."""

    model_config = ConfigDict(extra="forbid")

    site: str = Field(min_length=1, max_length=253, pattern=r"^[A-Za-z0-9.-]+$")  # host only
    text: str = Field(min_length=1, max_length=100_000)
    session_id: str | None = Field(default=None, max_length=100)
    # Earlier prompts of THIS conversation that the extension released, so a short follow-up
    # ("make it shorter") can be read in context. Each one carries the receipt Captain gave
    # when it allowed it; an entry that does not match its receipt is ignored.
    history: list[BrowserHistoryItem] = Field(default_factory=list, max_length=3)


class BrowserUsageBody(BaseModel):
    """The extension tells Captain that an allowed prompt was released to the AI website.
    Only the receipt from the check answer is sent: who, which request, which site and how
    long the text was are all inside it and cannot be changed by the browser."""

    model_config = ConfigDict(extra="forbid")

    receipt: str = Field(min_length=20, max_length=800)


# AI websites the extension watches, mapped to the platform name used in reports.
_PLATFORMS = {
    "chatgpt.com": "chatgpt",
    "chat.openai.com": "chatgpt",
    "claude.ai": "claude",
    "gemini.google.com": "gemini",
    # Microsoft Copilot for work (Entra account; chat lives under /chat of the Microsoft 365
    # app host, which the extension scopes; copilot.cloud.microsoft is Copilot's own host, seen
    # live serving the chat at /home) and the consumer Copilot site. The site decides the
    # name, not the account that is signed in: Captain does not see that.
    "m365.cloud.microsoft": "m365-copilot",
    "copilot.cloud.microsoft": "m365-copilot",
    "copilot.microsoft.com": "copilot",
    # Perplexity: its question box is not in a form, and the extension clicks its Submit button.
    "perplexity.ai": "perplexity",
}
_EARLIER_REPLY = "(reply not captured by the browser extension)"
RECEIPT_TTL_S = 1800  # a usage report must follow its check within 30 minutes


def _platform_of(site: str) -> str:
    host = site.lower()
    for known, name in _PLATFORMS.items():
        if host == known or host.endswith("." + known):
            return name
    return "other"


def _head_hash(text: str) -> str:
    """Fingerprint of the text that was released (first BROWSER_HISTORY_CHARS characters)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _receipt_issue(
    key: bytes, request_id: str, principal_id: str, platform: str, chars: int, head: str = ""
) -> str:
    """A signed, expiring proof that THIS person's check of THIS request was allowed.
    `head` is the released text's start; only its fingerprint goes into the receipt, so the
    receipt can later vouch that an earlier prompt really was allowed, without carrying it."""
    payload = {"r": request_id, "p": principal_id, "s": platform, "c": chars,
               "e": int(time.time()) + RECEIPT_TTL_S}  # fmt: skip
    if head:
        payload["h"] = _head_hash(head)
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(key, body, hashlib.sha256).hexdigest()
    return f"{body.decode().rstrip('=')}.{sig}"


def _receipt_open(key: bytes, receipt: str, principal_id: str) -> dict[str, Any] | None:
    """The receipt's contents, or None if it is forged, expired or someone else's."""
    try:
        body, sig = receipt.rsplit(".", 1)
        padded = body + "=" * (-len(body) % 4)
        good = hmac.new(key, padded.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, good):
            return None
        data = json.loads(base64.urlsafe_b64decode(padded))
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("p") != principal_id:
        return None
    if int(data.get("e", 0)) < time.time():
        return None
    return data


def _verified_history(
    key: bytes, items: list[BrowserHistoryItem], principal_id: str, platform: str
) -> list[str]:
    """The earlier prompts whose receipt really vouches for them: signed by Captain, issued
    to THIS person, for THIS platform, not expired, and for exactly this text. Anything else
    is ignored (never trusted, never an error), so invented or borrowed history cannot make a
    prompt look like part of a work conversation. Each earlier request counts once."""
    seen: set[str] = set()
    out: list[str] = []
    for it in items:
        r = _receipt_open(key, it.receipt, principal_id)
        if r is None or r.get("s") != platform or r.get("h") != _head_hash(it.text):
            continue
        if str(r.get("r")) in seen:
            continue
        seen.add(str(r.get("r")))
        out.append(it.text)
    return out


IDE_REPORTS_PER_DAY = 20  # per person: an editor sends one a day, another after a change
IdeProblem = Literal[
    "plain_http", "project_mismatch", "application_mismatch", "environment_mismatch"
]


class IdeReport(BaseModel):
    """Once a day from the Captain editor extension: its version, the editor's version and
    setup problems only the editor can see. Closed format, metadata only: never folder
    names, file paths, settings values or the key."""

    model_config = ConfigDict(extra="forbid")

    extension_version: str = Field(min_length=1, max_length=20, pattern=r"^[0-9A-Za-z.+-]+$")
    editor: Literal["vscode", "vscode-insiders", "cursor", "windsurf", "vscodium", "other"]
    editor_version: str = Field(min_length=1, max_length=40, pattern=r"^[0-9A-Za-z.+-]+$")
    device: str = Field(pattern="^[0-9a-f]{16,64}$")  # a hash of the editor's machine id
    problems: list[IdeProblem] = Field(default_factory=list, max_length=4)


MAX_IMAGES = 4
MAX_IMAGE_PROMPT_CHARS = 32_000
MAX_SPEECH_CHARS = 4_096


class ImagesBody(BaseModel):
    """POST /v1/images/generations (ADR-012). Unknown fields are refused: one could carry
    an image or text Captain did not inspect. Streaming partial images is not offered."""

    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1, max_length=MAX_IMAGE_PROMPT_CHARS)
    n: int = Field(default=1, ge=1, le=MAX_IMAGES)
    size: str | None = Field(default=None, max_length=20, pattern=r"^[a-z0-9]+$")
    quality: str | None = Field(default=None, max_length=20, pattern=r"^[a-z]+$")
    style: str | None = Field(default=None, max_length=20, pattern=r"^[a-z]+$")
    background: str | None = Field(default=None, max_length=20, pattern=r"^[a-z]+$")
    output_format: str | None = Field(default=None, max_length=10, pattern=r"^[a-z]+$")
    output_compression: int | None = Field(default=None, ge=0, le=100)
    moderation: str | None = Field(default=None, max_length=10, pattern=r"^[a-z]+$")
    response_format: Literal["url", "b64_json"] | None = None
    user: str | None = Field(default=None, max_length=200)


class SpeechBody(BaseModel):
    """POST /v1/audio/speech (ADR-012): the text to speak and the optional voice
    instructions are both inspected."""

    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1, max_length=200)
    input: str = Field(min_length=1, max_length=MAX_SPEECH_CHARS)
    voice: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    instructions: str | None = Field(default=None, max_length=MAX_SPEECH_CHARS)
    response_format: Literal["mp3", "opus", "aac", "flac", "wav", "pcm"] | None = None
    speed: float | None = Field(default=None, ge=0.25, le=4.0)
    stream_format: Literal["audio"] | None = None  # "sse" (events) is not offered


class EmbeddingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1, max_length=200)
    input: str | list[str]
    encoding_format: str | None = Field(default=None, pattern="^(float|base64)$")
    dimensions: int | None = Field(default=None, gt=0, le=8192)
    user: str | None = Field(default=None, max_length=200)


def _texts(messages: list[dict[str, Any]]) -> list[tuple[int, int | None, str, bool]]:
    """(message index, part index or None, text, trusted). Tool results are untrusted
    (indirect prompt injection); non-text parts are refused."""
    out: list[tuple[int, int | None, str, bool]] = []
    for i, m in enumerate(messages):
        trusted = m.get("role") != "tool"
        c = m.get("content")
        if c is None:
            continue
        if isinstance(c, str):
            out.append((i, None, c, trusted))
        elif isinstance(c, list):
            for j, part in enumerate(c):
                if not isinstance(part, dict) or part.get("type") != "text":
                    raise GatewayError(
                        400,
                        "UNSUPPORTED_CONTENT",
                        "Only text content is governed today; image/audio parts are refused.",
                    )
                out.append((i, j, str(part.get("text", "")), trusted))
        else:
            raise GatewayError(400, "INVALID_REQUEST", "message content must be text")
    return out


_ROLES = {
    "system": "system",
    "developer": "system",
    "user": "user",
    "assistant": "assistant",
    "tool": "tool",
    "function": "tool",
}


def _apply_redaction(
    messages: list[dict[str, Any]], spots: list[tuple[int, int | None, str, bool]], d: Decision
) -> list[dict[str, Any]]:
    if not d.redacted_contents:
        return messages
    out = [dict(m) for m in messages]
    for (i, j, _, _), ref in zip(spots, d.redacted_contents, strict=True):
        if j is None:
            out[i]["content"] = ref.text
        else:
            parts = [dict(p) for p in out[i]["content"]]
            parts[j]["text"] = ref.text
            out[i]["content"] = parts
    return out


@dataclass(frozen=True)
class Prepared:
    d: Decision
    res: Reservation
    targets: list[ProviderTarget]
    payload: dict[str, Any]
    in_chars: int


class Refusal(Exception):
    """The Core refused the call (policy, budget, approval needed)."""

    def __init__(self, status: int, code: str, message: str, decision: Decision) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.decision = status, code, message, decision


def create_gateway_app(
    core: GatewayCoreAPI,
    provider: ProviderClient,
    state: StateStore | None = None,
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
    captain_hosts: tuple[str, ...] = (),
    desktop_actors: Mapping[str, str] | None = None,
    receipt_key: bytes | None = None,
    mcp_url: str | None = None,
) -> FastAPI:
    """`state` holds idempotency markers (content-free); use PgStateStore with several
    gateway replicas. `receipt_key` signs browser usage receipts; replicas must share it
    (without one, a random per-process key is used, which is only right for one process).
    `mcp_url` is where this install serves agent tools (MCP); the editor extension uses it
    to set up a folder's tool server."""
    idem = state or InMemoryStateStore(ttl_s=24 * 3600)
    rkey = receipt_key or secrets.token_bytes(32)
    app = FastAPI(title="Captain API Gateway", version="1", docs_url=None, redoc_url=None)
    app.add_middleware(BodyLimitMiddleware, max_bytes=max_body_bytes)

    @app.exception_handler(GatewayError)
    async def gw_error(_: Request, e: GatewayError) -> JSONResponse:
        return _error(e.status, e.code, e.message)

    @app.exception_handler(CoreError)
    async def core_error(_: Request, e: CoreError) -> JSONResponse:
        return _error(_status_for(e), e.reason_code.value, str(e))

    def caller(authorization: str | None, client_ip: str | None) -> ResolvedContext:
        if not authorization or not authorization.startswith("Bearer "):
            raise AuthenticationError("missing bearer credential")
        token = authorization[7:].strip()
        kind = "virtual_key" if token.startswith("cpt_") else "workload_oidc"
        return core.resolve(Credential(kind=kind, secret=token), ContextHints(client_ip=client_ip))

    def prepare(
        ctx: ResolvedContext,
        *,
        model: str,
        messages: list[dict[str, Any]],
        max_tokens: int | None,
        stream: bool,
        passthrough: dict[str, Any],
        idempotency_key: str | None,
        channel: Channel,
        documents: bool = False,
        estimate: Callable[[Decision, int], CostEstimate] | None = None,
    ) -> Prepared:
        """Everything before the provider call, shared by every wire format: inspect,
        claim idempotency, decide, mask, bound output, reserve budget, route. `estimate`
        replaces the token estimate for calls priced another way (images, speech)."""
        spots = _texts(messages)
        last_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=-1)
        req = GovernanceRequest(
            trace_id=f"gw-{uuid4().hex[:12]}",
            context=ctx,
            channel=channel,
            action=ActionType.MODEL_CALL,
            model=model,
            contents=tuple(
                ContentRef(
                    text=t,
                    # Indexed documents are untrusted: they can carry an injection later.
                    trusted=tr and not documents,
                    # Text being indexed is not a request someone typed (personal use).
                    role="system" if documents else _ROLES.get(str(messages[i].get("role"))),
                    is_prompt=(i == last_user),
                )
                for i, _, t, tr in spots
            ),
            max_output_tokens=max_tokens,
            streaming=stream,
        )
        if idempotency_key:
            # Claim the key BEFORE any provider call, so retries and concurrent duplicates
            # are never charged twice. Only a marker is stored: never the response content.
            key = hashlib.sha256(f"{ctx.principal.id}|{idempotency_key}".encode()).hexdigest()
            if not idem.claim(
                "idempotency", key, ctx.principal.id, {"request_id": str(req.request_id)}
            ):
                prior = idem.get("idempotency", key, ctx.principal.id) or {}
                raise GatewayError(
                    409,
                    "IDEMPOTENCY_REPLAY",
                    f"Idempotency-Key already used (request {prior.get('request_id', 'unknown')}); "
                    "the original call was not repeated.",
                )
        d = core.decide(req)
        if not d.permits_execution:
            code = (
                429
                if d.reason_code in (ReasonCode.BUDGET_EXHAUSTED, ReasonCode.RATE_LIMITED)
                else 403
            )
            if d.decision is DecisionType.REQUIRE_APPROVAL:
                d_msg = "This model call requires human approval, which the gateway does not hold."
            elif d.reason_code in GUARDRAIL_REASONS:
                d_msg = BLOCKED_MESSAGE
            else:
                d_msg = d.explanation
            raise Refusal(code, d.reason_code.value, d_msg, d)

        final = _apply_redaction(messages, spots, d)
        requested = max_tokens or DEFAULT_MAX_OUTPUT
        cap = d.limits.max_output_tokens
        max_out = min(requested, cap) if cap else requested
        in_chars = sum(len(t) for _, _, t, _ in spots)
        res = core.reserve(
            d, estimate(d, in_chars) if estimate else core.estimate_cost(d, in_chars, max_out)
        )
        try:
            targets = core.route(d)
        except CoreError:
            core.release(res)
            raise
        return Prepared(
            d, res, targets, {**passthrough, "messages": final, "max_tokens": max_out}, in_chars
        )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/v1/models")
    def models(authorization: Annotated[str | None, Header()] = None) -> dict[str, Any]:
        ctx = caller(authorization, None)
        return {
            "object": "list",
            "data": [
                {"id": m, "object": "model", "owned_by": "captain"}
                for m in sorted(ctx.register_entry.allowed_models)
            ],
        }

    @app.get("/v1/governance/status")
    def status(authorization: Annotated[str | None, Header()] = None) -> dict[str, Any]:
        ctx = caller(authorization, None)
        e = ctx.register_entry
        return {
            "principal": ctx.principal.id,
            "register_id": e.id,
            "system": e.name,
            "risk_tier": e.risk_tier.value,
            "autonomy": e.autonomy.value,
            "project": ctx.project_id,
            "application": ctx.application_id,
            "environment": ctx.environment.value,
            "allowed_models": sorted(e.allowed_models),
            # Emergency stops that refuse some or all of this caller's calls (the editor
            # extension warns about them), and where this install serves agent tools.
            "stops": [s.model_dump(mode="json") for s in core.stops(ctx)],
            "mcp_url": mcp_url,
        }

    @app.get("/v1/usage")
    def usage(authorization: Annotated[str | None, Header()] = None) -> dict[str, Any]:
        """How much of the caller's budgets is used this period. Money is in micro-units
        (1 USD = 1,000,000). Budgets that belong to the caller (principal, key, application,
        project) are listed; broader ones (organisation, cost centre, team) are not named,
        but they still count toward `tightest`: the least headroom across every budget."""
        ctx = caller(authorization, None)
        rows = core.usage(ctx)
        own = ("principal:", "key:", "app:", "project:", "model:")
        tightest = min(rows, key=lambda r: r.remaining, default=None)
        return {
            "object": "usage",
            "principal": ctx.principal.id,
            "currency": "USD",
            "unit": "micro-units (1 USD = 1000000)",
            "budgets": [
                {
                    "scope": r.scope,
                    "period": r.period.lower(),
                    "limit": r.limit,
                    "spent": r.spent,
                    "reserved": r.reserved,
                    "remaining": r.remaining,
                    "percent_used": round(100 * r.spent / r.limit, 1) if r.limit else None,
                }
                for r in rows
                if r.scope.startswith(own)
            ],
            "tightest": (
                {"kind": tightest.scope.split(":", 1)[0], "remaining": tightest.remaining}
                if tightest
                else None
            ),
        }

    @app.get("/v1/ide/continue")
    def ide_continue(
        request: Request, authorization: Annotated[str | None, Header()] = None
    ) -> Response:
        """A Continue `config.yaml` that sends this developer's chat through Captain, with
        the models their AI Register entry allows. The key is NOT filled in: the developer
        pastes their own, so it never travels through a config file Captain generated.
        Coverage: GOVERNED for chat/edit/apply made through these entries."""
        ctx = caller(authorization, None)
        base = str(request.base_url).rstrip("/") + "/v1"
        models = "\n".join(
            f"  - name: {m}\n    provider: openai\n    model: {m}\n    apiBase: {base}\n"
            "    apiKey: PASTE_YOUR_CAPTAIN_KEY_HERE\n    roles: [chat, edit, apply]"
            for m in sorted(ctx.register_entry.allowed_models)
        )
        body = f"name: Captain\nversion: 1.0.0\nschema: v1\nmodels:\n{models}\n"
        return Response(body, media_type="text/yaml")

    def anthropic_caller(
        authorization: str | None, x_api_key: str | None, client_ip: str | None
    ) -> ResolvedContext:
        # Anthropic SDKs send x-api-key; Claude Code sends Authorization: Bearer when a
        # gateway token is configured.
        return caller(authorization or (f"Bearer {x_api_key}" if x_api_key else None), client_ip)

    def anthropic_error(status: int, message: str, d: Decision | None = None) -> JSONResponse:
        from captain.integrations.api_gateway import messages as M

        rid = f"req_{d.request_id.hex[:24]}" if d else None
        resp = JSONResponse(M.error_body(M.error_type(status), message, rid), status_code=status)
        return _with_headers(resp, d) if d else resp

    @app.post("/v1/messages", response_model=None)
    async def messages(
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
        x_api_key: Annotated[str | None, Header()] = None,
        x_forwarded_for: Annotated[str | None, Header()] = None,
    ) -> JSONResponse | StreamingResponse:
        from starlette.concurrency import run_in_threadpool

        try:
            raw = await request.json()
        except ValueError:
            return anthropic_error(400, "request body must be valid JSON")
        return await run_in_threadpool(
            handle_messages,
            raw,
            authorization,
            x_api_key,
            (x_forwarded_for or "").split(",")[0].strip() or None,
        )

    def handle_messages(
        raw: Any, authorization: str | None, x_api_key: str | None, ip: str | None
    ) -> JSONResponse | StreamingResponse:
        from captain.integrations.api_gateway import messages as M

        t0 = time.monotonic()
        try:
            ctx = anthropic_caller(authorization, x_api_key, ip)
            if not isinstance(raw, dict):
                raise M.MessagesError("request body must be a JSON object")
            tr = M.to_openai(raw)
            pr = prepare(
                ctx,
                model=tr.model,
                messages=tr.messages,
                max_tokens=tr.max_tokens,
                stream=tr.stream,
                passthrough=tr.passthrough,
                idempotency_key=None,
                channel=Channel.IDE,
            )
        except M.MessagesError as e:
            return anthropic_error(e.status, e.message)
        except Refusal as r:
            return anthropic_error(r.status, r.message, r.decision)
        except GatewayError as e:
            return anthropic_error(e.status, e.message)
        except CoreError as e:
            return anthropic_error(_status_for(e), str(e))
        if tr.stream:
            gen = _stream_translated(
                core,
                provider,
                pr.d,
                pr.res,
                pr.targets,
                pr.payload,
                pr.in_chars,
                t0,
                M.StreamTranslator(tr.model, "msg_" + pr.d.request_id.hex[:24], pr.in_chars // 4),
            )
            return _with_headers(StreamingResponse(gen, media_type="text/event-stream"), pr.d)
        try:
            data, text, tokens = _complete_data(
                core, provider, pr.d, pr.res, pr.targets, pr.payload, pr.in_chars, t0
            )
            msg = M.to_message(
                data, tr.model, "msg_" + pr.d.request_id.hex[:24], text, pr.in_chars,
                usage=M.wire_usage(tokens),
            )  # fmt: skip
        except GatewayError as e:
            return anthropic_error(e.status, e.message, pr.d)
        except M.MessagesError as e:
            return anthropic_error(e.status, e.message, pr.d)
        return _with_headers(JSONResponse(msg), pr.d)

    @app.post("/v1/messages/count_tokens")
    async def count_tokens(
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
        x_api_key: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        """Approximate (4 characters per token) and not governed: no model is called."""
        from captain.integrations.api_gateway import messages as M

        try:
            anthropic_caller(authorization, x_api_key, None)
            raw = await request.json()
            tr = M.to_openai({**raw, "max_tokens": 1})
        except M.MessagesError as e:
            return anthropic_error(e.status, e.message)
        except CoreError as e:
            return anthropic_error(_status_for(e), str(e))
        chars = sum(len(str(m.get("content") or "")) for m in tr.messages)
        chars += len(json.dumps(tr.passthrough.get("tools", [])))
        return JSONResponse({"input_tokens": chars // 4})

    def responses_error(
        status: int, message: str, code: str | None = None, d: Decision | None = None
    ) -> JSONResponse:
        from captain.integrations.api_gateway import responses as RS

        body = {
            "error": {
                "message": message,
                "type": RS.error_type(status),
                "param": None,
                "code": code or RS.error_type(status),
            }
        }
        resp = JSONResponse(body, status_code=status)
        return _with_headers(resp, d) if d else resp

    @app.post("/v1/responses", response_model=None)
    async def responses(
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
        x_api_key: Annotated[str | None, Header()] = None,
        x_forwarded_for: Annotated[str | None, Header()] = None,
    ) -> JSONResponse | StreamingResponse:
        from starlette.concurrency import run_in_threadpool

        try:
            raw = await request.json()
        except ValueError:
            return responses_error(400, "request body must be valid JSON")
        return await run_in_threadpool(
            handle_responses,
            raw,
            authorization,
            x_api_key,
            (x_forwarded_for or "").split(",")[0].strip() or None,
        )

    def handle_responses(
        raw: Any, authorization: str | None, x_api_key: str | None, ip: str | None
    ) -> JSONResponse | StreamingResponse:
        from captain.integrations.api_gateway import responses as RS
        from captain.integrations.api_gateway.messages import wire_usage

        t0 = time.monotonic()
        try:
            ctx = anthropic_caller(authorization, x_api_key, ip)
            if not isinstance(raw, dict):
                raise RS.ResponsesError("request body must be a JSON object")
            tr, echo_tools, echo_choice = RS.to_openai(raw)
            pr = prepare(
                ctx,
                model=tr.model,
                messages=tr.messages,
                max_tokens=tr.max_tokens,
                stream=tr.stream,
                passthrough=tr.passthrough,
                idempotency_key=None,
                channel=Channel.IDE,
            )
        except RS.ResponsesError as e:
            return responses_error(e.status, e.message, e.code)
        except Refusal as r:
            return responses_error(r.status, r.message, r.code, r.decision)
        except GatewayError as e:
            return responses_error(e.status, e.message, e.code)
        except CoreError as e:
            return responses_error(_status_for(e), str(e), e.reason_code.value)
        rid = "resp_" + pr.d.request_id.hex[:24]
        if tr.stream:
            gen = _stream_translated(
                core,
                provider,
                pr.d,
                pr.res,
                pr.targets,
                pr.payload,
                pr.in_chars,
                t0,
                RS.StreamTranslator(tr.model, rid, echo_tools, echo_choice, pr.in_chars // 4),
            )
            return _with_headers(StreamingResponse(gen, media_type="text/event-stream"), pr.d)
        try:
            data, text, tokens = _complete_data(
                core, provider, pr.d, pr.res, pr.targets, pr.payload, pr.in_chars, t0
            )
        except GatewayError as e:
            return responses_error(e.status, e.message, e.code, pr.d)
        out = RS.to_response(
            data, tr.model, rid, text, pr.in_chars, echo_tools, echo_choice,
            usage=wire_usage(tokens),
        )  # fmt: skip
        return _with_headers(JSONResponse(out), pr.d)

    @app.post("/v1/chat/completions", response_model=None)
    def chat(
        body: ChatBody,
        authorization: Annotated[str | None, Header()] = None,
        x_forwarded_for: Annotated[str | None, Header()] = None,
        idempotency_key: Annotated[str | None, Header(max_length=200)] = None,
    ) -> JSONResponse | StreamingResponse:
        t0 = time.monotonic()
        if body.n != 1:
            raise GatewayError(
                400, "INVALID_REQUEST", "n > 1 is not supported (cost cannot be bounded)"
            )
        ctx = caller(authorization, (x_forwarded_for or "").split(",")[0].strip() or None)
        try:  # before the call is charged
            schema = output_schema((body.model_extra or {}).get("response_format"))
        except ValueError as e:
            raise GatewayError(400, "INVALID_REQUEST", str(e)) from e
        try:
            pr = prepare(
                ctx,
                model=body.model,
                messages=body.messages,
                max_tokens=body.max_completion_tokens or body.max_tokens,
                stream=body.stream,
                passthrough={k: v for k, v in (body.model_extra or {}).items() if k in PASSTHROUGH},
                idempotency_key=idempotency_key,
                channel=Channel.API,
            )
        except Refusal as r:
            return _with_headers(_error(r.status, r.code, r.message), r.decision)
        if body.stream:
            want_usage = bool((body.stream_options or {}).get("include_usage"))
            gen = _stream(
                core,
                provider,
                pr.d,
                pr.res,
                pr.targets,
                pr.payload,
                pr.in_chars,
                want_usage,
                body.model,
                t0,
                schema,
            )
            return _with_headers(StreamingResponse(gen, media_type="text/event-stream"), pr.d)
        return _with_headers(
            _complete(
                core,
                provider,
                pr.d,
                pr.res,
                pr.targets,
                pr.payload,
                pr.in_chars,
                body.model,
                t0,
                schema,
            ),
            pr.d,
        )

    def check_texts(texts: list[Any]) -> None:
        if (
            not texts
            or len(texts) > MAX_EMBEDDING_INPUTS
            or any(not isinstance(t, str) for t in texts)
        ):
            raise GatewayError(
                400, "INVALID_REQUEST", f"input must be 1 to {MAX_EMBEDDING_INPUTS} text strings"
            )
        if sum(len(t) for t in texts) > MAX_EMBEDDING_CHARS:
            raise GatewayError(400, "INVALID_REQUEST", "input is too large")
        if getattr(provider, "embed", None) is None:
            raise GatewayError(501, "NOT_IMPLEMENTED", "this gateway's provider cannot embed")

    def run_embeddings(
        ctx: ResolvedContext,
        model: str,
        texts: list[str],
        dimensions: int | None,
        encoding_format: str | None,
        idempotency_key: str | None,
        t0: float,
    ) -> tuple[dict[str, Any], Decision]:
        """The one governed embeddings path every wire format uses: inspect and mask the TEXT
        before the provider sees it, reserve and settle on input tokens, record the call.
        Raises Refusal (policy/budget) or GatewayError (provider)."""
        embed = provider.embed  # type: ignore[attr-defined]  # check_texts ensured it exists
        pr = prepare(
            ctx,
            model=model,
            messages=[{"role": "user", "content": t} for t in texts],
            max_tokens=1,
            stream=False,
            passthrough={},
            idempotency_key=idempotency_key,
            channel=Channel.API,
            documents=True,
        )
        payload: dict[str, Any] = {"input": [str(m["content"]) for m in pr.payload["messages"]]}
        if encoding_format:
            payload["encoding_format"] = encoding_format
        if dimensions:
            payload["dimensions"] = dimensions
        last: ProviderError | None = None
        for target in pr.targets:
            try:
                data = embed(target, payload)
            except ProviderError as e:
                last = e
                if e.retryable:
                    continue
                break
            _settle(  # an embedding has input tokens only; none are invented for output
                core, provider, pr.res, target, data.get("usage"), pr.in_chars, 0, t0,
                output_expected=False,
            )  # fmt: skip
            data["model"] = model
            return data, pr.d
        core.release(pr.res, ReasonCode.PROVIDER_ERROR.value)
        raise GatewayError(
            502,
            ReasonCode.PROVIDER_ERROR.value,
            f"All provider routes failed ({last.status if last else 'n/a'}).",
        )

    @app.post("/v1/embeddings", response_model=None)
    def embeddings(
        body: EmbeddingsBody,
        authorization: Annotated[str | None, Header()] = None,
        x_forwarded_for: Annotated[str | None, Header()] = None,
        idempotency_key: Annotated[str | None, Header(max_length=200)] = None,
    ) -> JSONResponse:
        """Embeddings go through the same governance as a chat call: the TEXT being embedded
        is inspected (and masked if the policy says so) BEFORE it reaches the provider, the
        budget is reserved and settled on input tokens, and the call is recorded. Token-id
        inputs are refused: they cannot be inspected."""
        t0 = time.monotonic()
        texts = [body.input] if isinstance(body.input, str) else list(body.input)
        check_texts(texts)
        ctx = caller(authorization, (x_forwarded_for or "").split(",")[0].strip() or None)
        try:
            data, d = run_embeddings(
                ctx, body.model, texts, body.dimensions, body.encoding_format, idempotency_key, t0
            )
        except Refusal as r:
            return _with_headers(_error(r.status, r.code, r.message), r.decision)
        return _with_headers(JSONResponse(data), d)

    # ------------------------------------------------------------ media (ADR-012)
    def run_media(
        ctx: ResolvedContext,
        kind: str,
        model: str,
        texts: list[tuple[str, str]],
        units: int,
        idempotency_key: str | None,
        call: Callable[[ProviderTarget, list[str]], Any],
        count: Callable[[Any], int],
        usage_of: Callable[[Any], dict[str, Any] | None],
        t0: float,
    ) -> tuple[Any, Decision]:
        """The governed path for images and speech: inspect and mask the TEXT (the prompt,
        the words to speak, voice instructions) before the provider sees it, reserve the
        most the call can cost, try each route, then settle on what came back."""
        pr = prepare(
            ctx,
            model=model,
            messages=[{"role": role, "content": text} for role, text in texts],
            max_tokens=None,
            stream=False,
            passthrough={},
            idempotency_key=idempotency_key,
            channel=Channel.API,
            estimate=lambda d, chars: core.estimate_media_cost(d, kind, units, chars),
        )
        masked = [str(m["content"]) for m in pr.payload["messages"]]
        last: ProviderError | None = None
        for target in pr.targets:
            try:
                out = call(target, masked)
            except ProviderError as e:
                last = e
                if e.retryable:
                    continue
                break
            p = core.price_media(target, kind, count(out), pr.in_chars, usage_of(out))
            core.settle(
                pr.res,
                ActualUsage(
                    usage=p.usage,
                    source=p.source,
                    cost=p.cost,
                    price_version=p.price_version,
                    latency_ms=int((time.monotonic() - t0) * 1000),
                    provider=target.provider_id,
                ),
            )
            return out, pr.d
        core.release(pr.res)
        raise GatewayError(
            502,
            ReasonCode.PROVIDER_ERROR.value,
            f"All provider routes failed ({last.status if last else 'n/a'}).",
        )

    def media_method(name: str) -> Callable[..., Any]:
        fn = getattr(provider, name, None)
        if fn is None:
            raise GatewayError(501, "NOT_IMPLEMENTED", f"this gateway's provider has no {name}")
        return cast(Callable[..., Any], fn)

    @app.post("/v1/images/generations", response_model=None)
    def image_generations(
        body: ImagesBody,
        authorization: Annotated[str | None, Header()] = None,
        x_forwarded_for: Annotated[str | None, Header()] = None,
        idempotency_key: Annotated[str | None, Header(max_length=200)] = None,
    ) -> JSONResponse:
        """Image generation, governed like chat (ADR-012): the prompt is inspected and
        masked before the provider sees it; the model must be allowed for the AI system;
        the budget is reserved for every requested image and settled on the images
        returned (per image, or per token when the provider reports tokens). The images
        themselves are not inspected."""
        t0 = time.monotonic()
        images = media_method("images")
        ctx = caller(authorization, (x_forwarded_for or "").split(",")[0].strip() or None)
        extra = body.model_dump(exclude_none=True, exclude={"model", "prompt"})
        try:
            data, d = run_media(
                ctx, "image", body.model, [("user", body.prompt)], body.n, idempotency_key,
                lambda target, texts: images(target, {**extra, "prompt": texts[0]}),
                lambda out: len(out.get("data") or []),
                lambda out: out.get("usage") if isinstance(out.get("usage"), dict) else None,
                t0,
            )  # fmt: skip
        except Refusal as r:
            return _with_headers(_error(r.status, r.code, r.message), r.decision)
        return _with_headers(JSONResponse(data), d)

    @app.post("/v1/audio/speech", response_model=None)
    def audio_speech(
        body: SpeechBody,
        authorization: Annotated[str | None, Header()] = None,
        x_forwarded_for: Annotated[str | None, Header()] = None,
        idempotency_key: Annotated[str | None, Header(max_length=200)] = None,
    ) -> Response:
        """Text to speech, governed like chat (ADR-012): the text and the voice
        instructions are inspected before the provider sees them. Masked personal data is
        spoken as its placeholder: audio cannot be unmasked afterwards. Priced per 1M
        characters."""
        t0 = time.monotonic()
        speech = media_method("speech")
        ctx = caller(authorization, (x_forwarded_for or "").split(",")[0].strip() or None)
        texts = [("user", body.input)]
        if body.instructions:
            texts.append(("system", body.instructions))
        extra = body.model_dump(exclude_none=True, exclude={"model", "input", "instructions"})

        def call(target: ProviderTarget, masked: list[str]) -> tuple[bytes, str]:
            payload = {**extra, "input": masked[0]}
            if len(masked) > 1:
                payload["instructions"] = masked[1]
            return cast(tuple[bytes, str], speech(target, payload))

        try:
            (audio, kind), d = run_media(
                ctx, "speech", body.model, texts, 1, idempotency_key, call,
                lambda out: 1, lambda out: None, t0,
            )  # fmt: skip
        except Refusal as r:
            return _with_headers(_error(r.status, r.code, r.message), r.decision)
        return _with_headers(Response(content=audio, media_type=kind), d)

    @app.post("/v1/audio/transcriptions", response_model=None)
    @app.post("/v1/audio/translations", response_model=None)
    @app.post("/v1/images/edits", response_model=None)
    @app.post("/v1/images/variations", response_model=None)
    def media_input_not_offered() -> JSONResponse:
        """Calls whose INPUT is audio or an image: Captain cannot inspect that input before
        it reaches the provider, so they are refused rather than passed through unchecked."""
        return _error(
            501,
            "NOT_SUPPORTED",
            "Captain does not offer this: it cannot inspect audio or image input before it "
            "reaches the provider. Image generation and text to speech are available.",
        )

    def gemini_error(status: int, message: str, d: Decision | None = None) -> JSONResponse:
        from captain.integrations.api_gateway import gemini as G

        resp = JSONResponse(G.error_body(status, message), status_code=status)
        return _with_headers(resp, d) if d else resp

    @app.post("/v1beta/models/{model_action:path}", response_model=None)
    @app.post("/v1/models/{model_action:path}", response_model=None)  # SDK default version
    async def gemini(
        model_action: str,
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
        x_goog_api_key: Annotated[str | None, Header()] = None,
        x_forwarded_for: Annotated[str | None, Header()] = None,
    ) -> JSONResponse | StreamingResponse:
        """Google Gemini native API (`generateContent`, `streamGenerateContent?alt=sse`).
        The key goes in the `x-goog-api-key` header (or Authorization: Bearer), never the
        `?key=` query string, so it does not end up in access logs."""
        from starlette.concurrency import run_in_threadpool

        try:
            raw = await request.json()
        except ValueError:
            return gemini_error(400, "request body must be valid JSON")
        if x_goog_api_key is None and authorization is None and "key" in request.query_params:
            return gemini_error(
                401, "send the Captain key in the x-goog-api-key header, not the ?key= query string"
            )
        return await run_in_threadpool(
            handle_gemini,
            raw,
            model_action,
            request.query_params.get("alt"),
            authorization or (f"Bearer {x_goog_api_key}" if x_goog_api_key else None),
            (x_forwarded_for or "").split(",")[0].strip() or None,
        )

    def handle_gemini(
        raw: Any, model_action: str, alt: str | None, authorization: str | None, ip: str | None
    ) -> JSONResponse | StreamingResponse:
        from captain.integrations.api_gateway import gemini as G
        from captain.integrations.api_gateway.messages import wire_usage

        t0 = time.monotonic()
        model, _, action = model_action.rpartition(":")
        try:
            ctx = caller(authorization, ip)
            known = (
                "generateContent",
                "streamGenerateContent",
                "embedContent",
                "batchEmbedContents",
                "countTokens",
            )
            if not model or action not in known:
                raise G.GeminiError(f"unsupported method: {model_action!r}", 404)
            if not isinstance(raw, dict):
                raise G.GeminiError("request body must be a JSON object")
            bare = model.removeprefix("models/")
            if action == "countTokens":
                # Approximate and not governed (no model is called); the key is still required.
                return JSONResponse(G.count_tokens(raw, bare))
            if action in ("embedContent", "batchEmbedContents"):
                texts, dims = G.embed_request(raw, action == "embedContent")
                check_texts(texts)
                data, d = run_embeddings(ctx, bare, texts, dims, None, None, t0)
                return _with_headers(
                    JSONResponse(G.embed_response(data, action == "embedContent")), d
                )
            stream = action == "streamGenerateContent"
            if stream and alt != "sse":
                raise G.GeminiError("streaming is supported with ?alt=sse only")
            tr = G.to_openai(raw, model.removeprefix("models/"))
            pr = prepare(
                ctx,
                model=tr.model,
                messages=tr.messages,
                max_tokens=tr.max_tokens,
                stream=stream,
                passthrough=tr.passthrough,
                idempotency_key=None,
                channel=Channel.API,
            )
        except G.GeminiError as e:
            return gemini_error(e.status, e.message)
        except Refusal as r:
            return gemini_error(r.status, r.message, r.decision)
        except GatewayError as e:
            return gemini_error(e.status, e.message)
        except CoreError as e:
            return gemini_error(_status_for(e), str(e))
        rid = "resp_" + pr.d.request_id.hex[:24]
        if stream:
            gen = _stream_translated(
                core, provider, pr.d, pr.res, pr.targets, pr.payload, pr.in_chars, t0,
                G.GeminiStream(tr.model, rid),
            )  # fmt: skip
            return _with_headers(StreamingResponse(gen, media_type="text/event-stream"), pr.d)
        try:
            data, text, tokens = _complete_data(
                core, provider, pr.d, pr.res, pr.targets, pr.payload, pr.in_chars, t0
            )
            body = G.to_response(data, tr.model, rid, text, pr.in_chars, usage=wire_usage(tokens))
        except GatewayError as e:
            return gemini_error(e.status, e.message, pr.d)
        except G.GeminiError as e:
            return gemini_error(e.status, e.message, pr.d)
        return _with_headers(JSONResponse(body), pr.d)

    @app.post("/v1/browser/check", response_model=None)
    def browser_check(
        body: BrowserCheckBody,
        authorization: Annotated[str | None, Header()] = None,
        x_forwarded_for: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        """Pre-submit check for the browser extension: would Captain allow this text to be
        sent to this AI website? The text is inspected (secrets, personal data, injection)
        and the answer is ALLOW, ALLOW_WITH_REDACTION (masked text returned) or BLOCK. The
        decision is recorded on the BROWSER channel; only a refused text is kept (ADR-016).

        Honest limit: this governs what the extension submits through it. It cannot see
        another browser, another profile, a direct API call or a desktop app."""
        ctx = caller(authorization, (x_forwarded_for or "").split(",")[0].strip() or None)
        platform = _platform_of(body.site)
        earlier = _verified_history(rkey, body.history, ctx.principal.id, platform)
        if len(earlier) < len(body.history):
            log.warning(
                "browser check: ignored %d history entries that did not match their receipt "
                "principal=%s", len(body.history) - len(earlier), ctx.principal.id,
            )
        # Earlier prompts go in as earlier user messages, each followed by a stand-in reply:
        # the extension cannot see replies, and Core reads consecutive user messages as ONE
        # message, so the stand-in keeps the earlier prompts apart from the latest one. Only the
        # latest is marked as the person's prompt: it alone is classified and always inspected.
        contents: list[ContentRef] = []
        for t in earlier:
            contents.append(ContentRef(text=t, trusted=True, role="user"))
            contents.append(ContentRef(text=_EARLIER_REPLY, trusted=True, role="assistant"))
        contents.append(ContentRef(text=body.text, trusted=True, role="user", is_prompt=True))
        req = GovernanceRequest(
            trace_id=f"br-{uuid4().hex[:12]}",
            context=ctx,
            channel=Channel.BROWSER,
            action=ActionType.WEB_SUBMIT,
            platform=platform,
            contents=tuple(contents),
        )
        d = core.decide(req)
        pur = d.purpose
        log.info(
            "browser check: site=%s decision=%s reason=%s purpose=%s confidence=%s mode=%s chars=%d principal=%s request=%s",
            body.site,
            d.decision.value,
            d.reason_code.value,
            pur.prompt.label.value if pur else "not_assessed",
            f"{pur.prompt.confidence:.2f}" if pur else "-",
            pur.mode if pur else "-",
            len(body.text),
            ctx.principal.id,
            d.request_id,
        )
        masked: str | None = None
        if d.permits_execution and d.redacted_contents:
            masked = d.redacted_contents[len(contents) - 1].text  # the latest prompt
        allowed = d.permits_execution and d.decision is not DecisionType.REQUIRE_APPROVAL
        message = BLOCKED_MESSAGE if d.reason_code in GUARDRAIL_REASONS else d.explanation
        if d.decision is DecisionType.REQUIRE_APPROVAL:
            message = "This needs human approval, which a web page cannot wait for."
        purpose = d.purpose
        # Proof for the usage report that follows once the extension releases the message.
        # The length counted is the text that will actually be sent (masked text if masked).
        released = masked or body.text
        head = released[:BROWSER_HISTORY_CHARS]
        receipt = (
            _receipt_issue(
                rkey, str(d.request_id), ctx.principal.id, platform, len(released), head
            )
            if allowed
            else None
        )
        resp = JSONResponse(
            {
                "decision": d.decision.value if allowed else "BLOCK",
                "allowed": allowed,
                "reason_code": d.reason_code.value,
                "message": message,
                "masked_text": masked,
                "site": body.site,
                "request_id": str(d.request_id),
                "receipt": receipt,
                # The start of the text that will be released (masked if masked). The
                # extension keeps it as follow-up context and sends it back with the receipt.
                "released_head": head if allowed else None,
                "history_used": len(earlier),
                # Why the purpose check decided as it did: label, confidence, category codes.
                "purpose": {
                    "label": purpose.prompt.label.value,
                    "confidence": purpose.prompt.confidence,
                    "signals": list(purpose.prompt.signals),
                    "classifier": purpose.prompt.version,
                    # "log" = recorded only; "enforce" = binding. would_decide is what
                    # enforcement would have done, so log mode can be measured.
                    "mode": purpose.mode,
                    "would_decide": purpose.would_decide,
                }
                if purpose
                else None,
            }
        )
        return _with_headers(resp, d)

    @app.post("/v1/browser/usage", response_model=None)
    def browser_usage(
        body: BrowserUsageBody,
        authorization: Annotated[str | None, Header()] = None,
        x_forwarded_for: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        """The extension released an allowed prompt: record that it was submitted. Only the
        prompt is counted, with no tokens and no cost. The receipt from /v1/browser/check
        says who sent which request to which platform, so a browser cannot report usage for
        someone else, for a blocked or unknown request, or twice (the first report wins; a
        repeat is acknowledged and ignored)."""
        ctx = caller(authorization, (x_forwarded_for or "").split(",")[0].strip() or None)
        r = _receipt_open(rkey, body.receipt, ctx.principal.id)
        if r is None:
            raise GatewayError(403, ReasonCode.AUTH_INVALID.value, "invalid or expired receipt")
        request_id = str(r["r"])
        if not idem.claim("browser_usage", request_id, ctx.principal.id, {"platform": r["s"]}):
            return JSONResponse({"recorded": False, "duplicate": True})
        try:
            core.record_browser_submission(ctx, UUID(request_id), Channel.BROWSER, str(r["s"]))
        except Exception:
            idem.delete("browser_usage", request_id)  # let the extension retry
            raise
        return JSONResponse({"recorded": True, "duplicate": False})

    @app.post("/v1/desktop/report")
    def desktop_report(
        body: DesktopReport,
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> dict[str, Any]:
        """Daily report from the Windows desktop agent (ADR-006): AI apps installed or
        running, and MCP servers configured to bypass Captain. Observe-only metadata; the
        caller's key must belong to a principal with the `desktop-agent` role."""
        ctx = caller(authorization, None)
        if "desktop-agent" not in ctx.principal.roles:
            raise GatewayError(
                403, ReasonCode.AUTH_INVALID.value, "this key may not send desktop reports"
            )
        hosts = {*captain_hosts, request.url.hostname or ""} - {""}
        records, via_captain = records_from_report(body, hosts)
        result = import_records(core, records, ActorMap(desktop_actors))
        if result.failed:
            raise GatewayError(
                503, ReasonCode.CONTROL_UNAVAILABLE.value, "evidence could not be recorded"
            )
        return {
            "recorded": result.recorded,
            "apps": sum(1 for r in records if r.vendor == "desktop:inventory"),
            "bypass_signals": sum(1 for r in records if r.vendor == "desktop:mcp-config"),
            "via_captain": via_captain,
        }

    @app.post("/v1/ide/report")
    def ide_report(
        body: IdeReport, authorization: Annotated[str | None, Header()] = None
    ) -> dict[str, Any]:
        """The editor extension's daily report about itself (ADR-010): extension and editor
        versions, and setup problems only the editor can see. Recorded as `ide.reported`
        evidence for the key's own person, never as AI use. The same report twice in a day
        is recorded once; at most IDE_REPORTS_PER_DAY different ones per person a day."""
        ctx = caller(authorization, None)
        who = ctx.principal.id
        day = datetime.now(UTC).date().isoformat()
        problems = sorted(set(body.problems))
        facts = [body.device, body.editor, body.editor_version, body.extension_version]
        sig = hashlib.sha256("|".join([who, day, *facts, *problems]).encode()).hexdigest()
        if not idem.claim("ide-report", f"{who}|{sig}", who, {}):
            return {"recorded": False, "reason": "already reported today"}
        slot = next(
            (
                f"{who}|{day}|{n}"
                for n in range(IDE_REPORTS_PER_DAY)
                if idem.claim("ide-report-slot", f"{who}|{day}|{n}", who, {})
            ),
            None,
        )
        if slot is None:
            idem.delete("ide-report", f"{who}|{sig}")
            raise GatewayError(429, ReasonCode.RATE_LIMITED.value, "Too many editor reports today.")
        event = UsageEvent(
            event_id=uuid5(NAMESPACE_URL, f"captain-ide-report|{sig}"),
            trace_id=f"ide-{body.device[:12]}",
            event_type=EventType.IDE_REPORTED,
            channel=Channel.IDE,
            coverage=CoverageClass.GOVERNED,
            principal_id=who,
            register_id=ctx.register_entry.id,
            details={
                "editor": body.editor,
                "editor_version": body.editor_version,
                "extension_version": body.extension_version,
                "device": body.device[:16],
                "problems": ",".join(problems) or None,
            },
        )
        try:
            core.record(event)
        except CoreError:
            # Not recorded: the editor may send it again, and it does not count today.
            idem.delete("ide-report", f"{who}|{sig}")
            idem.delete("ide-report-slot", slot)
            raise
        return {"recorded": True}

    return app


R = TypeVar("R", JSONResponse, StreamingResponse, Response)


def _with_headers(resp: R, d: Decision) -> R:
    resp.headers["X-Captain-Request-Id"] = str(d.request_id)
    resp.headers["X-Captain-Decision"] = d.decision.value
    if d.risk_level:
        resp.headers["X-Captain-Risk"] = d.risk_level.value
    resp.headers["X-Captain-Policy"] = f"{d.policy_bundle}@{d.policy_version}"
    return resp


def _contract(provider: Any) -> str:
    """The response contract a provider client speaks, which picks the usage parser. It is a
    property of the client, not of the provider's name: an Anthropic or Gemini model behind an
    OpenAI-compatible endpoint answers in the OpenAI shape."""
    return str(getattr(provider, "usage_contract", "openai"))


def _reply_chars(message: dict[str, Any]) -> int:
    """Characters the model actually produced in one reply: text plus tool-call arguments."""
    n = len(str(message.get("content") or ""))
    for call in message.get("tool_calls") or []:
        n += len(str((call.get("function") or {}).get("arguments") or ""))
    return n


def _price(
    core: GatewayCoreAPI,
    provider: Any,
    target: ProviderTarget,
    usage: dict[str, Any] | None,
    in_chars: int,
    out_chars: int,
    output_expected: bool = True,
) -> PricedUsage:
    return core.price_usage(
        target, _contract(provider), usage, in_chars, out_chars, output_expected
    )


def _settle_priced(
    core: GatewayCoreAPI,
    res: Reservation,
    target: ProviderTarget,
    p: PricedUsage,
    t0: float,
    ttft_ms: int | None = None,
    error_code: str | None = None,
) -> None:
    core.settle(
        res,
        ActualUsage(
            usage=p.usage,
            source=p.source,
            cost=p.cost,
            price_version=p.price_version,
            latency_ms=int((time.monotonic() - t0) * 1000),
            time_to_first_token_ms=ttft_ms,
            provider=target.provider_id,
            succeeded=error_code is None,
            error_code=error_code,
            cost_basis=p.cost_basis,
            cost_caveats=p.cost_caveats,
        ),
    )


def _settle(
    core: GatewayCoreAPI,
    provider: Any,
    res: Reservation,
    target: ProviderTarget,
    usage: dict[str, Any] | None,
    in_chars: int,
    out_chars: int,
    t0: float,
    ttft_ms: int | None = None,
    error_code: str | None = None,
    output_expected: bool = True,
) -> PricedUsage:
    """The one settlement every governed call ends in, bound or not, inspected or not:
    price the provider's usage (estimating only what it did not report), then settle."""
    p = _price(core, provider, target, usage, in_chars, out_chars, output_expected)
    _settle_priced(core, res, target, p, t0, ttft_ms, error_code)
    return p


def _record_output_block(core: GatewayCoreAPI, d: Decision, entity: str) -> None:
    from captain.core.models import UsageEvent

    core.record(
        UsageEvent(
            request_id=d.request_id,
            trace_id=d.trace_id,
            event_type=EventType.CALL_REFUSED,
            channel=d.channel,
            coverage=CoverageClass.GOVERNED,
            principal_id=d.principal_id,
            register_id=d.register_id,
            decision=DecisionType.BLOCK,
            reason_code=ReasonCode.OUTPUT_BLOCKED,
            model=d.model,
            details={"blocked_entity": entity, "stage": "output"},
        )
    )


def _complete_data(
    core: GatewayCoreAPI,
    provider: ProviderClient,
    d: Decision,
    res: Reservation,
    targets: list[ProviderTarget],
    payload: dict[str, Any],
    in_chars: int,
    t0: float,
) -> tuple[dict[str, Any], str, TokenUsage]:
    """Non-streaming provider call with fallbacks, output guard and settlement. Returns
    (provider reply, guarded text, the token usage that was settled). Raises GatewayError when
    the call is refused or fails."""
    last: ProviderError | None = None
    for target in targets:
        try:
            data = provider.complete(target, payload)
        except ProviderError as e:
            last = e
            log.warning(
                "provider call failed: request=%s target=%s/%s status=%s retryable=%s: %s",
                d.request_id,
                target.provider_id,
                target.alias,
                e.status,
                e.retryable,
                e,
            )
            if e.retryable:
                continue  # fallback to the next route target
            break
        msg = (data.get("choices") or [{}])[0].get("message") or {}
        text = str(msg.get("content") or "")
        out_chars = _reply_chars(msg)
        guard = core.output_guard(d)
        try:
            checked = "".join(guard.feed(text)) + "".join(guard.finish())
        except OutputBlockedError as e:
            _settle(  # the provider already charged for the reply
                core, provider, res, target, data.get("usage"), in_chars, out_chars, t0,
                error_code=ReasonCode.OUTPUT_BLOCKED.value,
            )  # fmt: skip
            _record_output_block(core, d, e.entity)
            raise GatewayError(
                403,
                ReasonCode.OUTPUT_BLOCKED.value,
                "The model response was blocked by output guardrails.",
            ) from e
        priced = _settle(core, provider, res, target, data.get("usage"), in_chars, out_chars, t0)
        if core.withhold_unsupported(d, payload["messages"], checked):
            _record_output_block(core, d, "UNSUPPORTED_ANSWER")
            raise GatewayError(
                403,
                ReasonCode.OUTPUT_BLOCKED.value,
                "This answer could not be checked against its sources and was withheld. "
                "Please contact your administrator.",
            )
        core.evaluate(d, payload["messages"], checked)
        return data, checked, priced.usage
    core.release(res, ReasonCode.PROVIDER_ERROR.value)
    raise GatewayError(
        502,
        ReasonCode.PROVIDER_ERROR.value,
        f"All provider routes failed ({last.status if last else 'n/a'}).",
    )


def _complete(
    core: GatewayCoreAPI,
    provider: ProviderClient,
    d: Decision,
    res: Reservation,
    targets: list[ProviderTarget],
    payload: dict[str, Any],
    in_chars: int,
    alias: str,
    t0: float,
    schema: dict[str, Any] | None = None,
) -> JSONResponse:
    try:
        data, checked, _ = _complete_data(core, provider, d, res, targets, payload, in_chars, t0)
    except GatewayError as e:
        return _error(e.status, e.code, e.message)
    choice = data["choices"][0]
    # A tool call or an answer cut off by max_tokens is not a finished JSON answer.
    if schema is not None and checked and choice.get("finish_reason") != "length":
        if not matches(checked, schema):
            _record_output_block(core, d, "SCHEMA_MISMATCH")
            return _error(403, ReasonCode.OUTPUT_BLOCKED.value, SCHEMA_MESSAGE)
    data["model"] = alias  # the caller sees the Captain alias, not the provider id
    message = data["choices"][0]["message"]
    if message.get("content") is not None:  # a tool-call reply keeps its null content
        message["content"] = checked
    return JSONResponse(data)


def _stream_translated(
    core: GatewayCoreAPI,
    provider: ProviderClient,
    d: Decision,
    res: Reservation,
    targets: list[ProviderTarget],
    payload: dict[str, Any],
    in_chars: int,
    t0: float,
    tr: Any,
) -> Iterator[str]:
    """Same governed stream as `_stream`, emitted by a wire-format translator `tr` (Anthropic
    Messages or OpenAI Responses): start(), text(), tool_call(), end(usage), error()."""
    from captain.integrations.api_gateway import messages as M

    guard = core.output_guard(d)
    said: list[str] = []  # guarded (masked) output, kept in memory for live evaluation only
    usage: dict[str, Any] | None = None
    out_chars, ttft, settled = 0, None, False
    outcome = UsageOutcome.CLIENT_DISCONNECTED.value
    target = targets[0]
    try:
        chunks: Iterator[dict[str, Any]] | None = None
        first: dict[str, Any] | None = None
        for target in targets:  # fall back only before anything reaches the caller
            try:
                chunks = provider.stream(target, payload)
                first = next(chunks, None)
                break
            except ProviderError as e:
                log.warning(
                    "provider stream failed to start: request=%s target=%s/%s status=%s: %s",
                    d.request_id,
                    target.provider_id,
                    target.alias,
                    e.status,
                    e,
                )
                if not e.retryable:
                    break
                chunks = None
        if chunks is None:
            core.release(res, ReasonCode.PROVIDER_ERROR.value)
            settled = True
            yield tr.error("All provider routes failed.")
            return
        yield tr.start()

        def provider_chunks() -> Iterator[dict[str, Any]]:
            if first is not None:
                yield first
            assert chunks is not None
            yield from chunks

        for ch in provider_chunks():
            if ch.get("usage"):
                usage = ch["usage"]
            for c in ch.get("choices") or []:
                delta = c.get("delta") or {}
                if c.get("finish_reason"):
                    tr.finish = c["finish_reason"]
                text = delta.get("content")
                if text:
                    out_chars += len(text)
                    for piece in guard.feed(text):
                        if ttft is None:
                            ttft = int((time.monotonic() - t0) * 1000)
                        said.append(piece)
                        yield from tr.text(piece)
                for tc in delta.get("tool_calls") or []:
                    out_chars += len((tc.get("function") or {}).get("arguments") or "")
                    if ttft is None:
                        ttft = int((time.monotonic() - t0) * 1000)
                    yield from tr.tool_call(tc)
        for piece in guard.finish():
            if ttft is None:
                ttft = int((time.monotonic() - t0) * 1000)
            said.append(piece)
            yield from tr.text(piece)
        priced = _price(core, provider, target, usage, in_chars, out_chars)
        yield from tr.end(M.wire_usage(priced.usage))  # the same numbers the ledger records
        _settle_priced(core, res, target, priced, t0, ttft)
        settled = True
        core.evaluate(d, payload["messages"], "".join(said))
    except OutputBlockedError as e:
        _settle(
            core, provider, res, target, usage, in_chars, out_chars, t0, ttft,
            error_code=ReasonCode.OUTPUT_BLOCKED.value,
        )  # fmt: skip
        settled = True
        _record_output_block(core, d, e.entity)
        yield tr.error("Response stopped by output guardrails.")
    except ProviderError:
        _settle(  # the provider produced part of the answer before failing
            core, provider, res, target, usage, in_chars, out_chars, t0, ttft,
            error_code=UsageOutcome.PROVIDER_STREAM_ERROR.value,
        )  # fmt: skip
        settled = True
        yield tr.error("Provider stream failed.")
    except GeneratorExit:
        outcome = UsageOutcome.CLIENT_DISCONNECTED.value
        raise
    except Exception:
        outcome = UsageOutcome.INTERNAL_ERROR.value
        raise
    finally:
        if not settled:  # disconnected or failed mid-stream: charge what was produced
            _settle(
                core, provider, res, target, usage, in_chars, out_chars, t0, ttft,
                error_code=outcome,
            )  # fmt: skip


def _sse_error(code: ReasonCode, message: str) -> str:
    return "data: " + json.dumps({"error": {"code": code.value, "message": message}}) + "\n\n"


def _chunk(
    alias: str,
    content: str | None = None,
    finish: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
) -> str:
    delta: dict[str, Any] = {"content": content} if content else {}
    if tool_calls:
        delta["tool_calls"] = tool_calls
    obj = {
        "id": "chatcmpl-captain",
        "object": "chat.completion.chunk",
        "model": alias,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }
    return f"data: {json.dumps(obj)}\n\n"


def _stream(
    core: GatewayCoreAPI,
    provider: ProviderClient,
    d: Decision,
    res: Reservation,
    targets: list[ProviderTarget],
    payload: dict[str, Any],
    in_chars: int,
    want_usage: bool,
    alias: str,
    t0: float,
    schema: dict[str, Any] | None = None,
) -> Iterator[str]:
    guard = core.output_guard(d)
    said: list[str] = []  # guarded (masked) output, kept in memory for live evaluation only
    usage: dict[str, Any] | None = None
    out_chars, ttft, settled = 0, None, False
    outcome = UsageOutcome.CLIENT_DISCONNECTED.value
    target = targets[0]
    try:
        chunks: Iterator[dict[str, Any]] | None = None
        first: dict[str, Any] | None = None
        for target in targets:  # fall back only before the first chunk reaches the caller
            try:
                chunks = provider.stream(target, payload)
                first = next(chunks, None)
                break
            except ProviderError as e:
                log.warning(
                    "provider stream failed to start: request=%s target=%s/%s status=%s: %s",
                    d.request_id,
                    target.provider_id,
                    target.alias,
                    e.status,
                    e,
                )
                if not e.retryable:
                    break
                chunks = None
        if chunks is None:
            core.release(res, ReasonCode.PROVIDER_ERROR.value)
            settled = True
            yield _sse_error(ReasonCode.PROVIDER_ERROR, "All provider routes failed.")
            yield "data: [DONE]\n\n"
            return

        def provider_chunks() -> Iterator[dict[str, Any]]:
            if first is not None:
                yield first
            assert chunks is not None
            yield from chunks

        finish_reason = "stop"
        for ch in provider_chunks():
            if ch.get("usage"):
                usage = ch["usage"]
            for c in ch.get("choices") or []:
                delta = c.get("delta") or {}
                text = delta.get("content")
                if text:
                    out_chars += len(text)
                    for piece in guard.feed(text):
                        if ttft is None:
                            ttft = int((time.monotonic() - t0) * 1000)
                        said.append(piece)
                        yield _chunk(alias, piece)
                calls = delta.get("tool_calls")
                if calls:
                    # The model is asking the CLIENT to run a tool. Pass the request through
                    # (it costs output tokens) so function calling works; Captain does not
                    # execute it. Tool arguments are not run through the text output guard;
                    # what the tool may do is governed where it runs (for example the MCP
                    # proxy), not here.
                    out_chars += sum(
                        len(str((tc.get("function") or {}).get("arguments") or "")) for tc in calls
                    )
                    if ttft is None:
                        ttft = int((time.monotonic() - t0) * 1000)
                    yield _chunk(alias, tool_calls=calls)
                if c.get("finish_reason") in ("tool_calls", "length"):
                    finish_reason = str(c["finish_reason"])
        for piece in guard.finish():
            if ttft is None:  # buffered tiers release their first output here
                ttft = int((time.monotonic() - t0) * 1000)
            said.append(piece)
            yield _chunk(alias, piece)
        # A stream is already with the caller: a mismatch can only be reported at the end.
        wrong = (
            schema is not None
            and finish_reason == "stop"
            and bool(said)
            and not matches("".join(said), schema)
        )
        if not wrong:
            yield _chunk(alias, finish=finish_reason)
        _settle(core, provider, res, target, usage, in_chars, out_chars, t0, ttft)
        settled = True
        if wrong:
            _record_output_block(core, d, "SCHEMA_MISMATCH")
            yield _sse_error(ReasonCode.OUTPUT_BLOCKED, SCHEMA_MESSAGE)
        core.evaluate(d, payload["messages"], "".join(said))
        if want_usage and usage:
            tail = {"object": "chat.completion.chunk", "choices": [], "usage": usage}
            yield "data: " + json.dumps(tail) + "\n\n"
        yield "data: [DONE]\n\n"
    except OutputBlockedError as e:
        _settle(
            core, provider, res, target, usage, in_chars, out_chars, t0, ttft,
            error_code=ReasonCode.OUTPUT_BLOCKED.value,
        )  # fmt: skip
        settled = True
        _record_output_block(core, d, e.entity)
        yield _sse_error(ReasonCode.OUTPUT_BLOCKED, "Response stopped by output guardrails.")
        yield "data: [DONE]\n\n"
    except ProviderError:
        _settle(  # the provider produced part of the answer before failing
            core, provider, res, target, usage, in_chars, out_chars, t0, ttft,
            error_code=UsageOutcome.PROVIDER_STREAM_ERROR.value,
        )  # fmt: skip
        settled = True
        yield _sse_error(ReasonCode.PROVIDER_ERROR, "Provider stream failed.")
        yield "data: [DONE]\n\n"
    except GeneratorExit:
        outcome = UsageOutcome.CLIENT_DISCONNECTED.value
        raise
    except Exception:
        outcome = UsageOutcome.INTERNAL_ERROR.value
        raise
    finally:
        if not settled:  # disconnected or failed mid-stream: charge what was produced
            _settle(
                core, provider, res, target, usage, in_chars, out_chars, t0, ttft,
                error_code=outcome,
            )  # fmt: skip
