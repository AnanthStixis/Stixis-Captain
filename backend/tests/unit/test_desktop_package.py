"""The Windows desktop agent package the console offers for download must contain every script
the agent loads or copies, or an install can start but cannot connect any app."""

from __future__ import annotations

import io
import json
import re
import zipfile

from captain.api.adopters import REPO_ROOT, Urls, desktop_zip


def _names() -> set[str]:
    z = zipfile.ZipFile(io.BytesIO(desktop_zip(REPO_ROOT, Urls(gateway="https://captain.example"))))
    return set(z.namelist())


def test_the_package_carries_the_agent_the_helpers_every_app_and_the_hook_scripts() -> None:
    names = _names()
    assert {
        "Invoke-CaptainDesktopAgent.ps1",
        "Register-CaptainDesktopAgent.ps1",
        "Captain-Provisioning.ps1",
        "apps/claude.ps1",
        "apps/codex.ps1",
        "claude/Captain-ClaudeHook.ps1",
        "captain.json",
    } <= names


def test_everything_the_agent_dot_sources_is_in_the_package() -> None:
    src = (REPO_ROOT / "desktop" / "windows" / "Invoke-CaptainDesktopAgent.ps1").read_text()
    wanted = re.findall(r'Join-Path \$PSScriptRoot "([^"]+\.ps1)"', src)
    assert wanted  # the agent does load scripts
    names = {n.replace("/", "\\") for n in _names()}
    assert all(w in names for w in wanted), [w for w in wanted if w not in names]


def test_only_scripts_docs_and_the_address_are_packaged_no_key_file() -> None:
    z = zipfile.ZipFile(io.BytesIO(desktop_zip(REPO_ROOT, Urls(gateway="https://c.example"))))
    assert all(n.endswith((".ps1", ".md", ".json", ".cmd")) for n in z.namelist())
    assert json.loads(z.read("captain.json")) == {"captainUrl": "https://c.example"}
    assert not any(n.endswith(".key") for n in z.namelist())


def _cfg(url: str, **kw: object) -> dict[str, object]:
    z = zipfile.ZipFile(io.BytesIO(desktop_zip(REPO_ROOT, Urls(gateway=url), **kw)))  # type: ignore[arg-type]
    return json.loads(z.read("captain.json"))  # type: ignore[no-any-return]


def test_the_package_has_a_double_click_installer_and_carries_the_install_code() -> None:
    assert "Install-CaptainDesktopAgent.cmd" in _names()
    assert _cfg("https://c.example", install_token="cin_x") == {
        "captainUrl": "https://c.example",
        "installToken": "cin_x",
    }


def test_plain_http_is_allowed_only_when_the_qa_switch_is_on_and_the_address_is_http() -> None:
    assert "allowInsecureHttp" not in _cfg("http://10.0.0.16", install_token="cin_x")
    assert _cfg("http://10.0.0.16", install_token="cin_x", qa_http=True)["allowInsecureHttp"]
    assert "allowInsecureHttp" not in _cfg("https://c.example", qa_http=True)


def test_the_qa_http_mode_follows_the_deployments_existing_scheme_setting() -> None:
    src = (REPO_ROOT / "backend" / "captain" / "api" / "admin_adopters.py").read_text()
    # explicit override or the existing explicit QA mode; https (the default) never qualifies
    assert 'CAPTAIN_PUBLIC_SCHEME") == "http"' in src and "CAPTAIN_DESKTOP_QA_ALLOW_HTTP" in src
