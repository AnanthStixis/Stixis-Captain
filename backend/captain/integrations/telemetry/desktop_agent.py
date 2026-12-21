"""Desktop agent v1 (ADR-006): what the Windows agent reports, and how it becomes evidence.

The agent (`desktop/windows/Invoke-CaptainDesktopAgent.ps1`) runs once a day on a managed
machine and sends ONE report: which AI desktop apps are installed or running, and which MCP
servers those apps are configured to use. It is observe-only: it never blocks, never reads
content, never sends file paths, command arguments, environment variables, headers or
tokens. The report format below is closed (unknown fields are refused), so a changed agent
cannot quietly start sending more.

What the evidence can honestly say:
- an app record = "this app was installed / running on this device that day" (inventory,
  OBSERVED). It does not say the app was used, or for what.
- an MCP server not going through Captain = a bypass SIGNAL (BYPASS_DETECTED), never
  proof of use. A local (stdio) server can never be governed by a proxy, so it is always
  reported.

Re-sending the same day's report changes nothing: record ids are per device, item and day.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from datetime import date

from pydantic import BaseModel, ConfigDict, Field

from captain.core.models import Channel, CoverageClass
from captain.integrations.telemetry.base import ObservedRecord

APPS = ("chatgpt", "claude", "cursor", "vscode")  # in scope for v1 (decided 2026-11-26)


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AppSeen(_Closed):
    app: str = Field(pattern="^(chatgpt|claude|cursor|vscode)$")
    installed: bool
    running: bool
    version: str | None = Field(default=None, max_length=40, pattern=r"^[0-9A-Za-z.\-+]*$")


class McpServerSeen(_Closed):
    app: str = Field(pattern="^(claude|cursor|vscode)$")
    server: str = Field(min_length=1, max_length=80)
    transport: str = Field(pattern="^(stdio|http)$")
    remote_host: str | None = Field(default=None, max_length=253, pattern=r"^[0-9A-Za-z.\-:\[\]]*$")


class CodexHookState(_Closed):
    """Whether Captain's Codex hook is really in force on this computer. Yes/no facts only: the
    agent reads the managed Codex requirements file and the hook script's presence and sends
    nothing from them."""

    installed: bool  # the Codex app is on this computer
    script_present: bool  # Captain's hook script is in the managed folder
    hooks_pinned: bool  # requirements.toml forces hooks on (a user cannot switch them off)
    managed_only: bool  # requirements.toml ignores user, project and plugin hooks
    captain_hook_declared: bool  # requirements.toml runs Captain's script for prompts


class ProvisioningState(_Closed):
    """Whether the agent connected Codex Desktop to the gateway, and whether that holds today.
    Yes/no facts and one short error text. The agent does not decide anything about prompts."""

    detected: bool  # Codex is on this computer
    enrolled: bool  # this run obtained the person's own key
    provisioned: bool  # Captain's provider block is in Codex's config
    repaired: bool  # the block had been removed or changed and was put back
    config_routed: bool  # Codex is pointed at the gateway right now
    key_present: bool
    gateway_ok: bool  # the gateway accepted the person's key
    error: str | None = Field(default=None, max_length=120, pattern=r"^[\x20-\x7E]*$")


class ClaudeProvisioningState(_Closed):
    """Whether the agent put Captain's prompt-check hook into Claude Desktop's Code-tab settings,
    and whether that holds today. Yes/no facts and one short error text. The agent decides
    nothing about prompts: the gateway does, per prompt."""

    detected: bool  # Claude Desktop is on this computer
    enrolled: bool  # this run obtained the person's own key
    provisioned: bool  # Captain's hook entry is in the person's Claude settings
    repaired: bool  # the entry had been removed or changed and was put back
    hook_configured: bool  # the entry, the hook script and Captain's address are all in place
    key_present: bool
    gateway_ok: bool  # the gateway accepted the person's key
    error: str | None = Field(default=None, max_length=120, pattern=r"^[\x20-\x7E]*$")


class DesktopReport(_Closed):
    """One device, one user, one day."""

    agent_version: str = Field(max_length=20, pattern=r"^[0-9A-Za-z.\-]+$")
    device: str = Field(pattern="^[0-9a-f]{16,64}$")  # a hash of the machine id, never the name
    user: str = Field(min_length=1, max_length=256)  # UPN or DOMAIN\user; mapped or hashed
    day: date
    os: str = Field(pattern="^windows$")
    apps: list[AppSeen] = Field(default_factory=list, max_length=len(APPS))
    mcp_servers: list[McpServerSeen] = Field(default_factory=list, max_length=200)
    codex: CodexHookState | None = None  # absent from agents older than 1.1.0
    provisioning: ProvisioningState | None = None  # absent from agents older than 1.2.0
    claude_provisioning: ClaudeProvisioningState | None = None  # absent before agent 1.3.0


def _id(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:24]


def records_from_report(r: DesktopReport, captain_hosts: Iterable[str]) -> tuple[
    list[ObservedRecord], int
]:  # fmt: skip
    """(records to write, MCP servers that correctly go through Captain)."""
    hosts = {h.lower() for h in captain_hosts}
    day = r.day.isoformat()
    out: list[ObservedRecord] = []
    for a in r.apps:
        if not (a.installed or a.running):
            continue
        out.append(
            ObservedRecord(
                "desktop:inventory",
                f"{_id(r.device, a.app)}|{day}",
                r.day,
                r.user,
                facts={"app": a.app, "installed": a.installed, "running": a.running,
                       "version": a.version, "device": r.device[:16],
                       "agent_version": r.agent_version},
                coverage=CoverageClass.OBSERVED,
                channel=Channel.DESKTOP,
            )
        )  # fmt: skip
    via_captain = 0
    for s in r.mcp_servers:
        if s.transport == "http" and (s.remote_host or "").lower() in hosts:
            via_captain += 1
            continue
        out.append(
            ObservedRecord(
                "desktop:mcp-config",
                f"{_id(r.device, s.app, s.server)}|{day}",
                r.day,
                r.user,
                facts={"app": s.app, "server": s.server, "transport": s.transport,
                       "remote_host": s.remote_host, "via_captain": False,
                       "device": r.device[:16], "agent_version": r.agent_version},
                coverage=CoverageClass.BYPASS_DETECTED,
                channel=Channel.DESKTOP,
            )
        )  # fmt: skip
    if r.codex is not None and r.codex.installed:
        c = r.codex
        enforced = (
            c.script_present and c.hooks_pinned and c.managed_only and c.captain_hook_declared
        )
        out.append(
            ObservedRecord(
                "desktop:codex-hook",
                f"{_id(r.device, 'codex-hook')}|{day}",
                r.day,
                r.user,
                facts={"app": "codex", "enforced": enforced, "script_present": c.script_present,
                       "hooks_pinned": c.hooks_pinned, "managed_only": c.managed_only,
                       "captain_hook_declared": c.captain_hook_declared,
                       "device": r.device[:16], "agent_version": r.agent_version},
                coverage=CoverageClass.OBSERVED if enforced else CoverageClass.BYPASS_DETECTED,
                channel=Channel.DESKTOP,
            )
        )  # fmt: skip
    if r.provisioning is not None and r.provisioning.detected:
        p = r.provisioning
        routed = p.config_routed and p.key_present and p.gateway_ok
        out.append(
            ObservedRecord(
                "desktop:codex-routing",
                f"{_id(r.device, 'codex-routing')}|{day}",
                r.day,
                r.user,
                # DETECTIVE: a daily look at the configuration. It does not prevent a person
                # from editing it, and says nothing about any single request.
                facts={"app": "codex", "routed_config_ok": routed, "enrolled": p.enrolled,
                       "repaired": p.repaired, "config_routed": p.config_routed,
                       "key_present": p.key_present, "gateway_ok": p.gateway_ok,
                       "error": p.error, "enforcement": "config_check",
                       "device": r.device[:16], "agent_version": r.agent_version},
                coverage=CoverageClass.OBSERVED if routed else CoverageClass.BYPASS_DETECTED,
                channel=Channel.DESKTOP,
            )
        )  # fmt: skip
    if r.claude_provisioning is not None and r.claude_provisioning.detected:
        c2 = r.claude_provisioning
        ok = c2.hook_configured and c2.key_present and c2.gateway_ok
        out.append(
            ObservedRecord(
                "desktop:claude-hook",
                f"{_id(r.device, 'claude-hook')}|{day}",
                r.day,
                r.user,
                # DETECTIVE: a daily look at the settings. It does not prevent a person from
                # editing them, and says nothing about any single prompt. Only the Code tab runs
                # local hooks; the Chat and Cowork tabs are not covered by this check.
                facts={"app": "claude", "hook_config_ok": ok, "enrolled": c2.enrolled,
                       "repaired": c2.repaired, "hook_configured": c2.hook_configured,
                       "key_present": c2.key_present, "gateway_ok": c2.gateway_ok,
                       "error": c2.error, "enforcement": "config_check",
                       "device": r.device[:16], "agent_version": r.agent_version},
                coverage=CoverageClass.OBSERVED if ok else CoverageClass.BYPASS_DETECTED,
                channel=Channel.DESKTOP,
            )
        )  # fmt: skip
    return out, via_captain
