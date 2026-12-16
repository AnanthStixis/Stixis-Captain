"""What was sent in a request, so the org admin can see why it was decided as it was (ADR-016).

The only place Captain keeps any request text. Every request, allowed or refused; only the
person's own latest message (or a tool call's arguments), never the AI's answer, and from a
coding tool only the question itself, not the open files it attaches; passwords,
secrets and personal data the detectors find are masked BEFORE storing; encrypted like the
company's AI keys; gone after `days` (default 30) and when the person is erased.

Masking is only as good as the detectors: it cannot promise that no personal detail is
left. If masking fails, nothing is stored.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from captain.core.guardrails.masking import MaskMap
from captain.core.guardrails.service import GuardrailService, apply_redaction
from captain.core.models import ContentRef, GovernanceRequest, RiskTier
from captain.core.secrets_store import KeyWrapper

log = logging.getLogger(__name__)

MAX_WAITING = 200
MAX_CHARS = 8000  # enough to see why; not a transcript


@dataclass(frozen=True)
class RejectedInput:
    request_id: str
    principal_id: str
    at: datetime
    ciphertext: bytes
    nonce: bytes
    wrapped_dek: bytes
    expires_at: datetime | None = None  # None: a row from before per-level retention


class RejectedStore(Protocol):
    def put(self, r: RejectedInput) -> None: ...
    def get(self, request_id: str) -> RejectedInput | None: ...
    def delete_for(self, principal_id: str) -> int: ...
    def delete_expired(self, now: datetime, legacy_before: datetime) -> int:
        """Drop rows past their own `expires_at`, and rows without one older than
        `legacy_before`."""
        ...


class InMemoryRejectedStore:
    def __init__(self) -> None:
        self.rows: dict[str, RejectedInput] = {}

    def put(self, r: RejectedInput) -> None:
        self.rows[r.request_id] = r

    def get(self, request_id: str) -> RejectedInput | None:
        return self.rows.get(request_id)

    def delete_for(self, principal_id: str) -> int:
        return self._drop(lambda r: r.principal_id == principal_id)

    def delete_expired(self, now: datetime, legacy_before: datetime) -> int:
        return self._drop(
            lambda r: r.expires_at < now if r.expires_at is not None else r.at < legacy_before
        )

    def _drop(self, gone: Callable[[RejectedInput], bool]) -> int:
        ids = [k for k, r in list(self.rows.items()) if gone(r)]
        for k in ids:
            self.rows.pop(k, None)
        return len(ids)


# Coding tools wrap the person's question inside a long message that also carries open files,
# settings and system notes. Only the question is kept; the rest is more than an admin needs.
_ASKED = re.compile(r"<(userRequest|user_query)>\s*(.*?)\s*</\1>", re.DOTALL)
_ATTACHED_NOTE = "[The tool also sent open files and other context. It is not kept.]"


def _asked(text: str) -> str:
    found = _ASKED.findall(text)
    if not found:
        return text
    return f"{found[-1][1]}\n\n{_ATTACHED_NOTE}"


def _sent(request: GovernanceRequest) -> str:
    """The person's latest message; else the last content; else the tool call."""
    texts = [c for c in request.contents if c.text is not None]
    own = [c for c in texts if c.role == "user"]
    parts = []
    if request.tool:
        args = json.dumps(request.tool_arguments or {}, ensure_ascii=False, default=str)
        parts.append(f"Tool: {request.tool}\n{args}")
    if own or texts:
        parts.append(_asked((own or texts)[-1].text or ""))
    return "\n".join(parts).strip()


# What the detectors can miss in settings files and logs: a value assigned to a name that says
# it is secret (TOKEN=..., "api_key": "..."), and long random-looking strings. Only used on
# the stored copy: it never changes what is decided about the request.
_NAMED_SECRET = re.compile(
    r"(?P<name>[A-Za-z0-9_.-]*(?:secret|token|passw(?:or)?d|pepper|api[_-]?key|private[_-]?key|"
    r"access[_-]?key|credential|_key)[A-Za-z0-9_.-]*[\"']?\s*[=:]\s*[\"']?)(?P<value>[^\s\"'#,;]{8,})",
    re.IGNORECASE,
)
_LONG_HEX = re.compile(r"\b[0-9a-fA-F]{32,}\b")
_LONG_RANDOM = re.compile(
    r"(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]{32,}(?![A-Za-z0-9_-]))(?=[A-Za-z0-9_-]*\d)"
    r"(?=[A-Za-z0-9_-]*[a-z])(?=[A-Za-z0-9_-]*[A-Z])[A-Za-z0-9_-]{32,}"
)


