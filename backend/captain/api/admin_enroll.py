"""Console side of desktop enrollment: the signed-in person approves the code their computer is
showing, and their OWN key is issued for it (see captain.api.enroll)."""

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from captain.api.enroll import (
    DESKTOP_APPLICATION_ID,
    EnrollConfig,
    EnrollError,
    EnrollmentService,
    config_from_person_keys,
)
from captain.core.admin import AdminActor, AdminService
from captain.core.context.service import Application, Project
from captain.core.factory import BuiltCore
from captain.core.identity.rbac import Permission, require


class CodeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=20)


def install_enroll_routes(
    app: FastAPI,
    built: BuiltCore,
    admin: AdminService,
    actor_dep: Callable[..., AdminActor],
    enrollment: EnrollmentService,
    config: EnrollConfig | None,
) -> None:
    Actor = Annotated[AdminActor, Depends(actor_dep)]

    def need_person(a: AdminActor) -> None:
        require(a.roles, Permission.DESKTOP_ENROLL)

    def need_config(person_id: str) -> EnrollConfig:
        # The administrator's explicit settings win (backward compatible). Otherwise the person's
        # own existing key says which register entry the company authorised for them.
        if config is not None:
            return config
        from datetime import UTC, datetime

        found = config_from_person_keys(
            built.infra.identity_store.keys_for_principal(person_id), datetime.now(UTC)
        )
        if found is None:
            raise HTTPException(
                503,
                {
                    "error": "ENROLL_NOT_SET_UP",
                    "message": "Desktop enrollment is not set up for you yet. Ask your "
                    "administrator to issue you a Captain key once, or to set the enrollment "
                    "register entry.",
                },
            )
        return found

    def issue(person_id: str, cfg: EnrollConfig, label: str) -> str:
        ctx = built.infra.context_store
        owner = built.infra.identity_store.get_principal(person_id)
        if owner is None or not owner.active:
            raise HTTPException(
                403,
                {
                    "error": "NOT_A_PERSON",
                    "message": "Your account is not set up in Captain. Ask your administrator.",
                },
            )
        if ctx.project(cfg.project_id) is None:
            ctx.put_project(Project(cfg.project_id, owner.org_id, cfg.project_id))
        app_id = DESKTOP_APPLICATION_ID
        if ctx.application(app_id) is None:
            ctx.put_application(
                Application(app_id, cfg.project_id, cfg.register_id, "Codex Desktop")
            )
        from datetime import timedelta

        try:
            issued = admin.issue_own_key(
                person_id, cfg.register_id, cfg.project_id, app_id, cfg.environment,
                timedelta(days=cfg.ttl_days) if cfg.ttl_days else None, label,
            )  # fmt: skip
        except ValueError as e:
            raise HTTPException(403, {"error": "NOT_A_PERSON", "message": str(e)}) from e
        return issued.raw_key

    @app.get("/admin/v1/desktop/enroll/preview")
    def preview(a: Actor, code: str) -> dict[str, Any]:
        need_person(a)
        need_config(a.id)
        try:
            return {**enrollment.preview(code), "person": a.id}
        except EnrollError as e:
            raise HTTPException(e.status, {"error": e.code, "message": e.message}) from e

    @app.post("/admin/v1/desktop/enroll/approve")
    def approve(a: Actor, body: CodeBody) -> dict[str, Any]:
        need_person(a)
        cfg = need_config(a.id)
        try:
            return enrollment.approve(body.code, a.id, cfg, issue)
        except EnrollError as e:
            raise HTTPException(e.status, {"error": e.code, "message": e.message}) from e

    @app.post("/admin/v1/desktop/enroll/deny")
    def deny(a: Actor, body: CodeBody) -> dict[str, str]:
        need_person(a)
        need_config(a.id)
        try:
            enrollment.deny(body.code)
        except EnrollError as e:
            raise HTTPException(e.status, {"error": e.code, "message": e.message}) from e
        return {"status": "denied"}
