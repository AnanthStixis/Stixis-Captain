"""Claude Desktop (Code tab) provisioning evidence in the daily desktop report (agent 1.3.0).
Isolated unit tests: in-memory harness, closed report format, detective-only evidence."""

from __future__ import annotations

import json
from typing import Any

import pytest

from captain.integrations.telemetry.desktop_agent import DesktopReport, records_from_report
from tests.unit.test_desktop_agent import REPORT, _prov, ledger, rig


# ---------------------------------------------------- Claude Desktop (Code tab) hook provisioning
def _claude(**kw: Any) -> dict[str, Any]:
    base = {"detected": True, "enrolled": False, "provisioned": True, "repaired": False,
            "hook_configured": True, "key_present": True, "gateway_ok": True}  # fmt: skip
    return {**REPORT, "agent_version": "1.3.0", "claude_provisioning": {**base, **kw}}


def test_claude_hook_state_is_recorded_as_a_detective_check() -> None:
    h, c, auth = rig()
    r = c.post("/v1/desktop/report", json=_claude(), headers=auth)
    assert r.status_code == 200 and r.json()["claude_hook_ok"] is True
    assert "desktop:claude-hook" in json.dumps(ledger(h))


@pytest.mark.parametrize("bad", ["hook_configured", "key_present", "gateway_ok"])
def test_claude_hook_missing_or_key_refused_is_a_bypass_signal(bad: str) -> None:
    rep = DesktopReport.model_validate(_claude(**{bad: False}))
    (rec,) = [x for x in records_from_report(rep, ())[0] if x.vendor == "desktop:claude-hook"]
    assert rec.coverage.value == "BYPASS_DETECTED" and rec.facts["hook_config_ok"] is False
    assert rec.facts["enforcement"] == "config_check"  # detective, never "governed"


def test_claude_not_detected_or_not_reported_adds_nothing_and_codex_is_untouched() -> None:
    off = DesktopReport.model_validate(_claude(detected=False))
    assert not [x for x in records_from_report(off, ())[0] if x.vendor == "desktop:claude-hook"]
    h, c, auth = rig()
    j = c.post("/v1/desktop/report", json=REPORT, headers=auth).json()
    assert "claude_hook_ok" not in j and "codex_routing_ok" not in j
    both = {**_prov(), "claude_provisioning": _claude()["claude_provisioning"]}
    j = c.post("/v1/desktop/report", json={**both, "day": "2026-11-27"}, headers=auth).json()
    assert j["codex_routing_ok"] is True and j["claude_hook_ok"] is True


def test_claude_error_text_is_a_short_ascii_note() -> None:
    with pytest.raises(ValueError):
        DesktopReport.model_validate(_claude(error="x" * 200))
    with pytest.raises(ValueError):
        DesktopReport.model_validate(_claude(error="caf\u00e9"))
