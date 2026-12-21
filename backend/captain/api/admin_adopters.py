"""Admin API: adopters, preset downloads and install guides (plan step 4).

    GET /admin/v1/adopters                 catalog + whether each channel was used recently
    GET /admin/v1/downloads/{download_id}  a package or config file preset for this install
    GET /admin/v1/guides/{name}            install-and-test guide (markdown, addresses filled)
    GET /admin/v1/ide/extensions           editors running the Captain extension (latest
                                           report per person and computer)

Which adopters the company chose is part of the company profile (PUT /admin/v1/organization,
field `adopters`). Downloads never contain a key.

Settings (environment): CAPTAIN_PUBLIC_GATEWAY_URL, CAPTAIN_PUBLIC_MCP_URL,
CAPTAIN_PUBLIC_CORE_URL, CAPTAIN_PUBLIC_CONSOLE_URL (how people reach this install),
CAPTAIN_ARTIFACTS_DIR (release packages; default: this repository), CAPTAIN_GUIDES_DIR
(default: docs/guides in this repository).
"""

# No `from __future__ import annotations`: FastAPI must resolve the local `Actor` alias.
import re
from collections import Counter
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse, Response

from captain.api.admin_queries import AdminQueries
from captain.api.adopters import (
    CATALOG,
    DOWNLOAD_IDS,
    REPO_ROOT,
    ArtifactMissingError,
    Urls,
    build_download,
    guide_text,
)
from captain.api.describe import EDITOR_NAMES, IDE_PROBLEMS, who_column
from captain.core.admin import AdminActor
from captain.core.identity.rbac import Permission, require
from captain.envfile import current_env

CALL_TYPES = {"call.allowed", "call.masked", "call.refused", "call.observed", "tool.held",
              "tool.executed"}  # fmt: skip


def settings_from_env(env: Mapping[str, str] | None = None) -> tuple[Urls, Path, Path]:
    e = env if env is not None else current_env()
    d = Urls()
    urls = Urls(
        gateway=(e.get("CAPTAIN_PUBLIC_GATEWAY_URL") or d.gateway).rstrip("/"),
        mcp=(e.get("CAPTAIN_PUBLIC_MCP_URL") or d.mcp).rstrip("/"),
        core=(e.get("CAPTAIN_PUBLIC_CORE_URL") or d.core).rstrip("/"),
        console=(e.get("CAPTAIN_PUBLIC_CONSOLE_URL") or d.console).rstrip("/"),
    )
    artifacts = Path(e.get("CAPTAIN_ARTIFACTS_DIR") or REPO_ROOT)
    guides = Path(e.get("CAPTAIN_GUIDES_DIR") or REPO_ROOT / "docs" / "guides")
    return urls, artifacts, guides


