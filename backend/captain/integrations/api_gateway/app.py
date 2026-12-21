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
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import FastAPI, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from captain.api.enroll import DESKTOP_APPLICATION_ID, EnrollError, EnrollmentService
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
from captain.integrations.api_gateway.claude_hook import (
    CONFIG_TEST,
    ClaudeHookConfig,
    HookVerdict,
    actor_of,
    contents_from_frame,
    parse_frame,
    source_of,
    verify_signature,
)
from captain.integrations.api_gateway.output_schema import matches, output_schema
from captain.integrations.api_gateway.provider import ProviderClient, ProviderError
from captain.integrations.telemetry.base import (
    ActorMap,
    ObservedRecord,
    import_records,
    vendor_tokens,
)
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
# Native Responses callers (coding agents) send no output bound and think before answering:
# 1024 would cut every answer. The key's policy cap still applies, and the budget reservation
# is made against this bound.
DEFAULT_NATIVE_MAX_OUTPUT = 32768
# What a client may call itself on /v1/responses. A label only: it never changes inspection.
NATIVE_CHANNELS = {"ide": Channel.IDE, "desktop": Channel.DESKTOP}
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


class ClaudeCheckBody(BaseModel):
    """What the Claude Code UserPromptSubmit hook asks before a prompt goes to Claude."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(max_length=100_000)
    session_id: str | None = Field(default=None, max_length=100)
    model: str | None = Field(default=None, max_length=200)
    # Which Claude app ran the hook, as the app itself says (CLAUDE_CODE_ENTRYPOINT). Anthropic
    # does not document that variable, so it is kept as a client-reported detail and never used
    # to decide anything or to label the channel.
    entrypoint: str | None = Field(default=None, max_length=40, pattern=r"^[A-Za-z0-9_.-]*$")


class CodexCheckBody(BaseModel):
    """What the Codex desktop hook asks before a prompt goes to the model."""

    model_config = ConfigDict(extra="forbid")

    # `routed`: this Codex install sends its model calls through the gateway, which inspects
    # them itself. The hook then sends NO prompt text (nothing to inspect twice) and only asks
    # whether routing is still proven.
    text: str = Field(default="", max_length=100_000)
    routed: bool = False
    session_id: str | None = Field(default=None, max_length=100)
    turn_id: str | None = Field(default=None, max_length=100)
    model: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _text_unless_routed(self) -> CodexCheckBody:
        if not self.routed and not self.text:
            raise ValueError("text is required unless the install is routed")
        return self


class EnrollStartBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    app: str = Field(min_length=1, max_length=32)
    public_key: dict[str, str]
    label: str = Field(default="", max_length=60)


class EnrollPollBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_code: str = Field(min_length=10, max_length=200)


class CodexRoutedBody(BaseModel):
    """What a ROUTED Codex install's hook reports after a model request: which response it
    got. If the gateway did not serve that response, the call went around Captain."""

    model_config = ConfigDict(extra="forbid")

    response_id: str = Field(min_length=1, max_length=200)
    session_id: str | None = Field(default=None, max_length=100)
    turn_id: str | None = Field(default=None, max_length=100)
    status: str | None = Field(default=None, max_length=50)


class CodexTokenUsage(BaseModel):
    """The `token_usage` block Codex reports after each model request. Counts are for one
    request. `cached_input_tokens` and `cache_write_input_tokens` are subsets of
    `input_tokens`, and `reasoning_output_tokens` is a subset of `output_tokens`."""

    model_config = ConfigDict(extra="forbid")

    input_tokens: int = Field(ge=0, le=10**9)
    cached_input_tokens: int | None = Field(default=None, ge=0, le=10**9)
    cache_write_input_tokens: int | None = Field(default=None, ge=0, le=10**9)
    output_tokens: int = Field(ge=0, le=10**9)
    reasoning_output_tokens: int | None = Field(default=None, ge=0, le=10**9)
    total_tokens: int | None = Field(default=None, ge=0, le=10**9)


class CodexUsageBody(BaseModel):
    """One finished Codex model request, as the PostModelRequest hook saw it."""

    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1, max_length=200)
    attempt_number: int = Field(default=1, ge=0, le=1000)
    response_id: str | None = Field(default=None, max_length=200)
    session_id: str | None = Field(default=None, max_length=100)
    turn_id: str | None = Field(default=None, max_length=100)
    model: str | None = Field(default=None, max_length=200)
    status: str | None = Field(default=None, max_length=50)
    token_usage: CodexTokenUsage


# The vendor id every Codex hook record carries. The Usage page shows it as client-reported.
CODEX_HOOK_VENDOR = "codex_desktop_hook"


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
    native_responses: frozenset[str] = frozenset(),
    native_default_max_output: int = DEFAULT_NATIVE_MAX_OUTPUT,
    native_strip_encrypted_reasoning: bool = False,
    enrollment: EnrollmentService | None = None,
    enroll_console_url: str = "",
    claude_hook: ClaudeHookConfig | None = None,
) -> FastAPI:
    """`native_responses` lists the provider ids whose /v1/responses calls are forwarded as the
    native Responses API (after the same governance): empty keeps every call on the chat
    translation. `state` holds idempotency markers (content-free); use PgStateStore with several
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
    def models(
        authorization: Annotated[str | None, Header()] = None,
        x_api_key: Annotated[str | None, Header()] = None,
    ) -> dict[str, Any]:
        """The models this caller's AI system may use. One answer for both client families:
        OpenAI clients read `object`/`data[].id`; Anthropic clients (Claude Desktop builds its
        model picker from this) read `data[].type/id/display_name` and the paging fields."""
        ctx = anthropic_caller(authorization, x_api_key, None)
        ids = sorted(ctx.register_entry.allowed_models)
        return {
            "object": "list",
            "data": [
                {
                    "id": m,
                    "object": "model",
                    "owned_by": "captain",
                    "type": "model",
                    "display_name": m,
                    "created_at": "1970-01-01T00:00:00Z",
                }
                for m in ids
            ],
            "has_more": False,
            "first_id": ids[0] if ids else None,
            "last_id": ids[-1] if ids else None,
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
        x_captain_channel: Annotated[str | None, Header()] = None,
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
            NATIVE_CHANNELS.get((x_captain_channel or "").strip().lower(), Channel.IDE),
        )

    def handle_messages(
        raw: Any,
        authorization: str | None,
        x_api_key: str | None,
        ip: str | None,
        channel: Channel = Channel.IDE,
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
                channel=channel,
            )
        except M.MessagesError as e:
            return anthropic_error(e.status, e.message)
        except Refusal as r:
            if channel is Channel.DESKTOP and r.decision.reason_code in GUARDRAIL_REASONS:
                return messages_policy_reply(raw, r)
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
                inspect_tools=channel is Channel.DESKTOP,
            )
            return _with_headers(StreamingResponse(gen, media_type="text/event-stream"), pr.d)
        try:
            data, text, tokens = _complete_data(
                core, provider, pr.d, pr.res, pr.targets, pr.payload, pr.in_chars, t0,
                inspect_tools=channel is Channel.DESKTOP,
            )  # fmt: skip
            msg = M.to_message(
                data, tr.model, "msg_" + pr.d.request_id.hex[:24], text, pr.in_chars,
                usage=M.wire_usage(tokens),
            )  # fmt: skip
        except GatewayError as e:
            return anthropic_error(e.status, e.message, pr.d)
        except M.MessagesError as e:
            return anthropic_error(e.status, e.message, pr.d)
        return _with_headers(JSONResponse(msg), pr.d)

    def messages_policy_reply(raw: Any, r: Refusal) -> JSONResponse | StreamingResponse:
        """A guardrail block on the Desktop channel, shown as the assistant's own reply (the
        Messages twin of `policy_reply`): the Core already refused, no model was called and
        the ledger records the refusal; only the wire shape differs, for the Desktop label."""
        from captain.integrations.api_gateway import messages as M

        body = raw if isinstance(raw, dict) else {}
        alias = str(body.get("model") or "captain")
        mid = "msg_" + r.decision.request_id.hex[:24]
        usage = {"input_tokens": 0, "output_tokens": 0}
        if body.get("stream"):
            tr = M.StreamTranslator(alias, mid, 0)
            events = [tr.start(), *tr.text(r.message), *tr.end(usage)]
            return _with_headers(
                StreamingResponse(iter(events), media_type="text/event-stream"), r.decision
            )
        msg = M.to_message(
            {"choices": [{"message": {}, "finish_reason": "stop"}]}, alias, mid, r.message, 0,
            usage=usage,
        )  # fmt: skip
        return _with_headers(JSONResponse(msg), r.decision)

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

    def policy_reply(raw: Any, r: Refusal) -> JSONResponse | StreamingResponse:
        """A guardrail block on the Desktop channel, shown as the assistant's own reply.

        A desktop app prints an HTTP error with its own wrapper (status line and URL), so the
        employee would not see the company's sentence alone. Nothing is different for
        governance: the Core already refused, no model was called, and the ledger records the
        call as refused. Only the wire shape changes, and only for the Desktop label."""
        from captain.integrations.api_gateway import responses as RS

        body = raw if isinstance(raw, dict) else {}
        alias = str(body.get("model") or "captain")
        rid = "resp_" + r.decision.request_id.hex[:24]
        usage = {"input_tokens": 0, "output_tokens": 0}
        if body.get("stream"):
            tr = RS.StreamTranslator(alias, rid, [], None, 0)
            events = [tr.start(), *tr.text(r.message), *tr.end(usage)]
            return _with_headers(
                StreamingResponse(iter(events), media_type="text/event-stream"), r.decision
            )
        out = RS.response_object(
            rid, alias, time.time(), [RS.message_item(f"msg_{rid[5:]}0", r.message)], [], None,
            "completed", usage,
        )  # fmt: skip
        return _with_headers(JSONResponse(out), r.decision)

    @app.post("/v1/responses", response_model=None)
    async def responses(
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
        x_api_key: Annotated[str | None, Header()] = None,
        x_forwarded_for: Annotated[str | None, Header()] = None,
        x_captain_channel: Annotated[str | None, Header()] = None,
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
            NATIVE_CHANNELS.get((x_captain_channel or "").strip().lower(), Channel.IDE),
        )

    def _is_desktop_key(authorization: str | None, x_api_key: str | None, ip: str | None) -> bool:
        try:
            return anthropic_caller(authorization, x_api_key, ip).application_id == (
                DESKTOP_APPLICATION_ID
            )
        except Exception:  # noqa: BLE001 - a bad key is refused by the normal path
            return False

    def handle_responses_native(
        raw: Any,
        authorization: str | None,
        x_api_key: str | None,
        ip: str | None,
        channel: Channel,
    ) -> JSONResponse | StreamingResponse:
        """/v1/responses when native Responses providers are configured. Governance always runs
        first, on the request as sent (every content location, not just the chat-shaped
        ones); only the execution differs: native when every route target is a native
        Responses provider, otherwise the chat translation of the already-masked body."""
        from captain.integrations.api_gateway import responses as RS
        from captain.integrations.api_gateway import responses_native as RN
        from captain.integrations.api_gateway.messages import wire_usage

        t0 = time.monotonic()
        try:
            ctx = anthropic_caller(authorization, x_api_key, ip)
            ex = RN.extract(raw, strip_encrypted_reasoning=native_strip_encrypted_reasoning)
            alias = str(ex.body["model"])
            stream = bool(ex.body.get("stream"))
            asked = ex.body.get("max_output_tokens")
            pr = prepare(
                ctx,
                model=alias,
                messages=ex.messages(),
                max_tokens=(
                    asked if isinstance(asked, int) and asked > 0 else native_default_max_output
                ),
                stream=stream,
                passthrough={},
                idempotency_key=None,
                channel=channel,
            )
        except RN.NativeRefusal as e:
            return responses_error(e.status, e.message, e.code)
        except Refusal as r:
            if channel is Channel.DESKTOP and r.decision.reason_code in GUARDRAIL_REASONS:
                return policy_reply(raw, r)
            return responses_error(r.status, r.message, r.code, r.decision)
        except GatewayError as e:
            return responses_error(e.status, e.message, e.code)
        except CoreError as e:
            return responses_error(_status_for(e), str(e), e.reason_code.value)
        masked = [str(m["content"]) for m in pr.payload["messages"]]
        body = RN.apply(ex, masked)
        body["max_output_tokens"] = pr.payload["max_tokens"]
        limits = ",".join(
            n
            for n, c in (
                ("tool_definitions_uninspected", ex.definition_items),
                ("opaque_model_state", ex.opaque_items),
                ("images_refused", 1),
            )
            if c
        )
        who = ctx.principal.id

        def note(response_id: str) -> None:
            try:  # a content-free marker: only a hash of the id, kept for the store's TTL
                idem.put("native_resp", _rid_key(response_id), who, {})
            except Exception:  # noqa: BLE001 - evidence of routing must not break the call
                log.warning("could not record a native response marker")

        # A desktop-enrolled key (Codex Desktop) is served natively by any real OpenAI or Azure
        # OpenAI provider, read from the provider's own configuration. Other keys follow only
        # the explicit provider list, exactly as before.
        desktop = ctx.application_id == DESKTOP_APPLICATION_ID
        native = hasattr(provider, "responses_stream") and all(
            t.provider_id in native_responses or (desktop and _speaks_responses(t))
            for t in pr.targets
        )
        if native:
            try:
                if stream:
                    gen = _stream_native(
                        core, provider, pr.d, pr.res, pr.targets, body, pr.in_chars, t0, alias,
                        pr.payload["messages"], note,
                    )  # fmt: skip
                    sresp = StreamingResponse(gen, media_type="text/event-stream")
                    if limits:
                        sresp.headers["X-Captain-Governance-Limits"] = limits
                    return _with_headers(sresp, pr.d)
                data = _complete_native(
                    core, provider, pr.d, pr.res, pr.targets, body, pr.in_chars, t0, alias,
                    pr.payload["messages"], note,
                )  # fmt: skip
            except GatewayError as e:
                return responses_error(e.status, e.message, e.code, pr.d)
            jresp = JSONResponse(data)
            if limits:
                jresp.headers["X-Captain-Governance-Limits"] = limits
            return _with_headers(jresp, pr.d)
        # Not a native route: translate the MASKED body for the chat pipeline.
        try:
            tr, echo_tools, echo_choice = RS.to_openai(body)
        except RS.ResponsesError as e:
            core.release(pr.res, "UNSUPPORTED_REQUEST")
            return responses_error(e.status, e.message, e.code, pr.d)
        payload = {
            **tr.passthrough,
            "messages": tr.messages,
            "max_tokens": pr.payload["max_tokens"],
        }
        rid = "resp_" + pr.d.request_id.hex[:24]
        if stream:
            gen2 = _stream_translated(
                core, provider, pr.d, pr.res, pr.targets, payload, pr.in_chars, t0,
                RS.StreamTranslator(alias, rid, echo_tools, echo_choice, pr.in_chars // 4),
            )  # fmt: skip
            return _with_headers(StreamingResponse(gen2, media_type="text/event-stream"), pr.d)
        try:
            data2, text, tokens = _complete_data(
                core, provider, pr.d, pr.res, pr.targets, payload, pr.in_chars, t0
            )
        except GatewayError as e:
            return responses_error(e.status, e.message, e.code, pr.d)
        out = RS.to_response(
            data2, alias, rid, text, pr.in_chars, echo_tools, echo_choice,
            usage=wire_usage(tokens),
        )  # fmt: skip
        return _with_headers(JSONResponse(out), pr.d)

    def handle_responses(
        raw: Any,
        authorization: str | None,
        x_api_key: str | None,
        ip: str | None,
        channel: Channel = Channel.IDE,
    ) -> JSONResponse | StreamingResponse:
        from captain.integrations.api_gateway import responses as RS
        from captain.integrations.api_gateway.messages import wire_usage

        if native_responses or _is_desktop_key(authorization, x_api_key, ip):
            return handle_responses_native(raw, authorization, x_api_key, ip, channel)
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

    @app.post("/v1/hook/codex/check", response_model=None)
    def codex_check(
        body: CodexCheckBody,
        authorization: Annotated[str | None, Header()] = None,
        x_forwarded_for: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        """Pre-send check for the Codex desktop UserPromptSubmit hook: may this prompt go to
        the model? The prompt is inspected like any other (secrets, personal data, injection,
        personal use). The hook cannot rewrite a prompt, so a decision that needs masking is
        answered BLOCK: sensitive text is never forwarded. The text itself is never stored.

        Honest limit: this governs prompts typed into the Codex app on a machine where the
        hook is installed and trusted. Codex does not tell the hook who the employee is, so
        the person is the owner of the Captain key the hook sends."""
        ctx = caller(authorization, (x_forwarded_for or "").split(",")[0].strip() or None)
        if body.routed:
            return codex_routed_check(ctx)
        req = GovernanceRequest(
            trace_id=f"cx-{uuid4().hex[:12]}",
            context=ctx,
            channel=Channel.HOOK,
            action=ActionType.WEB_SUBMIT,
            platform="codex-desktop",
            # The Core enforces this like any call, but the call is NOT routed through
            # Captain: the evidence says OBSERVED, never "governed gateway traffic".
            recorded_coverage=CoverageClass.OBSERVED,
            event_details={"routed_via_captain": False, "enforcement": "prompt_check"},
            contents=(ContentRef(text=body.text, trusted=True, role="user", is_prompt=True),),
        )
        d = core.decide(req)
        log.info(
            "codex check: decision=%s reason=%s chars=%d principal=%s request=%s",
            d.decision.value,
            d.reason_code.value,
            len(body.text),
            ctx.principal.id,
            d.request_id,
        )
        masked_needed = (
            bool(d.redacted_contents) and d.decision is DecisionType.ALLOW_WITH_REDACTION
        )
        allowed = (
            d.permits_execution
            and d.decision is not DecisionType.REQUIRE_APPROVAL
            and not masked_needed
        )
        if masked_needed:
            message = (
                "This prompt contains sensitive information that company policy requires to be "
                "masked. Codex cannot mask it, so it was not sent. Remove it and try again."
            )
        elif d.decision is DecisionType.REQUIRE_APPROVAL:
            message = "This needs human approval, which the Codex app cannot wait for."
        elif d.reason_code in GUARDRAIL_REASONS:
            message = BLOCKED_MESSAGE
        else:
            message = d.explanation
        resp = JSONResponse(
            {
                "decision": "ALLOW" if allowed else "BLOCK",
                "allowed": allowed,
                "reason_code": d.reason_code.value,
                "message": message,
                "request_id": str(d.request_id),
            }
        )
        return _with_headers(resp, d)

    def codex_routed_check(ctx: ResolvedContext) -> JSONResponse:
        """A routed install's prompt check. The gateway inspects the model call itself, so
        nothing is inspected here: this only refuses while a model call that went AROUND the
        gateway is on record for this person and the installation has not been put right."""
        gap = idem.get("codex_gap", ctx.principal.id, ctx.principal.id)
        blocked = bool(gap) and time.time() - float(gap.get("at", 0)) < ROUTING_GAP_WINDOW_S
        if gap and not blocked:
            idem.delete("codex_gap", ctx.principal.id)
        return JSONResponse(
            {
                "decision": "BLOCK" if blocked else "ALLOW",
                "allowed": not blocked,
                "reason_code": "ROUTING_BYPASS_DETECTED" if blocked else "ROUTED",
                "message": (
                    "Codex sent a request without going through Captain, so new prompts are "
                    "paused. Contact your administrator, or restart the Captain agent to repair "
                    "the connection."
                )
                if blocked
                else "",
                "request_id": "",
            }
        )

    @app.post("/v1/hook/codex/routed")
    def codex_routed(
        body: CodexRoutedBody,
        authorization: Annotated[str | None, Header()] = None,
        x_forwarded_for: Annotated[str | None, Header()] = None,
    ) -> dict[str, Any]:
        """After a model request on a ROUTED install: did the gateway serve the response the
        Codex client got? The gateway leaves a content-free marker for every native response
        it serves; a response with no marker went around Captain. That is DETECTION (the
        request has already been made), recorded as bypass evidence; the next prompt is paused
        so the person cannot keep working around the gateway."""
        ctx = caller(authorization, (x_forwarded_for or "").split(",")[0].strip() or None)
        who = ctx.principal.id
        if idem.get("native_resp", _rid_key(body.response_id), who) is not None:
            return {"routed": True}
        idem.put("codex_gap", who, who, {"at": time.time()})
        core.record(
            UsageEvent(
                trace_id=f"cx-{uuid4().hex[:12]}",
                event_type=EventType.ALERT_RAISED,
                channel=Channel.HOOK,
                coverage=CoverageClass.BYPASS_DETECTED,
                principal_id=who,
                register_id=ctx.register_entry.id,
                details={
                    "alert": "codex_not_routed",
                    "routed_via_captain": False,
                    "session_id": body.session_id,
                    "turn_id": body.turn_id,
                    "status": body.status,
                },
            )
        )
        log.warning("codex response not served by the gateway: principal=%s", who)
        return {"routed": False}

    @app.post("/v1/hook/codex/usage")
    def codex_usage(
        body: CodexUsageBody,
        authorization: Annotated[str | None, Header()] = None,
        x_forwarded_for: Annotated[str | None, Header()] = None,
    ) -> dict[str, Any]:
        """Tokens for one finished Codex model request, as reported by the Codex client.
        Recorded as OBSERVED, client-reported usage: it is never added to gateway Spend, AI
        calls or Tokens. Codex gives no cost, so cost is N/A, never estimated. One request
        and attempt is recorded once per person: a repeat replaces nothing and adds nothing."""
        ctx = caller(authorization, (x_forwarded_for or "").split(",")[0].strip() or None)
        u = body.token_usage
        cached = u.cached_input_tokens
        cache_write = u.cache_write_input_tokens
        # input_tokens already includes cached and cache-write tokens; the canonical record
        # wants the uncached part. If the client sent no cache figures, treat them as unknown.
        uncached = (
            max(u.input_tokens - cached - (cache_write or 0), 0) if cached is not None else None
        )
        tokens = vendor_tokens(
            uncached=uncached,
            cache_read=cached,
            cache_write=cache_write,
            output=u.output_tokens,
            provider_total=u.total_tokens,
        )
        who = ctx.principal.id
        logical = f"{who}|{body.request_id}|{body.attempt_number}"
        now = datetime.now(UTC)
        facts: dict[str, str | int | float | bool | None] = {
            "source": "codex_hook",
            "data_refreshed_at": now.isoformat(),
            "product": "Codex Desktop",
            "actor_type": "user",
            "client_reported": True,
            "tokens_reported": tokens is not None and uncached is not None,
            "cost_reported": False,
            "uncached_input_tokens": uncached,
            "cache_read_tokens": cached,
            "cache_creation_5m_tokens": cache_write,
            "output_tokens": u.output_tokens,
            "reasoning_tokens": u.reasoning_output_tokens,
            "total_tokens": u.total_tokens,
            "cost_micro": None,
            "request_id": body.request_id,
            "attempt_number": body.attempt_number,
            "response_id": body.response_id,
            "session_id": body.session_id,
            "turn_id": body.turn_id,
            "status": body.status,
            "logical_key": logical,
        }
        rec = ObservedRecord(
            CODEX_HOOK_VENDOR,
            logical,
            now.date(),
            who,
            model=body.model,
            tokens=tokens,
            cost_micro=None,
            facts=facts,
            channel=Channel.HOOK,
        )
        result = import_records(core, [rec], ActorMap({who: who}))
        if result.failed:
            raise GatewayError(
                503, ReasonCode.CONTROL_UNAVAILABLE.value, "evidence could not be recorded"
            )
        return {"recorded": result.recorded > 0}

    @app.post("/v1/hook/claude/check", response_model=None)
    def claude_check(
        body: ClaudeCheckBody,
        authorization: Annotated[str | None, Header()] = None,
        x_forwarded_for: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        """Pre-send check for the Claude Code UserPromptSubmit hook, which Claude Desktop's
        Code tab also runs (local sessions read the same settings files as the CLI). May this
        prompt go to Claude? Inspected like any other prompt (secrets, personal data,
        injection, personal use). The hook can block a prompt but cannot rewrite it, so a
        decision that needs masking is answered BLOCK. The text itself is never stored.

        Honest limit: it governs prompts typed into Claude Code on a machine where the hook is
        installed. The employee is the owner of the Captain key the hook sends, not the Claude
        account, so it works the same for a personal or a company Claude account. The Chat and
        Cowork tabs of Claude Desktop do not run local hooks."""
        ctx = caller(authorization, (x_forwarded_for or "").split(",")[0].strip() or None)
        d = core.decide(
            GovernanceRequest(
                trace_id=f"cc-{uuid4().hex[:12]}",
                context=ctx,
                channel=Channel.HOOK,
                action=ActionType.WEB_SUBMIT,
                platform="claude-code",
                # Enforced like any prompt, but not routed through Captain: evidence says OBSERVED.
                recorded_coverage=CoverageClass.OBSERVED,
                event_details={
                    "routed_via_captain": False,
                    "enforcement": "prompt_check",
                    "hook": "claude-code",
                    "entrypoint": body.entrypoint or None,
                },
                contents=(ContentRef(text=body.text, trusted=True, role="user", is_prompt=True),),
            )
        )
        allowed, message = _prompt_verdict(d)
        log.info(
            "claude check: decision=%s reason=%s chars=%d principal=%s request=%s",
            d.decision.value, d.reason_code.value, len(body.text), ctx.principal.id, d.request_id,
        )  # fmt: skip
        return _with_headers(
            JSONResponse(
                {
                    "decision": "ALLOW" if allowed else "BLOCK",
                    "allowed": allowed,
                    "reason_code": d.reason_code.value,
                    "message": message,
                    "request_id": str(d.request_id),
                }
            ),
            d,
        )

    CLAUDE_HOOK_VENDOR = "claude_inference_hook"
    hook_actors = ActorMap(claude_hook.actors if claude_hook else None)

    @app.post("/v1/hook/claude/inference", response_model=None)
    async def claude_inference(
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
        x_forwarded_for: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        """Claude Enterprise "Inference hooks": Anthropic asks, before inference, whether a
        governed prompt may reach Claude. Answered by the Core like any other prompt check;
        this route only translates.

        Two things authenticate the call. The Standard Webhooks signature proves it came from
        Anthropic for this organisation. The `Authorization: Bearer` key, which the admin sets
        as a custom request header in Anthropic's console, selects the Captain context and must
        belong to a principal with the `claude-hook` role. Neither says who the EMPLOYEE is:
        that comes from the frame's `actor` (account email), mapped to a Captain principal.

        Honest limits. The verdict is allow or deny: a prompt cannot be masked, so one that
        policy says to mask is denied and the reason says it was not sent. This is a pre-send
        check on what Anthropic sends; it records the decision as OBSERVED (the prompt is not
        routed through Captain), never tokens or cost (usage comes from the vendor importers),
        and never the prompt text."""
        if claude_hook is None:
            raise GatewayError(
                503, "CLAUDE_HOOK_NOT_SET_UP", "Claude inference hooks are not set up"
            )
        raw = await request.body()
        if not verify_signature(claude_hook.signing_secrets, request.headers, raw):
            raise GatewayError(401, ReasonCode.AUTH_INVALID.value, "invalid or missing signature")
        base = caller(authorization, (x_forwarded_for or "").split(",")[0].strip() or None)
        if "claude-hook" not in base.principal.roles:
            raise GatewayError(403, ReasonCode.AUTH_INVALID.value, "this key may not serve hooks")
        frame = parse_frame(raw)
        if frame is None:
            raise GatewayError(400, "BAD_FRAME", "the request body is not a JSON object")
        kind, source = frame.get("type"), source_of(frame)
        # A connection test, a circuit-breaker recovery check, a file frame (file checks are not
        # implemented here) and any event type this version does not know all get `allow`, as
        # the protocol requires: an error would count as a failure and trip the breaker.
        if source == CONFIG_TEST or kind not in ("prompt", "tool_call"):
            return JSONResponse(HookVerdict(True).body())
        if claude_hook.tenant_id and frame.get("tenant_id") != claude_hook.tenant_id:
            raise GatewayError(403, ReasonCode.AUTH_INVALID.value, "frame is for another tenant")
        wid = request.headers.get("webhook-id") or ""
        prior = idem.get("claude_hook", wid, base.principal.id) if wid else None
        if prior:  # a delivery retried after a dropped connection gets the same answer
            return JSONResponse(prior)
        email, account_id = actor_of(frame)
        who, mapped = hook_actors.principal(CLAUDE_HOOK_VENDOR, email or account_id)
        for candidate in (email, account_id):
            if candidate:
                who, mapped = hook_actors.principal(CLAUDE_HOOK_VENDOR, candidate)
                if mapped:
                    break
        ctx = base
        if mapped and who:
            try:
                ctx = core.acting_as(base, who)
            except AuthenticationError:  # mapped to someone who is gone or not in this org
                mapped = False
        contents = contents_from_frame(frame)
        model = frame.get("model")
        if not contents:  # nothing readable: an image-only prompt, a voice turn, an empty turn
            return JSONResponse(HookVerdict(True).body())
        try:
            d = core.decide(
                GovernanceRequest(
                    trace_id=f"cl-{uuid4().hex[:12]}",
                    context=ctx,
                    channel=Channel.HOOK,
                    action=ActionType.WEB_SUBMIT,
                    platform="claude",
                    # Enforced by the Core like any prompt, but the call itself is not routed
                    # through Captain: the evidence says OBSERVED, never governed traffic.
                    recorded_coverage=CoverageClass.OBSERVED,
                    event_details={
                        "routed_via_captain": False,
                        "enforcement": "inference_hook",
                        "frame": str(kind),
                        "source_application": source,
                        "model": model if isinstance(model, str) else None,
                        "identity_mapped": bool(mapped),
                        # Unmapped people are a short hash, never the raw email.
                        "actor": who if not mapped else None,
                    },
                    contents=contents,
                )
            )
        except Exception:  # noqa: BLE001 - any fault is handled by `fail_closed`
            log.exception("claude hook: the Core could not decide")
            if not claude_hook.fail_closed:
                raise
            return JSONResponse(
                HookVerdict(
                    False, "Captain could not check this request, so it was not sent. Try again."
                ).body()
            )
        allowed, reason = _prompt_verdict(d)
        verdict = HookVerdict(allowed, "" if allowed else reason, str(d.request_id))
        body = verdict.body()
        if wid:
            idem.put("claude_hook", wid, base.principal.id, body)
        log.info(
            "claude hook: frame=%s decision=%s reason=%s mapped=%s principal=%s request=%s",
            kind, d.decision.value, d.reason_code.value, mapped, ctx.principal.id, d.request_id,
        )  # fmt: skip
        return JSONResponse(body)

    def agent_caller(authorization: str | None, ip: str | None) -> ResolvedContext:
        ctx = caller(authorization, ip)
        if "desktop-agent" not in ctx.principal.roles:
            raise GatewayError(403, ReasonCode.AUTH_INVALID.value, "this key may not enroll")
        return ctx

    def enroll_caller(authorization: str | None, install_token: str | None, ip: str | None) -> None:
        """Who may START or POLL an enrollment: the fleet key (unchanged), or the install token
        that came inside a desktop agent package downloaded by a signed-in person. The token
        grants nothing but this: a person must still approve the code in the console."""
        if install_token:
            if enrollment is None or not enrollment.install_token_ok(install_token.strip()):
                raise GatewayError(
                    401, ReasonCode.AUTH_INVALID.value, "invalid or expired install code"
                )
            return
        agent_caller(authorization, ip)

    @app.post("/v1/desktop/enroll/start")
    def enroll_start(
        body: EnrollStartBody,
        authorization: Annotated[str | None, Header()] = None,
        x_forwarded_for: Annotated[str | None, Header()] = None,
        x_captain_install_token: Annotated[str | None, Header()] = None,
    ) -> dict[str, Any]:
        """The desktop agent asks to enroll its app. Only the fleet key (role `desktop-agent`)
        may ask, so an outsider cannot fill the system with codes. The person then approves
        the code in the console; see captain.api.enroll."""
        ip = (x_forwarded_for or "").split(",")[0].strip() or None
        enroll_caller(authorization, x_captain_install_token, ip)
        if enrollment is None:
            raise GatewayError(503, "ENROLL_NOT_SET_UP", "desktop enrollment is not set up")
        try:
            out = enrollment.start(body.app, body.public_key, body.label)
        except EnrollError as e:
            raise GatewayError(e.status, e.code, e.message) from e
        return {**out, "verification_uri": f"{enroll_console_url}/enroll" if enroll_console_url else ""}

    @app.post("/v1/desktop/enroll/poll")
    def enroll_poll(
        body: EnrollPollBody,
        authorization: Annotated[str | None, Header()] = None,
        x_forwarded_for: Annotated[str | None, Header()] = None,
        x_captain_install_token: Annotated[str | None, Header()] = None,
    ) -> dict[str, Any]:
        ip = (x_forwarded_for or "").split(",")[0].strip() or None
        enroll_caller(authorization, x_captain_install_token, ip)
        if enrollment is None:
            raise GatewayError(503, "ENROLL_NOT_SET_UP", "desktop enrollment is not set up")
        return enrollment.poll(body.device_code)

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
        fleet = "desktop-agent" in ctx.principal.roles
        # A person's own key may report about their own computer (it is how an agent that was
        # installed without a fleet key reports). Application and other service keys may not.
        if not fleet and str(ctx.principal.type) != "USER":
            raise GatewayError(
                403, ReasonCode.AUTH_INVALID.value, "this key may not send desktop reports"
            )
        hosts = {*captain_hosts, request.url.hostname or ""} - {""}
        records, via_captain = records_from_report(body, hosts)
        people = dict(desktop_actors or {})
        if not fleet:  # the computer's user is that person, whatever the Windows name says
            people[body.user] = ctx.principal.id
        result = import_records(core, records, ActorMap(people))
        if result.failed:
            raise GatewayError(
                503, ReasonCode.CONTROL_UNAVAILABLE.value, "evidence could not be recorded"
            )
        answer: dict[str, Any] = {
            "recorded": result.recorded,
            "apps": sum(1 for r in records if r.vendor == "desktop:inventory"),
            "bypass_signals": sum(1 for r in records if r.vendor == "desktop:mcp-config"),
            "via_captain": via_captain,
        }
        codex = [r for r in records if r.vendor == "desktop:codex-hook"]
        if codex:  # only when the agent reported on Codex: older answers stay exactly as they were
            answer["codex_hook_enforced"] = bool(codex[0].facts.get("enforced"))
        routing = [r for r in records if r.vendor == "desktop:codex-routing"]
        if routing:
            answer["codex_routing_ok"] = bool(routing[0].facts.get("routed_config_ok"))
        claude = [r for r in records if r.vendor == "desktop:claude-hook"]
        if claude:  # only when the agent reported on Claude: older answers stay as they were
            answer["claude_hook_ok"] = bool(claude[0].facts.get("hook_config_ok"))
        return answer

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


def _prompt_verdict(d: Decision) -> tuple[bool, str]:
    """(may the prompt go, what to tell the person) for a pre-send prompt check on an app that
    can allow or block a prompt but cannot rewrite it. A decision that needs masking is NOT
    allowed (sensitive text must never be forwarded), and the message says it was not sent."""
    masked = bool(d.redacted_contents) and d.decision is DecisionType.ALLOW_WITH_REDACTION
    if d.permits_execution and d.decision is not DecisionType.REQUIRE_APPROVAL and not masked:
        return True, ""
    if masked:
        return False, (
            "This message contains sensitive information that company policy requires to be "
            "masked. This app cannot mask it, so it was not sent. Remove the sensitive details "
            "and try again."
        )
    if d.decision is DecisionType.REQUIRE_APPROVAL:
        return False, "This needs human approval, which this app cannot wait for."
    return False, BLOCKED_MESSAGE if d.reason_code in GUARDRAIL_REASONS else d.explanation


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


def _guard_tool_args(core: GatewayCoreAPI, d: Decision, args: str) -> str:
    """One tool call's arguments through a fresh output guard, as the text of a reply goes
    through it: a secret stops the reply, personal data is masked. Arguments that masking would
    leave unreadable as a JSON object are refused rather than passed on broken."""
    guard = core.output_guard(d)
    out = "".join(guard.feed(args)) + "".join(guard.finish())
    if out != args:
        try:
            ok = isinstance(json.loads(out), dict)
        except ValueError:
            ok = False
        if not ok:
            raise OutputBlockedError("UNGUARDABLE_TOOL_ARGUMENTS")
    return out


def _complete_data(
    core: GatewayCoreAPI,
    provider: ProviderClient,
    d: Decision,
    res: Reservation,
    targets: list[ProviderTarget],
    payload: dict[str, Any],
    in_chars: int,
    t0: float,
    inspect_tools: bool = False,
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
            if inspect_tools:
                for call in msg.get("tool_calls") or []:
                    fn = call.get("function") or {}
                    if isinstance(fn.get("arguments"), str):
                        fn["arguments"] = _guard_tool_args(core, d, fn["arguments"])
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
    inspect_tools: bool = False,
) -> Iterator[str]:
    """Same governed stream as `_stream`, emitted by a wire-format translator `tr` (Anthropic
    Messages or OpenAI Responses): start(), text(), tool_call(), end(usage), error()."""
    from captain.integrations.api_gateway import messages as M

    guard = core.output_guard(d)
    said: list[str] = []  # guarded (masked) output, kept in memory for live evaluation only
    held: dict[int, dict[str, Any]] = {}  # tool calls held for inspection (inspect_tools)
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
                    if not inspect_tools:
                        yield from tr.tool_call(tc)
                        continue
                    # A tool call is only meaningful whole, and its arguments can carry what
                    # the text guard would catch: hold it, inspect it, release it in one piece.
                    fn = tc.get("function") or {}
                    slot = tc.get("index", 0)
                    call = held.setdefault(slot, {"head": None, "args": []})
                    if tc.get("id") or fn.get("name"):
                        call["head"] = {
                            "index": slot,
                            "id": tc.get("id", ""),
                            "type": "function",
                            "function": {"name": fn.get("name", ""), "arguments": ""},
                        }
                    if fn.get("arguments"):
                        call["args"].append(fn["arguments"])
        for piece in guard.finish():
            if ttft is None:
                ttft = int((time.monotonic() - t0) * 1000)
            said.append(piece)
            yield from tr.text(piece)
        for slot, call in held.items():
            args = _guard_tool_args(core, d, "".join(call["args"]))
            if call["head"]:
                yield from tr.tool_call(call["head"])
            if args:
                yield from tr.tool_call({"index": slot, "function": {"arguments": args}})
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


def _speaks_responses(t: Any) -> bool:
    """A real OpenAI or Azure OpenAI provider implements POST /responses. A local address (the
    development mock) does not, so it keeps the chat translation."""
    if t.provider_kind not in ("openai", "azure_openai"):
        return False
    host = (urlsplit(t.base_url).hostname or "") if t.base_url else ""
    return host not in ("127.0.0.1", "localhost", "::1")


def _settle_native(
    core: GatewayCoreAPI,
    res: Reservation,
    target: ProviderTarget,
    usage: dict[str, Any] | None,
    in_chars: int,
    out_chars: int,
    t0: float,
    ttft_ms: int | None = None,
    error_code: str | None = None,
) -> PricedUsage:
    """The one settlement of a native Responses call: the provider's own `usage` (Responses
    shape) priced like every other contract; only a count it did not report is estimated."""
    from captain.integrations.api_gateway import responses_native as RN

    p = core.price_usage(target, RN.USAGE_CONTRACT, usage, in_chars, out_chars, True)
    _settle_priced(core, res, target, p, t0, ttft_ms, error_code)
    return p


ROUTING_GAP_WINDOW_S = 15 * 60  # how long a detected bypass pauses new prompts


def _rid_key(response_id: str) -> str:
    return hashlib.sha256(response_id.encode()).hexdigest()


def _complete_native(
    core: GatewayCoreAPI,
    provider: Any,
    d: Decision,
    res: Reservation,
    targets: list[ProviderTarget],
    body: dict[str, Any],
    in_chars: int,
    t0: float,
    alias: str,
    messages: list[dict[str, Any]],
    note: Callable[[str], None] = lambda _rid: None,
) -> dict[str, Any]:
    """Native Responses call, not streamed: fallbacks, output guard on every text location,
    exactly one settlement. Raises GatewayError when refused or failed."""
    from captain.integrations.api_gateway import responses_native as RN

    last: ProviderError | None = None
    for target in targets:
        try:
            data = provider.responses(target, body)
        except ProviderError as e:
            last = e
            log.warning(
                "provider call failed: request=%s target=%s/%s status=%s retryable=%s: %s",
                d.request_id, target.provider_id, target.alias, e.status, e.retryable, e,
            )  # fmt: skip
            if e.retryable:
                continue
            break
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else None
        try:
            guarded, out_chars = RN.guard_response(data, lambda: core.output_guard(d), alias)
        except (OutputBlockedError, RN.UnsupportedEvent) as e:
            entity = e.entity if isinstance(e, OutputBlockedError) else "UNGUARDABLE_OUTPUT"
            _settle_native(  # the provider already charged for the reply
                core, res, target, usage, in_chars, RN.count_chars_of(data), t0,
                error_code=ReasonCode.OUTPUT_BLOCKED.value,
            )  # fmt: skip
            _record_output_block(core, d, entity)
            raise GatewayError(
                403,
                ReasonCode.OUTPUT_BLOCKED.value,
                "The model response was blocked by output guardrails.",
            ) from e
        failed = guarded.get("status") == "failed"
        _settle_native(
            core, res, target, usage, in_chars, out_chars, t0,
            error_code=UsageOutcome.PROVIDER_STREAM_ERROR.value if failed else None,
        )  # fmt: skip
        if isinstance(data.get("id"), str):
            note(data["id"])  # proof, for the hook, that this response came through Captain
        answer = " ".join(t for _, _, t in RN.output_texts_of_response(guarded))
        core.evaluate(d, messages, answer)
        return guarded
    core.release(res, ReasonCode.PROVIDER_ERROR.value)
    raise GatewayError(
        502,
        ReasonCode.PROVIDER_ERROR.value,
        f"All provider routes failed ({last.status if last else 'n/a'}).",
    )


def _stream_native(
    core: GatewayCoreAPI,
    provider: Any,
    d: Decision,
    res: Reservation,
    targets: list[ProviderTarget],
    body: dict[str, Any],
    in_chars: int,
    t0: float,
    alias: str,
    messages: list[dict[str, Any]],
    note: Callable[[str], None] = lambda _rid: None,
) -> Iterator[str]:
    """Native Responses stream through the Core's output guard. Exactly one settlement, on
    whichever way the call ends: completed, provider failure, output blocked, client gone."""
    from captain.integrations.api_gateway import responses_native as RN

    rw = RN.StreamRewriter(lambda: core.output_guard(d), alias)
    usage: dict[str, Any] | None = None
    ttft: int | None = None
    settled = False
    outcome = UsageOutcome.CLIENT_DISCONNECTED.value
    target = targets[0]
    events: Iterator[dict[str, Any]] | None = None

    def sse(ev: dict[str, Any]) -> str:
        return f"event: {ev.get('type')}\ndata: {json.dumps(ev)}\n\n"

    def settle(error_code: str | None) -> None:
        nonlocal settled
        _settle_native(
            core, res, target, rw.usage or usage, in_chars, rw.out_chars, t0, ttft, error_code
        )
        settled = True

    try:
        first: dict[str, Any] | None = None
        for target in targets:  # fall back only before anything reaches the caller
            try:
                events = provider.responses_stream(target, body)
                first = next(events, None)
                break
            except ProviderError as e:
                log.warning(
                    "provider stream failed to start: request=%s target=%s/%s status=%s: %s",
                    d.request_id, target.provider_id, target.alias, e.status, e,
                )  # fmt: skip
                if not e.retryable:
                    events = None
                    break
                events = None
        if events is None:
            core.release(res, ReasonCode.PROVIDER_ERROR.value)
            settled = True
            yield sse(RN.error_event("provider_error", "All provider routes failed."))
            return

        def provider_events() -> Iterator[dict[str, Any]]:
            if first is not None:
                yield first
            assert events is not None
            yield from events

        for ev in provider_events():
            outs = list(rw.feed(ev))  # the guard may raise: nothing of this event is sent then
            if ttft is None and rw.first_text_seen:
                ttft = int((time.monotonic() - t0) * 1000)
            if rw.terminal:  # settle BEFORE the last event: a vanished client cannot skip it
                if rw.response_id:
                    note(rw.response_id)
                settle(
                    UsageOutcome.PROVIDER_STREAM_ERROR.value
                    if rw.terminal == "response.failed"
                    else None
                )
            for out in outs:
                yield sse(out)
        if not settled:  # the provider's stream ended without a final event
            settle(UsageOutcome.PROVIDER_STREAM_ERROR.value)
            yield sse(RN.error_event("provider_error", "Provider stream ended early."))
            return
        core.evaluate(d, messages, "".join("".join(v) for v in rw._said.values()))  # noqa: SLF001
    except (OutputBlockedError, RN.UnsupportedEvent) as e:
        entity = e.entity if isinstance(e, OutputBlockedError) else "UNGUARDABLE_OUTPUT"
        if not settled:
            settle(ReasonCode.OUTPUT_BLOCKED.value)
        _record_output_block(core, d, entity)
        yield sse(RN.error_event(ReasonCode.OUTPUT_BLOCKED.value,
                                 "Response stopped by output guardrails."))  # fmt: skip
    except ProviderError:
        if not settled:
            settle(UsageOutcome.PROVIDER_STREAM_ERROR.value)
        yield sse(RN.error_event("provider_error", "Provider stream failed."))
    except GeneratorExit:
        outcome = UsageOutcome.CLIENT_DISCONNECTED.value
        raise
    except Exception:
        outcome = UsageOutcome.INTERNAL_ERROR.value
        raise
    finally:
        if events is not None and hasattr(events, "close"):
            events.close()  # stop reading (and paying for) the upstream stream
        if not settled:  # disconnected or failed mid-stream: charge what was produced
            settle(outcome)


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