def scrub_secrets(text: str) -> str:
    text = _NAMED_SECRET.sub(lambda m: f"{m.group('name')}<SECRET>", text)
    text = _LONG_HEX.sub("<SECRET>", text)
    return _LONG_RANDOM.sub("<SECRET>", text)


class RejectedLog:
    def __init__(
        self,
        store: RejectedStore,
        wrapper: KeyWrapper,
        guardrails: GuardrailService,
        days: int = 30,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        background: bool = False,
        tier_days: dict[str, int] | None = None,
    ) -> None:
        self._store = store
        self._wrap = wrapper
        self._guardrails = guardrails
        self.days = days
        # Per risk level (TIER_1..4): days to keep the text; 0 = keep none, metadata only.
        # A level not listed uses `days`.
        self.tier_days = dict(tier_days or {})
        self._now = clock
        # Masking runs every detector: for allowed calls that must not slow the answer.
        self._pool = ThreadPoolExecutor(2, "captain-input-log") if background else None
        self._waiting = 0

    def days_for(self, tier: str | None) -> int:
        return self.tier_days.get(tier, self.days) if tier else self.days

    def longest(self) -> int:
        return max([self.days, *self.tier_days.values()])

    def capture(self, request: GovernanceRequest, tier: str | None = None) -> None:
        """Keep what a request sent. Never raises, and never holds up the call. `tier` is
        the AI use's risk level: it decides how long the text is kept (0: not at all)."""
        if self.days_for(tier) <= 0:
            return
        if self._pool is None:
            self._keep(request, tier)
        elif self._waiting < MAX_WAITING:
            self._waiting += 1
            self._pool.submit(self._keep_then_free, request, tier)
        else:
            log.warning("a request's text was not kept (too many waiting)")

    def _keep_then_free(self, request: GovernanceRequest, tier: str | None) -> None:
        try:
            self._keep(request, tier)
        finally:
            self._waiting -= 1

    def _keep(self, request: GovernanceRequest, tier: str | None = None) -> None:
        try:
            text = self._masked(_sent(request))
            if not text:
                return
            request_id = str(request.request_id)
            dek = AESGCM.generate_key(256)
            nonce = os.urandom(12)
            # The request id is bound in, so a row cannot be moved to another request.
            ct = AESGCM(dek).encrypt(nonce, text.encode(), request_id.encode())
            now = self._now()
            self._store.put(RejectedInput(
                request_id, request.context.principal.id, now, ct, nonce, self._wrap.wrap(dek),
                now + timedelta(days=self.days_for(tier)),
            ))  # fmt: skip
            self.purge()
        except Exception as e:  # noqa: BLE001 - and never log the text
            log.warning("a request's text was not kept (%s)", type(e).__name__)

    def _masked(self, text: str) -> str:
        if not text:
            return ""
        content = (ContentRef(text=text, role="user"),)
        # Strictest tier: every detector runs.
        report = self._guardrails.inspect(content, RiskTier.TIER_1, check_personal_use=False)
        if report.oversize:
            return ""
        masked = scrub_secrets(apply_redaction(content, report.findings, MaskMap())[0].text or "")
        return masked[:MAX_CHARS]

    def read(self, request_id: str) -> dict[str, Any] | None:
        self.purge()
        r = self._store.get(request_id)
        if r is None:
            return None
        dek = self._wrap.unwrap(r.wrapped_dek)
        text = AESGCM(dek).decrypt(r.nonce, r.ciphertext, r.request_id.encode()).decode()
        return {
            "request_id": r.request_id,
            "text": text,
            "stored_at": r.at.isoformat(),
            "expires_at": (r.expires_at or r.at + timedelta(days=self.days)).isoformat(),
        }

    def forget(self, principal_id: str) -> int:
        """Erasure (ADR-005): everything kept from this person."""
        return self._store.delete_for(principal_id)

    def purge(self) -> int:
        now = self._now()
        return self._store.delete_expired(now, now - timedelta(days=self.days))
