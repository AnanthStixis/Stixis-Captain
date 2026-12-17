"""PostgreSQL store for the text of refused requests (ADR-016)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.dialects.postgresql import insert

from captain.core.rejected import RejectedInput
from captain.db import schema as s

T = s.rejected_requests


class PgRejectedStore:
    def __init__(self, engine: Any) -> None:
        self._e = engine

    def put(self, r: RejectedInput) -> None:
        values = {
            "request_id": r.request_id, "principal_id": r.principal_id, "at": r.at,
            "ciphertext": r.ciphertext, "nonce": r.nonce, "wrapped_dek": r.wrapped_dek,
            "expires_at": r.expires_at,
        }  # fmt: skip
        with self._e.begin() as c:
            c.execute(insert(T).values(**values).on_conflict_do_nothing())

    def get(self, request_id: str) -> RejectedInput | None:
        with self._e.connect() as c:
            r = c.execute(select(T).where(T.c.request_id == request_id)).first()
        if r is None:
            return None
        return RejectedInput(
            r.request_id, r.principal_id, r.at, bytes(r.ciphertext), bytes(r.nonce),
            bytes(r.wrapped_dek), r.expires_at,
        )  # fmt: skip

    def delete_for(self, principal_id: str) -> int:
        with self._e.begin() as c:
            return int(c.execute(delete(T).where(T.c.principal_id == principal_id)).rowcount)

    def delete_expired(self, now: datetime, legacy_before: datetime) -> int:
        gone = or_(
            and_(T.c.expires_at.is_not(None), T.c.expires_at < now),
            and_(T.c.expires_at.is_(None), T.c.at < legacy_before),
        )
        with self._e.begin() as c:
            return int(c.execute(delete(T).where(gone)).rowcount)
