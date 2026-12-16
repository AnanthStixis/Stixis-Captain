"""PostgreSQL stores for a company's policy settings and documents (ADR-017)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from captain.core.policy.company import PolicyDocument, PolicyProposal, PolicySettings
from captain.db import schema as s

S = s.policy_settings
D = s.policy_documents
P = s.policy_proposals
_INFO = (D.c.id, D.c.version, D.c.filename, D.c.content_type, D.c.size, D.c.uploaded_by, D.c.at)


class PgPolicySettings:
    def __init__(self, engine: Any) -> None:
        self._e = engine

    def latest(self) -> PolicySettings | None:
        with self._e.connect() as c:
            r = c.execute(select(S).order_by(S.c.version.desc()).limit(1)).first()
        if r is None:
            return None
        return PolicySettings(
            r.version, dict(r.tiers), r.changed_by, r.at, r.reason, r.approval_ref
        )

    def add(self, p: PolicySettings) -> None:
        try:
            with self._e.begin() as c:
                c.execute(insert(S).values(
                    version=p.version, tiers=p.tiers, changed_by=p.changed_by, at=p.at,
                    reason=p.reason, approval_ref=p.approval_ref,
                ))  # fmt: skip
        except IntegrityError as e:
            raise ValueError("the policy was changed by someone else; reload and try again") from e

    def history(self) -> list[PolicySettings]:
        with self._e.connect() as c:
            rows = c.execute(select(S).order_by(S.c.version.desc())).all()
        return [
            PolicySettings(r.version, dict(r.tiers), r.changed_by, r.at, r.reason, r.approval_ref)
            for r in rows
        ]


class PgPolicyProposals:
    def __init__(self, engine: Any) -> None:
        self._e = engine

    @staticmethod
    def _one(r: Any) -> PolicyProposal:
        return PolicyProposal(
            r.id,
            dict(r.tiers),
            r.reason,
            r.approval_ref,
            r.proposed_by,
            r.at,
            r.base_version,
            r.status,
            r.decided_by,
            r.decided_at,
            r.decision_note,
            r.published_version,
        )

    def add(self, p: PolicyProposal) -> None:
        with self._e.begin() as c:
            c.execute(insert(P).values(
                id=p.id, tiers=p.tiers, reason=p.reason, approval_ref=p.approval_ref,
                proposed_by=p.proposed_by, at=p.at, base_version=p.base_version,
                status=p.status, decision_note=p.decision_note,
            ))  # fmt: skip

    def get(self, proposal_id: str) -> PolicyProposal | None:
        with self._e.connect() as c:
            r = c.execute(select(P).where(P.c.id == proposal_id)).first()
        return None if r is None else self._one(r)

    def list(self) -> list[PolicyProposal]:
        with self._e.connect() as c:
            rows = c.execute(select(P).order_by(P.c.at.desc()).limit(200)).all()
        return [self._one(r) for r in rows]

    def decide(self, p: PolicyProposal) -> bool:
        with self._e.begin() as c:
            done = c.execute(
                update(P).where(P.c.id == p.id, P.c.status == "pending").values(
                    status=p.status, decided_by=p.decided_by, decided_at=p.decided_at,
                    decision_note=p.decision_note, published_version=p.published_version,
                )
            ).rowcount  # fmt: skip
        return bool(done)


class PgPolicyDocuments:
    def __init__(self, engine: Any) -> None:
        self._e = engine

    def list(self) -> list[PolicyDocument]:
        with self._e.connect() as c:
            rows = c.execute(select(*_INFO).order_by(D.c.version.desc())).all()
        return [PolicyDocument(*r) for r in rows]

    def get(self, document_id: str) -> tuple[PolicyDocument, bytes] | None:
        with self._e.connect() as c:
            r = c.execute(select(*_INFO, D.c.data).where(D.c.id == document_id)).first()
        return None if r is None else (PolicyDocument(*r[:-1]), bytes(r.data))

    def add(self, d: PolicyDocument, data: bytes) -> None:
        with self._e.begin() as c:
            c.execute(insert(D).values(
                id=d.id, version=d.version, filename=d.filename, content_type=d.content_type,
                size=d.size, uploaded_by=d.uploaded_by, at=d.at, data=data,
            ))  # fmt: skip

    def delete(self, document_id: str) -> bool:
        with self._e.begin() as c:
            return bool(c.execute(delete(D).where(D.c.id == document_id)).rowcount)
