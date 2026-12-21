"""Desktop agent v1 (ADR-006): the gateway endpoint that receives the Windows agent's daily
report. Observe-only metadata; a closed report format; idempotent per device and day."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from captain.core.ledger.service import InMemoryLedgerStore
from captain.core.models import AutonomyLevel, PrincipalType, RiskTier
from captain.devprovider import mock_transport
from captain.integrations.api_gateway.app import create_gateway_app
from captain.integrations.api_gateway.provider import OpenAICompatibleClient
from captain.integrations.telemetry.desktop_agent import DesktopReport, records_from_report
from tests.conftest import make_context
from tests.harness.adapters import CaptainCoreHarness
from tests.unit.test_gateway import FixedSecrets

REPORT: dict[str, Any] = {
    "agent_version": "1.0.0",
    "device": "3f9a0c1e5b7d4e8a",
    "user": "ravi@corp.example",
    "day": "2026-11-26",
    "os": "windows",
    "apps": [
        {"app": "vscode", "installed": True, "running": True, "version": "1.107.0"},
        {"app": "claude", "installed": True, "running": False},
        {"app": "chatgpt", "installed": False, "running": False},
    ],
    "mcp_servers": [
        {"app": "vscode", "server": "captain", "transport": "http", "remote_host": "captain.corp"},
        {"app": "claude", "server": "filesystem", "transport": "stdio"},
        {
            "app": "cursor",
            "server": "jira",
            "transport": "http",
            "remote_host": "mcp.atlassian.com",
        },
    ],
}


def rig(
    role: str | None = "desktop-agent",
) -> tuple[CaptainCoreHarness, TestClient, dict[str, str]]:
    h = CaptainCoreHarness()
    h.register_key("agent", make_context("desktop-fleet", RiskTier.TIER_3, AutonomyLevel.A1,
                                         PrincipalType.SERVICE_ACCOUNT))  # fmt: skip
    ids = h.built.infra.identity_store
    p = ids.get_principal("desktop-fleet")
    assert p is not None
    ids.put_principal(replace(p, roles=frozenset({role} if role else set())))
    app = create_gateway_app(
        h.core,
        OpenAICompatibleClient(FixedSecrets(), transport=mock_transport()),
        captain_hosts=("captain.corp",),
        desktop_actors={"ravi@corp.example": "ravi"},
    )
    return h, TestClient(app), {"Authorization": f"Bearer {h._keys['agent']}"}  # noqa: SLF001


def ledger(h: CaptainCoreHarness) -> list[dict[str, Any]]:
    store = h.built.infra.ledger_store
    assert isinstance(store, InMemoryLedgerStore)
    return [b for (_p, _t, b) in store.outbox.values()]


def test_report_becomes_inventory_and_bypass_evidence() -> None:
    h, c, hdr = rig()
    r = c.post("/v1/desktop/report", headers=hdr, json=REPORT)
    assert r.status_code == 200, r.text
    # 2 apps present (chatgpt is neither installed nor running), 2 bypasses, 1 via Captain
    assert r.json() == {"recorded": 4, "apps": 2, "bypass_signals": 2, "via_captain": 1}
    events = [b for b in ledger(h) if b["event_type"] == "call.observed"]
    assert {e["channel"] for e in events} == {"DESKTOP"}
    bypass = [e for e in events if e["coverage"] == "BYPASS_DETECTED"]
    assert {e["details"]["v_server"] for e in bypass} == {"filesystem", "jira"}
    assert all(e["principal_id"] == "ravi" for e in events)  # mapped user, not the UPN


def test_resending_the_same_day_changes_nothing() -> None:
    h, c, hdr = rig()
    c.post("/v1/desktop/report", headers=hdr, json=REPORT)
    c.post("/v1/desktop/report", headers=hdr, json=REPORT)
    ids = [b["event_id"] for b in ledger(h) if b["event_type"] == "call.observed"]
    assert len(ids) == len(set(ids)) == 4  # same event ids: the ledger keeps one of each


def test_unmapped_user_is_hashed_never_named() -> None:
    h, c, hdr = rig()
    c.post("/v1/desktop/report", headers=hdr, json={**REPORT, "user": "CORP\\meera"})
    text = json.dumps(ledger(h))
    assert "meera" not in text and "vendor-unmapped:" in text


@pytest.mark.parametrize(
    "change",
    [
        {"apps": [{"app": "vscode", "installed": True, "running": True, "path": "C:\\x"}]},
        {
            "mcp_servers": [
                {
                    "app": "claude",
                    "server": "fs",
                    "transport": "stdio",
                    "args": ["--root", "C:\\Users\\ravi"],
                }
            ]
        },  # fmt: skip
        {"hostname": "RAVI-LAPTOP"},
        {"device": "RAVI-LAPTOP"},
        {"apps": [{"app": "notepad", "installed": True, "running": True}]},
    ],
)
def test_the_report_format_is_closed(change: dict[str, Any]) -> None:
    """A changed agent cannot quietly send more: unknown fields, a machine name, paths or
    arguments are refused, and nothing is recorded."""
    h, c, hdr = rig()
    r = c.post("/v1/desktop/report", headers=hdr, json={**REPORT, **change})
    assert r.status_code == 422
    assert not [b for b in ledger(h) if b["event_type"] == "call.observed"]


def test_only_desktop_agent_keys_may_report() -> None:
    h, c, hdr = rig(role=None)
    r = c.post("/v1/desktop/report", headers=hdr, json=REPORT)
    assert r.status_code == 403
    assert c.post("/v1/desktop/report", json=REPORT).status_code == 401


def test_records_from_report_counts_captain_hosts_case_insensitively() -> None:
    rep = DesktopReport.model_validate(REPORT)
    recs, via = records_from_report(rep, ["CAPTAIN.CORP"])
    assert via == 1 and len(recs) == 4


CODEX_ENFORCED = {
    "installed": True, "script_present": True, "hooks_pinned": True,
    "managed_only": True, "captain_hook_declared": True,
}  # fmt: skip


def codex_events(h: CaptainCoreHarness) -> list[dict[str, Any]]:
    return [b for b in ledger(h) if b.get("register_id", "").endswith("desktop:codex-hook")]


def test_codex_hook_in_force_is_recorded_as_observed() -> None:
    h, c, hdr = rig()
    r = c.post("/v1/desktop/report", headers=hdr, json={**REPORT, "codex": CODEX_ENFORCED})
    assert r.status_code == 200, r.text
    assert r.json()["codex_hook_enforced"] is True
    (e,) = codex_events(h)
    assert e["coverage"] == "OBSERVED" and e["details"]["v_enforced"] is True


@pytest.mark.parametrize(
    "missing", ["script_present", "hooks_pinned", "managed_only", "captain_hook_declared"]
)
def test_any_missing_part_of_the_codex_hook_is_a_bypass(missing: str) -> None:
    h, c, hdr = rig()
    codex = {**CODEX_ENFORCED, missing: False}
    r = c.post("/v1/desktop/report", headers=hdr, json={**REPORT, "codex": codex})
    assert r.json()["codex_hook_enforced"] is False
    (e,) = codex_events(h)
    assert e["coverage"] == "BYPASS_DETECTED"


def test_codex_not_installed_or_not_reported_adds_nothing() -> None:
    h, c, hdr = rig()
    off = {**CODEX_ENFORCED, "installed": False}
    assert (
        "codex_hook_enforced"
        not in c.post("/v1/desktop/report", headers=hdr, json={**REPORT, "codex": off}).json()
    )
    assert (
        "codex_hook_enforced" not in c.post("/v1/desktop/report", headers=hdr, json=REPORT).json()
    )
    assert codex_events(h) == []


def _prov(**kw: Any) -> dict[str, Any]:
    base = {"detected": True, "enrolled": False, "provisioned": True, "repaired": False,
            "config_routed": True, "key_present": True, "gateway_ok": True}  # fmt: skip
    return {**REPORT, "agent_version": "1.2.0", "provisioning": {**base, **kw}}


def test_routing_state_is_reported_as_a_detective_check() -> None:
    h, c, auth = rig()
    r = c.post("/v1/desktop/report", json=_prov(), headers=auth)
    assert r.status_code == 200 and r.json()["codex_routing_ok"] is True
    assert "config_check" in json.dumps(ledger(h))  # recorded as a daily config check


def test_codex_pointed_away_from_captain_is_a_bypass_signal() -> None:
    rep = DesktopReport.model_validate(_prov(config_routed=False))
    recs, _ = records_from_report(rep, ("captain.corp",))
    rec = next(x for x in recs if x.vendor == "desktop:codex-routing")
    assert rec.coverage.value == "BYPASS_DETECTED" and rec.facts["routed_config_ok"] is False


def test_a_removed_key_or_unaccepted_key_is_not_routed() -> None:
    for bad in ({"key_present": False}, {"gateway_ok": False}):
        recs, _ = records_from_report(DesktopReport.model_validate(_prov(**bad)), ())
        rec = next(x for x in recs if x.vendor == "desktop:codex-routing")
        assert rec.facts["routed_config_ok"] is False


def test_provisioning_error_text_cannot_carry_more_than_a_short_ascii_note() -> None:
    with pytest.raises(ValueError):
        DesktopReport.model_validate(_prov(error="x" * 200))
    with pytest.raises(ValueError):
        DesktopReport.model_validate(_prov(error="caf\u00e9 secret"))



def test_a_persons_own_key_may_report_and_the_report_is_theirs() -> None:
    """An agent installed without a fleet key reports with the employee's own key. The records
    belong to that person whatever the Windows account name says."""
    h, c, _fleet = rig()
    h.register_key(
        "me", make_context("ravi", RiskTier.TIER_3, AutonomyLevel.A1, PrincipalType.USER)
    )
    hdr = {"Authorization": f"Bearer {h._keys['me']}"}  # noqa: SLF001
    r = c.post("/v1/desktop/report", headers=hdr, json={**REPORT, "user": "CORP\\meera"})
    assert r.status_code == 200, r.text
    events = [b for b in ledger(h) if b["event_type"] == "call.observed"]
    assert events and all(e["principal_id"] == "ravi" for e in events)
    assert "vendor-unmapped" not in json.dumps(ledger(h))


def test_an_application_key_still_may_not_report() -> None:
    h, c, _fleet = rig()
    h.register_key("app", make_context("some-app", RiskTier.TIER_3, AutonomyLevel.A1,
                                       PrincipalType.APPLICATION))  # fmt: skip
    hdr = {"Authorization": f"Bearer {h._keys['app']}"}  # noqa: SLF001
    assert c.post("/v1/desktop/report", headers=hdr, json=REPORT).status_code == 403
