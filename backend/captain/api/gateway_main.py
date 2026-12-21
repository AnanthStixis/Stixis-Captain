"""Composition root for the API Gateway process:

    uvicorn --factory captain.api.gateway_main:create_gateway_app_from_env --port 8000

Builds the PostgreSQL-backed Core from settings, a provider client that resolves
credentials from the environment (vault adapter in production), and a shared
idempotency store so several gateway replicas behave as one.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

from fastapi import FastAPI
from sqlalchemy import create_engine

from captain.api.admin_adopters import settings_from_env
from captain.api.enroll import INSTALL_TTL_S, EnrollmentService
from captain.api.observability import instrument
from captain.api.state import PgStateStore
from captain.config import build_from_env, build_secrets
from captain.envfile import current_env
from captain.integrations.api_gateway.app import DEFAULT_NATIVE_MAX_OUTPUT, create_gateway_app
from captain.integrations.api_gateway.claude_hook import ClaudeHookConfig
from captain.integrations.api_gateway.provider import (
    ChainSecretResolver,
    EnvSecretResolver,
    OpenAICompatibleClient,
    SecretResolver,
    StoredSecretResolver,
)
from captain.integrations.telemetry.claude_account import require as require_account


def create_gateway_app_from_env() -> FastAPI:
    built, settings = build_from_env()
    engine = create_engine(
        settings.database_url,
        pool_size=int(current_env().get("CAPTAIN_DB_POOL_SIZE", "10")),
        pool_pre_ping=True,
    )
    env = current_env()
    # Host names that ARE Captain (an MCP server configured on one of these is not a bypass).
    hosts = tuple(h.strip().lower() for h in env.get("CAPTAIN_PUBLIC_HOSTS", "").split(",") if h)
    # Desktop agent: Windows user / UPN -> Captain principal (JSON file). Unmapped users are
    # recorded as a short hash, never by name.
    actor_map = env.get("CAPTAIN_DESKTOP_ACTOR_MAP")
    actors = json.loads(Path(actor_map).read_text(encoding="utf-8")) if actor_map else None
    # Providers whose /v1/responses calls go out as the NATIVE Responses API (Codex). Empty (the
    # default) keeps every call on the chat translation. List only providers that implement
    # POST {base_url}/responses (OpenAI, Azure OpenAI v1, LiteLLM with Responses support).
    native = frozenset(
        p.strip() for p in env.get("CAPTAIN_RESPONSES_NATIVE_PROVIDERS", "").split(",") if p.strip()
    )
    app = create_gateway_app(
        built.core,
        # Real environment wins over backend/.env (development convenience only).
        OpenAICompatibleClient(secret_resolver(env, build_secrets(settings, engine))),
        PgStateStore(engine, ttl_s=24 * 3600),
        captain_hosts=hosts,
        desktop_actors=actors,
        # Same on every replica, derived from the key pepper: no new secret to manage.
        receipt_key=hmac.new(
            settings.pepper, b"captain-browser-receipt-v1", hashlib.sha256
        ).digest(),
        # The same MCP address the console's downloads use (CAPTAIN_PUBLIC_MCP_URL).
        mcp_url=settings_from_env(env)[0].mcp,
        enrollment=EnrollmentService(
            PgStateStore(engine, ttl_s=900),
            install_state=PgStateStore(engine, ttl_s=INSTALL_TTL_S),
        ),
        enroll_console_url=settings_from_env(env)[0].console,
        native_responses=native,
        claude_hook=claude_hook_config(env),
        native_default_max_output=int(
            env.get("CAPTAIN_RESPONSES_DEFAULT_MAX_OUTPUT", str(DEFAULT_NATIVE_MAX_OUTPUT))
        ),
        # Strict tenants: stop asking the provider for encrypted reasoning (opaque to Captain).
        native_strip_encrypted_reasoning=env.get(
            "CAPTAIN_RESPONSES_STRIP_ENCRYPTED_REASONING", ""
        ).lower()
        in ("1", "true", "yes"),
    )
    return instrument(app, "gateway", env)


def claude_hook_config(env: dict[str, str]) -> ClaudeHookConfig | None:
    """Claude Enterprise inference hooks. Off unless a signing secret is configured.

    CAPTAIN_CLAUDE_HOOK_SECRET (or ..._FILE, a path to a file holding it): the `whsec_...` value
    Anthropic shows once; CAPTAIN_CLAUDE_HOOK_SECRET_PREVIOUS keeps the old one for the minute
    a rotation overlaps. CAPTAIN_CLAUDE_HOOK_TENANT_ID (optional): Anthropic's organisation id.
    People are matched by the same CAPTAIN_ACTOR_MAP_FILE the Claude usage importers use.
    CAPTAIN_CLAUDE_HOOK_FAIL_CLOSED (default on): answer deny when Captain itself cannot decide."""
    secrets: list[str] = []
    for name in ("CAPTAIN_CLAUDE_HOOK_SECRET", "CAPTAIN_CLAUDE_HOOK_SECRET_PREVIOUS"):
        value = env.get(name, "").strip()
        if not value and name == "CAPTAIN_CLAUDE_HOOK_SECRET" and env.get(name + "_FILE"):
            value = Path(env[name + "_FILE"]).read_text(encoding="utf-8").strip()
        if value:
            secrets.append(value)
    if not secrets:
        return None
    require_account("inference-hook", env)  # raises when the account type is not Enterprise
    actor_map = env.get("CAPTAIN_ACTOR_MAP_FILE")
    return ClaudeHookConfig(
        signing_secrets=tuple(secrets),
        tenant_id=env.get("CAPTAIN_CLAUDE_HOOK_TENANT_ID", "").strip() or None,
        actors=json.loads(Path(actor_map).read_text(encoding="utf-8")) if actor_map else {},
        fail_closed=env.get("CAPTAIN_CLAUDE_HOOK_FAIL_CLOSED", "1").lower()
        not in ("0", "false", "no"),
    )


def secret_resolver(env: dict[str, str], secrets: object | None) -> SecretResolver:
    """`env:NAME` from the environment (real env wins over backend/.env); `captain:<id>`
    from the AI keys stored encrypted in Captain, when that is switched on."""
    by_kind: dict[str, SecretResolver] = {"env": EnvSecretResolver(env)}
    if secrets is not None:
        by_kind["captain"] = StoredSecretResolver(secrets)
    return ChainSecretResolver(by_kind)
