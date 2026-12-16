"""Admin API: a company's own policy settings and policy document (ADR-017).

    PUT    /admin/v1/policy/settings             change settings per risk level
    GET    /admin/v1/policy/history              every version, newest first
    POST   /admin/v1/policy/rollback             go back to a version (saved as a new one)
    GET/POST /admin/v1/policy/proposals          drafted changes; POST drafts one
    POST   /admin/v1/policy/proposals/{id}/approve|reject   a second person decides
    GET    /admin/v1/policy/documents            the company's written policy, newest first
    POST   /admin/v1/policy/documents?filename=  upload a new version (the file is the body)
    GET    /admin/v1/policy/documents/{id}       download it
    DELETE /admin/v1/policy/documents/{id}

Changing anything needs `policy:publish` (org admins). Making a check weaker also needs an
approval reference. Every change is written to the evidence ledger.

Lifecycle: with CAPTAIN_POLICY_REVIEW=1 the direct PUT and rollback are refused; a change is
drafted (proposal), approved by a DIFFERENT org admin, then published as the next version.
Rollback never rewrites history: it publishes the old settings as a new version (with review
on, it is drafted like any other change).
"""

# No `from __future__ import annotations`: FastAPI must resolve the local `Actor` alias.
import os
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Annotated, Any
from urllib.parse import quote
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from captain.core.admin import AdminActor
from captain.core.factory import BuiltCore
from captain.core.identity.rbac import Permission, require
from captain.core.policy import company as cp

MAX_DOCUMENT_BYTES = 10_000_000
DOCUMENT_PATH = "/admin/v1/policy/documents"
# extension -> (media type, what a real file of that type starts with)
TYPES = {
    "pdf": ("application/pdf", b"%PDF-"),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", b"PK"),
    "txt": ("text/plain; charset=utf-8", b""),
    "md": ("text/markdown; charset=utf-8", b""),
}
NAMES = {
    "secrets": "passwords and keys", "pii": "personal data", "injection": "prompt attacks",
    "personal_use": "personal requests", "work_only": "non-work requests",
    "approval_scope": "agent approvals", "streaming": "answer checking",
    "max_output_tokens": "longest answer",
}  # fmt: skip


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tiers: dict[str, dict[str, str | int]] = Field(max_length=4)
    reason: str = Field(default="", max_length=500)
    approval_ref: str | None = Field(default=None, max_length=200)


def standard_and_own(built: BuiltCore) -> tuple[dict[str, Any], cp.PolicySettings | None, bool]:
    """(the bundle's standard levels, the company's settings, can they be changed)."""
    reader = getattr(built.core.m.policy, "data", None)
    if reader is None:
        raise HTTPException(
            501, {"error": "NOT_IMPLEMENTED", "message": "policy engine cannot be read"}
        )
    try:
        standard = reader("tiers") or {}
        configurable = reader("configurable") is True
    except Exception as e:  # noqa: BLE001 - surface "OPA unreachable" plainly
        raise HTTPException(503, {"error": "POLICY_UNAVAILABLE", "message": str(e)[:200]}) from e
    return standard, built.infra.policy_settings.latest(), configurable


def _bad(message: str, status: int = 400, error: str = "INVALID") -> HTTPException:
    return HTTPException(status, {"error": error, "message": message})


