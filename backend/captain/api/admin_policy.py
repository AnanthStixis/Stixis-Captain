"""Admin API: a company's own policy settings and policy document (ADR-017).

    PUT    /admin/v1/policy/settings             change settings per risk level
    GET    /admin/v1/policy/documents            the company's written policy, newest first
    POST   /admin/v1/policy/documents?filename=  upload a new version (the file is the body)
    GET    /admin/v1/policy/documents/{id}       download it
    DELETE /admin/v1/policy/documents/{id}

Changing anything needs `policy:publish` (org admins). Making a check weaker also needs an
approval reference. Every change is written to the evidence ledger.
"""

# No `from __future__ import annotations`: FastAPI must resolve the local `Actor` alias.
from collections.abc import Callable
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
) -> None:
    Actor = Annotated[AdminActor, Depends(actor_dep)]

    @app.put("/admin/v1/policy/settings")
    def change(a: Actor, body: SettingsBody) -> dict[str, Any]:
        require(a.roles, Permission.POLICY_PUBLISH)
        standard, own, configurable = standard_and_own(built)
        if not configurable:
            raise _bad(
                "The policy bundle in use does not take company settings yet. Ask your "
                "technical team to deploy the current bundle.", 409, "NOT_CONFIGURABLE",
            )  # fmt: skip
        try:
            wanted = cp.clean(body.tiers)
        except ValueError as e:
            raise _bad(str(e)) from e
        old = cp.merged(standard, own.tiers if own else {})
        overrides = cp.overrides_for(standard, {t: {**old.get(t, {}), **v}
                                                for t, v in wanted.items()} | {
            t: old[t] for t in old if t not in wanted
        })  # fmt: skip
        new = cp.merged(standard, overrides)
        changed = [
            (t, k) for t in cp.TIERS for k in cp.SETTINGS
            if old.get(t, {}).get(k) != new.get(t, {}).get(k)
        ]  # fmt: skip
        if not changed:
            return {"status": "unchanged", "version": own.version if own else 0}
        loosened = cp.weaker(old, new)
        approval = (body.approval_ref or "").strip() or None
        if loosened and not approval:
            what = ", ".join(sorted({NAMES[k] for _, k in loosened}))
            raise _bad(
                f"This makes checks weaker ({what}). Enter the approval reference, for "
                "example a ticket number.", 409, "APPROVAL_REQUIRED",
            )  # fmt: skip
        settings = cp.PolicySettings(
            (own.version if own else 0) + 1, overrides, a.id, datetime.now(UTC),
            body.reason.strip(), approval,
        )  # fmt: skip
        summary = "; ".join(
            f"{t.replace('TIER_', 'level ')} {NAMES[k]} {old.get(t, {}).get(k)} to "
            f"{new[t].get(k)}" for t, k in changed
        )[:900]  # fmt: skip
        try:
            built.infra.policy_settings.add(settings)
        except ValueError as e:
            raise _bad(str(e), 409, "CONFLICT") from e
        record(a.id, {"version": settings.version, "change": summary, "reason": settings.reason,
                      "approval_ref": approval, "weaker": bool(loosened)})  # fmt: skip
        if built.core.m.company_policy is not None:
            built.core.m.company_policy.invalidate()
        return {"status": "saved", "version": settings.version}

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

