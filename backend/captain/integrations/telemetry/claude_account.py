"""Which Claude account type this Captain is set up for, and what that type can supply.

Anthropic has no API that says what kind of account a key belongs to, so the administrator
states it once: `CAPTAIN_CLAUDE_ACCOUNT_TYPE=personal|team|enterprise`. When it is set,
a Claude source the account type cannot provide is refused at start-up with a clear message,
instead of running and failing on the first request with an unexplained HTTP error. When it
is not set nothing is checked, which is how Captain behaved before this setting existed.

The table below says only what Anthropic's documentation says each plan offers. It decides
nothing about people or prompts: policy stays in the Core and OPA.
"""

from __future__ import annotations

from collections.abc import Mapping

ACCOUNT_TYPES = ("personal", "team", "enterprise")

# Claude surface or vendor source -> the account types that can supply it.
SUPPORT: dict[str, tuple[str, ...]] = {
    # Local UserPromptSubmit hook in the Claude Desktop Code tab / Claude Code: a local feature.
    "code-hook": ("personal", "team", "enterprise"),
    # Anthropic calls Captain before inference (claude.ai chat): Enterprise only, owner-configured.
    "inference-hook": ("enterprise",),
    # Claude Code analytics through an Admin API key: needs an organisation.
    "claude-code": ("team", "enterprise"),
    # Analytics API (read:analytics key, created by the Primary Owner): Enterprise only.
    "claude-work": ("enterprise",),
    "claude-enterprise": ("enterprise",),
    # Compliance API (Compliance Access Key): Enterprise only.
    "claude-compliance": ("enterprise",),
}


def account_type(env: Mapping[str, str]) -> str | None:
    """The configured account type, None when unset. An unknown value is an error, not a guess."""
    raw = env.get("CAPTAIN_CLAUDE_ACCOUNT_TYPE", "").strip().lower()
    if not raw:
        return None
    if raw not in ACCOUNT_TYPES:
        raise ValueError(
            f"CAPTAIN_CLAUDE_ACCOUNT_TYPE must be one of {', '.join(ACCOUNT_TYPES)}, not {raw!r}"
        )
    return raw


def require(kind: str, env: Mapping[str, str]) -> None:
    """Raise ValueError when the configured account type cannot supply `kind`."""
    acct = account_type(env)
    allowed = SUPPORT.get(kind)
    if acct is not None and allowed is not None and acct not in allowed:
        raise ValueError(
            f"{kind} needs a Claude {' or '.join(a.capitalize() for a in allowed)} account, "
            f"but CAPTAIN_CLAUDE_ACCOUNT_TYPE is {acct}"
        )


def supported(acct: str) -> list[str]:
    """What an account type can supply, for documentation and status pages."""
    return sorted(k for k, types in SUPPORT.items() if acct in types)
