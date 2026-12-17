"""Password hashing for console sign-in (Stixis staff).

Salted scrypt from the standard library; the stored text carries its own parameters, so they
can be raised later and old hashes still verify. Nothing here logs or returns a password.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

MIN_LENGTH = 6
MAX_LENGTH = 128  # bounds the work an attacker can make a sign-in do

_N, _R, _P = 2**14, 8, 1
_KEY_LEN = 32


def password_problem(password: str) -> str | None:
    """Why a password is not acceptable, in words for the person; None when it is fine."""
    if len(password) < MIN_LENGTH:
        return f"the password must be at least {MIN_LENGTH} characters"
    if len(password) > MAX_LENGTH:
        return f"the password must be at most {MAX_LENGTH} characters"
    if password.strip() != password:
        return "the password must not start or end with a space"
    if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        return "the password needs at least one letter and one number"
    return None


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _derive(password: str, salt: bytes, n: int, r: int, p: int, length: int) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=length, maxmem=128 * n * r * 2
    )


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    key = _derive(password, salt, _N, _R, _P, _KEY_LEN)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(key)}"


def verify_password(password: str, stored: str | None) -> bool:
    """True only for the right password. A missing or unreadable hash still costs the same
    work, so the answer does not tell whether the person exists."""
    try:
        if not stored:
            raise ValueError
        scheme, n, r, p, salt, key = stored.split("$")
        if scheme != "scrypt":
            raise ValueError
        expected = base64.b64decode(key)
        got = _derive(
            password[: MAX_LENGTH + 1],
            base64.b64decode(salt), int(n), int(r), int(p), len(expected),
        )  # fmt: skip
        return hmac.compare_digest(got, expected)
    except (ValueError, TypeError):
        _derive(password[: MAX_LENGTH + 1], b"\0" * 16, _N, _R, _P, _KEY_LEN)
        return False