def install_policy_routes(
    app: FastAPI,
    built: BuiltCore,
    actor_dep: Callable[..., AdminActor],
    record: Callable[[str, dict[str, Any]], object],
    review_required: bool | None = None,
) -> None:
    """`review_required` (default: CAPTAIN_POLICY_REVIEW=1) turns the direct change and
    rollback off: every change is drafted, then approved by a second person."""
    Actor = Annotated[AdminActor, Depends(actor_dep)]
    if review_required is None:
        review_required = os.environ.get("CAPTAIN_POLICY_REVIEW") == "1"

    def _prepare(wanted: dict[str, dict[str, Any]], approval: str | None) -> dict[str, Any]:
        """What saving `wanted` (the partial changes per level) would do. Raises when it
        cannot be done; nothing is written."""
        standard, own, configurable = standard_and_own(built)
        if not configurable:
            raise _bad(
                "The policy bundle in use does not take company settings yet. Ask your "
                "technical team to deploy the current bundle.", 409, "NOT_CONFIGURABLE",
            )  # fmt: skip
        old = cp.merged(standard, own.tiers if own else {})
        full = {t: {**old.get(t, {}), **v} for t, v in wanted.items()} | {
            t: old[t] for t in old if t not in wanted
        }  # fmt: skip
        overrides = cp.overrides_for(standard, full)
        new = cp.merged(standard, overrides)
        changed = [
            (t, k) for t in cp.TIERS for k in cp.SETTINGS
            if old.get(t, {}).get(k) != new.get(t, {}).get(k)
        ]  # fmt: skip
        loosened = cp.weaker(old, new)
        if changed and loosened and not approval:
            what = ", ".join(sorted({NAMES[k] for _, k in loosened}))
            raise _bad(
                f"This makes checks weaker ({what}). Enter the approval reference, for "
                "example a ticket number.", 409, "APPROVAL_REQUIRED",
            )  # fmt: skip
        summary = "; ".join(
            f"{t.replace('TIER_', 'level ')} {NAMES[k]} {old.get(t, {}).get(k)} to "
            f"{new[t].get(k)}" for t, k in changed
        )[:900]  # fmt: skip
        return {"own": own, "overrides": overrides, "changed": changed, "loosened": loosened,
                "summary": summary, "full": full}  # fmt: skip

    def _publish(
        who: str, plan: dict[str, Any], reason: str, approval: str | None, extra: dict[str, Any]
    ) -> int:
        own = plan["own"]
        settings = cp.PolicySettings(
            (own.version if own else 0) + 1, plan["overrides"], who, datetime.now(UTC),
            reason.strip(), approval,
        )  # fmt: skip
        try:
            built.infra.policy_settings.add(settings)
        except ValueError as e:
            raise _bad(str(e), 409, "CONFLICT") from e
        record(who, {"version": settings.version, "change": plan["summary"],
                     "reason": settings.reason, "approval_ref": approval,
                     "weaker": bool(plan["loosened"]), **extra})  # fmt: skip
        if built.core.m.company_policy is not None:
            built.core.m.company_policy.invalidate()
        return settings.version

    def _version() -> int:
        own = built.infra.policy_settings.latest()
        return own.version if own else 0

    def _review_off() -> None:
        if review_required:
            raise _bad(
                "Policy changes need a second person's approval here. Draft the change under "
                "Proposals instead.", 409, "REVIEW_REQUIRED",
            )  # fmt: skip

    @app.put("/admin/v1/policy/settings")
    def change(a: Actor, body: SettingsBody) -> dict[str, Any]:
        require(a.roles, Permission.POLICY_PUBLISH)
        _review_off()
        try:
            wanted = cp.clean(body.tiers)
        except ValueError as e:
            raise _bad(str(e)) from e
        approval = (body.approval_ref or "").strip() or None
        plan = _prepare(wanted, approval)
        if not plan["changed"]:
            own = plan["own"]
            return {"status": "unchanged", "version": own.version if own else 0}
        return {"status": "saved", "version": _publish(a.id, plan, body.reason, approval, {})}

    # ------------------------------------------------------ history and rollback
    @app.get("/admin/v1/policy/history")
    def history(a: Actor) -> dict[str, Any]:
        require(a.roles, Permission.POLICY_READ)
        rows = built.infra.policy_settings.history()
        return {"current": rows[0].version if rows else 0, "review_required": review_required,
                "versions": [
                    {"version": r.version, "changed_by": r.changed_by, "at": r.at.isoformat(),
                     "reason": r.reason, "approval_ref": r.approval_ref, "tiers": r.tiers}
                    for r in rows
                ]}  # fmt: skip

    class RollbackBody(BaseModel):
        model_config = ConfigDict(extra="forbid")

        version: int = Field(ge=0)  # 0 = Captain's standard levels
        reason: str = Field(default="", max_length=500)
        approval_ref: str | None = Field(default=None, max_length=200)

    def _target(version: int) -> dict[str, dict[str, Any]]:
        """The full settings per level as they were at `version`."""
        standard, _, _ = standard_and_own(built)
        if version == 0:
            return {t: dict(v) for t, v in cp.merged(standard, {}).items()}
        found = next((r for r in built.infra.policy_settings.history() if r.version == version),
                     None)  # fmt: skip
        if found is None:
            raise _bad("No such version.", 404, "NOT_FOUND")
        return {t: dict(v) for t, v in cp.merged(standard, found.tiers).items()}

    @app.post("/admin/v1/policy/rollback")
    def rollback(a: Actor, body: RollbackBody) -> dict[str, Any]:
        """Go back to how a version was. Saved as a NEW version; history is never rewritten."""
        require(a.roles, Permission.POLICY_PUBLISH)
        approval = (body.approval_ref or "").strip() or None
        plan = _prepare(_target(body.version), approval)
        if not plan["changed"]:
            return {"status": "unchanged", "version": _version()}
        if review_required:  # a rollback is a change like any other: a second person approves
            reason = body.reason or f"rolled back to version {body.version}"
            return {**_pinfo(_draft(a.id, plan, reason, approval)), "drafted": True}
        v = _publish(a.id, plan, body.reason or f"rolled back to version {body.version}",
                     approval, {"rollback_to": body.version})  # fmt: skip
        return {"status": "saved", "version": v}

    # ----------------------------------------------------------- proposals
    class ProposalBody(BaseModel):
        model_config = ConfigDict(extra="forbid")

        tiers: dict[str, dict[str, str | int]] = Field(max_length=4)
        reason: str = Field(default="", max_length=500)
        approval_ref: str | None = Field(default=None, max_length=200)

    class DecisionBody(BaseModel):
        model_config = ConfigDict(extra="forbid")

        note: str = Field(default="", max_length=500)

    def _pinfo(p: cp.PolicyProposal) -> dict[str, Any]:
        return {"id": p.id, "status": p.status, "reason": p.reason, "approval_ref": p.approval_ref,
                "proposed_by": p.proposed_by, "at": p.at.isoformat(),
                "base_version": p.base_version, "tiers": p.tiers, "decided_by": p.decided_by,
                "decided_at": p.decided_at.isoformat() if p.decided_at else None,
                "decision_note": p.decision_note, "published_version": p.published_version,
                "stale": p.status == "pending" and p.base_version != _version()}  # fmt: skip

    def _draft(
        who: str, plan: dict[str, Any], reason: str, approval: str | None
    ) -> cp.PolicyProposal:
        p = cp.PolicyProposal(uuid4().hex, plan["full"], reason.strip(), approval, who,
                              datetime.now(UTC), _version())  # fmt: skip
        built.infra.policy_proposals.add(p)
        record(who, {"proposal": p.id, "action": "drafted", "change": plan["summary"],
                     "reason": p.reason})  # fmt: skip
        return p

    @app.get("/admin/v1/policy/proposals")
    def proposals(a: Actor) -> list[dict[str, Any]]:
        require(a.roles, Permission.POLICY_READ)
        return [_pinfo(p) for p in built.infra.policy_proposals.list()]

    @app.post("/admin/v1/policy/proposals")
    def propose(a: Actor, body: ProposalBody) -> dict[str, Any]:
        require(a.roles, Permission.POLICY_PUBLISH)
        try:
            wanted = cp.clean(body.tiers)
        except ValueError as e:
            raise _bad(str(e)) from e
        approval = (body.approval_ref or "").strip() or None
        plan = _prepare(wanted, approval)  # refuses what could not be published either
        if not plan["changed"]:
            raise _bad("That is what is in force already.", 409, "UNCHANGED")
        return _pinfo(_draft(a.id, plan, body.reason, approval))

    def _pending(proposal_id: str) -> cp.PolicyProposal:
        p = built.infra.policy_proposals.get(proposal_id)
        if p is None:
            raise _bad("No such proposal.", 404, "NOT_FOUND")
        if p.status != "pending":
            raise _bad(f"It was already {p.status}.", 409, "DECIDED")
        return p

    def _decide(p: cp.PolicyProposal, who: str, status: str, note: str,
                version: int | None = None) -> cp.PolicyProposal:  # fmt: skip
        done = replace(p, status=status, decided_by=who, decided_at=datetime.now(UTC),
                       decision_note=note.strip(), published_version=version)  # fmt: skip
        if not built.infra.policy_proposals.decide(done):
            raise _bad("Someone decided it first.", 409, "DECIDED")
        return done

    @app.post("/admin/v1/policy/proposals/{proposal_id}/approve")
    def approve(a: Actor, proposal_id: str, body: DecisionBody) -> dict[str, Any]:
        """Publish it. Not the person who drafted it, and not after the policy moved on."""
        require(a.roles, Permission.POLICY_PUBLISH)
        p = _pending(proposal_id)
        if p.proposed_by == a.id:
            raise _bad("A second person must approve your draft.", 403, "SAME_PERSON")
        if p.base_version != _version():
            raise _bad("The policy changed after this was drafted. Draft it again.", 409, "STALE")
        plan = _prepare(p.tiers, p.approval_ref)
        if not plan["changed"]:
            _decide(p, a.id, "rejected", "nothing left to change")
            raise _bad("That is what is in force already.", 409, "UNCHANGED")
        v = _publish(a.id, plan, p.reason, p.approval_ref,
                     {"proposal": p.id, "drafted_by": p.proposed_by})  # fmt: skip
        return _pinfo(_decide(p, a.id, "published", body.note, v))

    @app.post("/admin/v1/policy/proposals/{proposal_id}/reject")
    def reject(a: Actor, proposal_id: str, body: DecisionBody) -> dict[str, Any]:
        require(a.roles, Permission.POLICY_PUBLISH)
        p = _pending(proposal_id)
        # The drafter withdrawing their own draft is fine; anyone else rejects it.
        status = "withdrawn" if p.proposed_by == a.id else "rejected"
        done = _decide(p, a.id, status, body.note)
        record(a.id, {"proposal": p.id, "action": status, "drafted_by": p.proposed_by,
                      "reason": done.decision_note})  # fmt: skip
        return _pinfo(done)

    # -------------------------------------------------------------- documents
    def _info(d: cp.PolicyDocument) -> dict[str, Any]:
        return {"id": d.id, "version": d.version, "filename": d.filename, "size": d.size,
                "uploaded_by": d.uploaded_by, "uploaded_at": d.at.isoformat()}  # fmt: skip

    @app.get(DOCUMENT_PATH)
    def documents(a: Actor) -> list[dict[str, Any]]:
        require(a.roles, Permission.USAGE_READ)
        return [_info(d) for d in built.infra.policy_documents.list()]

    @app.post(DOCUMENT_PATH)
    async def upload(
        a: Actor, request: Request, filename: str = Query(min_length=1, max_length=200)
    ) -> dict[str, Any]:
        require(a.roles, Permission.POLICY_PUBLISH)
        name = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
        name = "".join(ch for ch in name if ch.isprintable() and ch != '"')
        kind = TYPES.get(name.rsplit(".", 1)[-1].lower()) if "." in name else None
        if kind is None:
            raise _bad("Upload a PDF, Word (.docx), text or Markdown file.")
        data = await request.body()
        media, magic = kind
        if not data or len(data) > MAX_DOCUMENT_BYTES:
            raise _bad("The file must be between 1 byte and 10 MB.")
        if not data.startswith(magic) or (not magic and b"\0" in data):
            raise _bad("That file is not what its name says it is.")
        store = built.infra.policy_documents
        latest = max((d.version for d in store.list()), default=0)
        doc = cp.PolicyDocument(
            uuid4().hex, latest + 1, name, media, len(data), a.id, datetime.now(UTC)
        )
        store.add(doc, data)
        record(a.id, {"document": name, "action": "uploaded", "version": doc.version})
        return _info(doc)

    @app.get(DOCUMENT_PATH + "/{document_id}")
    def download(a: Actor, document_id: str) -> Response:
        require(a.roles, Permission.USAGE_READ)
        found = built.infra.policy_documents.get(document_id)
        if found is None:
            raise _bad("No such document.", 404, "NOT_FOUND")
        d, data = found
        # Always a download, never shown inside the console's own origin.
        return Response(data, media_type=d.content_type, headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(d.filename)}",
        })  # fmt: skip

    @app.delete(DOCUMENT_PATH + "/{document_id}")
    def remove(a: Actor, document_id: str) -> dict[str, str]:
        require(a.roles, Permission.POLICY_PUBLISH)
        found = built.infra.policy_documents.get(document_id)
        if found is None or not built.infra.policy_documents.delete(document_id):
            raise _bad("No such document.", 404, "NOT_FOUND")
        record(a.id, {"document": found[0].filename, "action": "removed",
                      "version": found[0].version})  # fmt: skip
        return {"status": "removed"}
