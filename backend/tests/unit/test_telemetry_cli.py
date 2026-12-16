"""The vendor import command line: files written by Windows PowerShell must be readable.

`Set-Content -Encoding utf8` in Windows PowerShell puts a byte-order mark (BOM) in front of
the text. Python's plain JSON reading then fails with "Expecting value: line 1 column 1".
These tests check that the mapping and actor-map files are read with or without that mark,
that a file that is not JSON still fails loudly, and that a whole import works end to end."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from captain.core.ledger.service import InMemoryLedgerStore
from captain.integrations.telemetry import __main__ as cli
from tests.harness.adapters import CaptainCoreHarness

BOM = b"\xef\xbb\xbf"

CSV = (
    "Date,Email,Model,Input Tokens,Output Tokens,Cost\n"
    "2026-12-03,dev@example.com,test-model,1200,3400,0.05\n"
)
MAPPING = {
    "vendor": "test_import",
    "day": "Date",
    "actor": "Email",
    "model": "Model",
    "input_tokens": "Input Tokens",
    "output_tokens": "Output Tokens",
    "cost_usd": "Cost",
    "id_columns": ["Date", "Email", "Model"],
}
ACTORS = {"dev@example.com": "emp-1"}


def write(path: Path, data: Any, bom: bool) -> Path:
    path.write_bytes((BOM if bom else b"") + json.dumps(data).encode("utf-8"))
    return path


@pytest.mark.parametrize("bom", [False, True], ids=["plain-utf8", "with-bom"])
def test_json_files_are_read_with_or_without_a_byte_order_mark(tmp_path: Path, bom: bool) -> None:
    assert cli._json_file(write(tmp_path / "m.json", MAPPING, bom)) == MAPPING


def test_a_file_that_is_not_json_still_fails_instead_of_reading_as_empty(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_bytes(BOM + b"vendor: test_import")
    with pytest.raises(json.JSONDecodeError):
        cli._json_file(bad)


@pytest.mark.parametrize("bom", [False, True], ids=["plain-utf8", "with-bom"])
def test_a_csv_import_works_end_to_end_with_files_from_windows_powershell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], bom: bool
) -> None:
    h = CaptainCoreHarness()
    monkeypatch.setattr(cli, "build_from_env", lambda: (h.built, None))
    data = tmp_path / "usage.csv"
    data.write_bytes((BOM if bom else b"") + CSV.encode("utf-8"))
    argv = [
        "csv",
        "--file", str(data),
        "--mapping", str(write(tmp_path / "map.json", MAPPING, bom)),
        "--actor-map", str(write(tmp_path / "actors.json", ACTORS, bom)),
    ]  # fmt: skip

    assert cli.main(argv) == 0
    assert "recorded 1 events (0 from identities not in the actor map, 0 failed)" in (
        capsys.readouterr().out
    )

    h.core.m.ledger.write_pending()
    store = h.built.infra.ledger_store
    assert isinstance(store, InMemoryLedgerStore)
    (row,) = [r for r in store.rows if r.event_type == "call.observed"]
    assert row.body["principal_id"] == "emp-1"  # the vendor email was mapped to the user
    assert row.body["coverage"] == "OBSERVED"  # never governed
    usage = row.body["usage"]
    assert usage["usage"]["input_tokens"] == 1200 and usage["usage"]["output_tokens"] == 3400
    assert usage["cost"] == 50_000  # 0.05 dollars in millionths