def install_adopter_routes(
    app: FastAPI,
    queries: AdminQueries,
    actor_dep: Callable[..., AdminActor],
    env: Mapping[str, str] | None = None,
    enrollment: Any = None,
) -> None:
    Actor = Annotated[AdminActor, Depends(actor_dep)]
    urls, artifacts, guides = settings_from_env(env)

    def desktop_qa_http() -> bool:
        """Desktop QA only: the downloaded agent may use plain http to a private test server.
        Follows the deployment's existing explicit QA mode (CAPTAIN_PUBLIC_SCHEME=http), or the
        explicit override. Production (https) never gets it, and no other package reads it."""
        e = env if env is not None else current_env()
        return (
            e.get("CAPTAIN_DESKTOP_QA_ALLOW_HTTP") == "1"
            or e.get("CAPTAIN_PUBLIC_SCHEME") == "http"
        )

    @app.get("/admin/v1/adopters")
    def adopters(a: Actor) -> dict[str, Any]:
        require(a.roles, Permission.REGISTER_READ)
        until = datetime.now(UTC)
        seen: Counter[str] = Counter()
        for _cov, channel, _who, n in queries.coverage_counts(
            until - timedelta(days=7), until, CALL_TYPES, {"admin", "security"}
        ):
            seen[str(channel)] += n
        return {
            "urls": {
                "gateway": urls.gateway,
                "mcp": urls.mcp,
                "core": urls.core,
                "console": urls.console,
            },  # fmt: skip
            "items": [
                {
                    "id": x.id,
                    "name": x.name,
                    "group": x.group,
                    "governs": x.governs,
                    "channel": x.channel,
                    "guide": x.guide,
                    "calls_last_7_days": seen.get(x.channel, 0),
                    "channel_shared": sum(1 for y in CATALOG if y.channel == x.channel) > 1,
                    "downloads": [
                        {"id": d.id, "label": d.label, "filename": d.filename, "note": d.note}
                        for d in x.downloads
                    ],
                }  # fmt: skip
                for x in CATALOG
            ],
        }

    def install_models() -> tuple[tuple[str, tuple[str, ...]], ...]:
        """The models an AI use allows (else every model added), for the chat settings file."""
        added = {str(m.get("alias")): m for m in queries.registry("model") if m.get("active", True)}
        picked = {m for e in queries.register_entries() if e.active for m in e.allowed_models}
        names = sorted(picked & added.keys() or picked or added.keys())
        caps = {n: added.get(n, {}).get("capabilities") or () for n in names}
        return tuple((n, tuple(str(c) for c in caps[n])) for n in names)

    @app.get("/admin/v1/downloads/{download_id}")
    def download(a: Actor, download_id: str) -> Response:
        require(a.roles, Permission.REGISTER_READ)
        if download_id not in DOWNLOAD_IDS:
            raise HTTPException(404, {"error": "NOT_FOUND"})
        try:
            data, name, media = build_download(
                download_id, artifacts, urls, install_models(),
                install_token=(
                    enrollment.mint_install_token()
                    if download_id == "desktop-agent" and enrollment is not None
                    else None
                ),
                desktop_qa_http=desktop_qa_http(),
            )  # fmt: skip
        except ArtifactMissingError as e:
            raise HTTPException(
                503, {"error": "NOT_BUILT", "message": f"{e}. Ask your platform team to build "
                                                       "the release packages."},
            ) from e  # fmt: skip
        return Response(
            data, media_type=media,
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )  # fmt: skip

    @app.get("/admin/v1/ide/extensions")
    def ide_extensions(a: Actor, days: int = Query(30, ge=1, le=90)) -> dict[str, Any]:
        """The latest report from each person's editor on each computer (ide.reported).
        Reports reach this list once the ledger worker has sealed them."""
        require(a.roles, Permission.REGISTER_READ)
        # No end time: a report sealed in this same clock tick must still be listed.
        since = datetime.now(UTC) - timedelta(days=days)
        _, rows = queries.events_page(since, None, {"ide.reported"}, None, None, None, 5000, 0)
        latest: dict[tuple[str, str], dict[str, Any]] = {}
        for e in sorted(rows, key=lambda r: r.recorded_at, reverse=True):
            d = e.body.get("details") or {}
            pid = e.body.get("principal_id")
            k = (str(pid), str(d.get("device")))
            if k in latest:
                continue
            problems = [p for p in str(d.get("problems") or "").split(",") if p]
            latest[k] = {
                "who": who_column(pid),
                "editor": EDITOR_NAMES.get(str(d.get("editor")), "Other editor"),
                "editor_version": d.get("editor_version"),
                "extension_version": d.get("extension_version"),
                "problems": [IDE_PROBLEMS.get(p, p) for p in problems],
                "last_report": e.recorded_at.isoformat(),
            }
        items = list(latest.values())
        return {
            "days": days,
            "items": items,
            "versions": dict(Counter(str(i["extension_version"]) for i in items)),
            "with_problems": sum(1 for i in items if i["problems"]),
        }

    @app.get("/admin/v1/guides/{name}", response_class=PlainTextResponse)
    def guide(a: Actor, name: str) -> str:
        require(a.roles, Permission.REGISTER_READ)
        try:
            return guide_text(guides, name, urls)
        except KeyError as e:
            raise HTTPException(404, {"error": "NOT_FOUND"}) from e

    @app.get("/admin/v1/guides/{name}/poster")
    def guide_poster(a: Actor, name: str) -> Response:
        """The thumbnail shown before a guide's video is played."""
        require(a.roles, Permission.REGISTER_READ)
        path = guides / "videos" / f"{name}.jpg"
        if not re.fullmatch(r"[a-z0-9-]{1,40}", name) or not path.is_file():
            raise HTTPException(404, {"error": "NOT_FOUND"})
        return FileResponse(
            path, media_type="image/jpeg", headers={"X-Content-Type-Options": "nosniff"}
        )

    @app.get("/admin/v1/guides/{name}/video")
    def guide_video(a: Actor, name: str) -> Response:
        """The short narrated video for a guide, if one was built (tools/guide-videos)."""
        require(a.roles, Permission.REGISTER_READ)
        path = guides / "videos" / f"{name}.mp4"
        if not re.fullmatch(r"[a-z0-9-]{1,40}", name) or not path.is_file():
            raise HTTPException(404, {"error": "NOT_FOUND"})
        return FileResponse(
            path, media_type="video/mp4", headers={"X-Content-Type-Options": "nosniff"}
        )
