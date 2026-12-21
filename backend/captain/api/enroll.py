"""Desktop enrollment: how a person's own Captain key reaches their computer without anyone
typing, copying or pasting a key.

The device-code pattern. The agent on the computer asks to enroll and gets a short code to
show the person; the person signs in to the Captain console with the company's usual sign-in
and approves the code; the agent then receives THEIR key.

Safety properties (each is tested):
- The key is issued for the person who approved, never for whoever started the request, and
  with the register entry, project and lifetime the ADMINISTRATOR configured.
- The key is never stored. It is encrypted to a public key the agent made for this request
  (RSA-OAEP, the private half never leaves the computer), so the database only ever holds
  ciphertext that nothing but that agent can open, and it is handed over once.
- A request expires after ten minutes, is approved at most once and is picked up at most once.
- Codes are random, not guessable, and only a hash of each is stored.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from captain.api.state import StateStore
from captain.core.models import Environment

ENROLL_KIND = "enroll"
CODE_KIND = "enroll_code"
INSTALL_KIND = "install_token"
TTL_S = 600
# How long a downloaded desktop agent may start enrollment. The token only lets the agent ASK; a
# signed-in person still has to approve, so a leaked package cannot obtain anyone's key.
INSTALL_TTL_S = 7 * 24 * 3600
POLL_INTERVAL_S = 5
# The application every desktop-enrolled key belongs to. The gateway uses it to serve these keys
# the native Responses API (Codex Desktop); no other integration is affected.
DESKTOP_APPLICATION_ID = "codex-desktop"
APPS = ("codex", "claude")  # extended by adding an app here and a provisioner in the desktop agent
# No 0/O, 1/I/L: a code is read off a screen and typed into a page.
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
MIN_RSA_BITS = 2048


class EnrollError(Exception):
    def __init__(self, message: str, code: str = "ENROLL_INVALID", status: int = 400) -> None:
        super().__init__(message)
        self.message, self.code, self.status = message, code, status


@dataclass(frozen=True)
class EnrollConfig:
    """Set by the administrator (environment variables), never by the person enrolling."""

    register_id: str
    project_id: str = "general"
    environment: Environment = Environment.PRODUCTION
    ttl_days: int | None = 90

    @staticmethod
    def from_env(env: dict[str, str]) -> EnrollConfig | None:
        rid = env.get("CAPTAIN_ENROLL_REGISTER_ID", "").strip()
        if not rid:
            return None  # not set up: enrollment is refused, never guessed
        days = env.get("CAPTAIN_ENROLL_TTL_DAYS", "90").strip()
        return EnrollConfig(
            register_id=rid,
            project_id=env.get("CAPTAIN_ENROLL_PROJECT_ID", "general").strip() or "general",
            environment=Environment(env.get("CAPTAIN_ENROLL_ENVIRONMENT", "PRODUCTION").upper()),
            ttl_days=int(days) if days and days != "0" else None,
        )


def config_from_person_keys(keys: list[Any], now: Any) -> EnrollConfig | None:
    """When the administrator set no enrollment settings, use what the company ALREADY
    authorised for this person: the register entry, project and environment of their own newest
    usable key (the one issued for their browser, editor or API use). Keys bound to the API or
    SDK for inspection exemption and keys that belong to a service are never copied."""
    usable = [k for k in keys if k.is_usable(now) and k.channel is None]
    if not usable:
        return None
    k = max(usable, key=lambda x: x.created_at)
    return EnrollConfig(
        register_id=k.register_id, project_id=k.project_id, environment=k.environment
    )


def _h(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


def _b64(v: str, field_name: str) -> int:
    try:
        return int.from_bytes(base64.b64decode(v, validate=True), "big")
    except Exception as e:
        raise EnrollError(f"public_key.{field_name} is not valid base64") from e


def _public_key(pub: dict[str, str]) -> rsa.RSAPublicKey:
    n, e = _b64(pub.get("n", ""), "n"), _b64(pub.get("e", ""), "e")
    if n.bit_length() < MIN_RSA_BITS or e not in (3, 17, 65537):
        raise EnrollError("the public key is too weak")
    return rsa.RSAPublicNumbers(e, n).public_key()


def _user_code() -> str:
    raw = "".join(secrets.choice(_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def normalise_code(code: str) -> str:
    c = "".join(ch for ch in code.upper() if ch.isalnum())
    return f"{c[:4]}-{c[4:]}" if len(c) == 8 else ""


class EnrollmentService:
    def __init__(
        self,
        state: StateStore,
        clock: Callable[[], float] = time.time,
        install_state: StateStore | None = None,
    ) -> None:
        self._s = state
        self._now = clock
        # Install tokens live longer than a ten-minute code, so they may use a longer-lived store.
        self._i = install_state if install_state is not None else state

    # --------------------------------------------------- the downloaded agent
    def mint_install_token(self) -> str:
        """A token for ONE downloaded agent package. Only a hash is stored."""
        token = "cin_" + secrets.token_urlsafe(24)
        self._i.put(INSTALL_KIND, _h(token), "agent", {"at": self._now()})
        return token

    def install_token_ok(self, token: str) -> bool:
        if not token.startswith("cin_") or len(token) > 100:
            return False
        doc = self._i.get(INSTALL_KIND, _h(token), "agent")
        return doc is not None and self._now() - float(doc.get("at", 0)) <= INSTALL_TTL_S

    # ------------------------------------------------------------- the agent
    def start(self, app: str, public_key: dict[str, str], label: str = "") -> dict[str, Any]:
        if app not in APPS:
            raise EnrollError(f"app must be one of: {', '.join(APPS)}")
        _public_key(public_key)  # refused now, not when someone approves
        device = secrets.token_urlsafe(32)
        code = _user_code()
        doc = {
            "app": app,
            "pub": {"n": public_key["n"], "e": public_key["e"]},
            "label": label[:60],
            "at": self._now(),
            "status": "pending",
            "code": _h(code),
        }
        self._s.put(ENROLL_KIND, _h(device), "agent", doc)
        self._s.put(CODE_KIND, _h(code), "agent", {"device": _h(device)})
        return {
            "device_code": device,
            "user_code": code,
            "expires_in": TTL_S,
            "interval": POLL_INTERVAL_S,
        }

    def poll(self, device_code: str) -> dict[str, Any]:
        key = _h(device_code)
        doc = self._s.get(ENROLL_KIND, key, "agent")
        if doc is None or self._expired(doc):
            if doc is not None:
                self._forget(key, doc)
            return {"status": "expired"}
        if doc["status"] == "pending":
            return {"status": "pending"}
        self._forget(key, doc)  # delivered once, then gone
        if doc["status"] == "denied":
            return {"status": "denied"}
        return {"status": "approved", "encrypted_key": doc["cipher"], "app": doc["app"]}

    # ------------------------------------------------------------ the person
    def preview(self, user_code: str) -> dict[str, Any]:
        """What the approval page shows before the person approves."""
        _, doc = self._find(user_code)
        return {"app": doc["app"], "label": doc["label"]}

    def approve(
        self,
        user_code: str,
        person_id: str,
        config: EnrollConfig,
        issue: Callable[[str, EnrollConfig, str], str],
    ) -> dict[str, Any]:
        """`issue(person_id, config, label)` returns a NEW raw key for that person. It is
        encrypted for the agent and never stored or logged."""
        dkey, doc = self._find(user_code)
        # One approval per code, even when two are sent at once: a second would issue a key
        # nobody receives.
        if not self._s.claim("enroll_lock", dkey, "agent", {}):
            raise EnrollError("That code is already being approved.", "ENROLL_CODE_INVALID", 409)
        try:
            label = f"{doc['app']} on {doc['label']}".strip()[:100]
            raw = issue(person_id, config, label)
            cipher = _public_key(doc["pub"]).encrypt(
                raw.encode(),
                padding.OAEP(mgf=padding.MGF1(hashes.SHA1()), algorithm=hashes.SHA1(), label=None),  # noqa: S303 - the only OAEP hash .NET Framework (Windows PowerShell 5.1) can open
            )
            del raw
            doc = {**doc, "status": "approved", "cipher": base64.b64encode(cipher).decode()}
            self._s.put(ENROLL_KIND, dkey, "agent", doc)
            self._s.delete(CODE_KIND, _h(normalise_code(user_code)))
        except Exception:
            self._s.delete("enroll_lock", dkey)
            raise
        return {"approved": True, "app": doc["app"]}

    def deny(self, user_code: str) -> None:
        dkey, doc = self._find(user_code)
        self._s.put(ENROLL_KIND, dkey, "agent", {**doc, "status": "denied"})
        self._s.delete(CODE_KIND, _h(normalise_code(user_code)))

    # --------------------------------------------------------------- helpers
    def _expired(self, doc: dict[str, Any]) -> bool:
        return self._now() - float(doc.get("at", 0)) > TTL_S

    def _forget(self, dkey: str, doc: dict[str, Any]) -> None:
        self._s.delete(ENROLL_KIND, dkey)
        self._s.delete("enroll_lock", dkey)
        self._s.delete(CODE_KIND, str(doc.get("code", "")))

    def _find(self, user_code: str) -> tuple[str, dict[str, Any]]:
        code = normalise_code(user_code)
        idx = self._s.get(CODE_KIND, _h(code), "agent") if code else None
        doc = self._s.get(ENROLL_KIND, idx["device"], "agent") if idx else None
        if doc is None or self._expired(doc) or doc["status"] != "pending":
            raise EnrollError(
                "That code is wrong, already used or expired. Start again on your computer.",
                "ENROLL_CODE_INVALID",
                404,
            )
        return str(idx["device"]) if idx else "", doc
