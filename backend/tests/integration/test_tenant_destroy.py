"""Destroying a deleted company on real PostgreSQL: the evidence is archived, then its
schema, anchors and signing key are gone, and no other schema is touched.

Creates and drops only its own throwaway schemas; it does not need the shared fixtures."""

from __future__ import annotations

import json
import uuid
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import text

from captain.api.controlplane import InMemoryCompanyStore
from captain.tenancy import Tenancy
from tests.integration.conftest import URL

pytestmark = pytest.mark.integration

BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture
def company(tmp_path: Path) -> Iterator[tuple[Tenancy, str, str]]:
    """A shared Captain with two provisioned companies."""
    if not URL:
        pytest.skip("CAPTAIN_TEST_DATABASE_URL not set")
    t = Tenancy({
        "CAPTAIN_BASE_DOMAIN": "stixis.test", "CAPTAIN_DATABASE_URL": URL,
        "CAPTAIN_KEY_PEPPER": "22" * 32,
        "CAPTAIN_TENANT_DATA_DIR": str(tmp_path), "CAPTAIN_SECRETS_KEY": "hex:" + "11" * 32,
        "CAPTAIN_ALEMBIC_INI": str(BACKEND / "alembic.ini"),
    })  # fmt: skip
    t.companies = InMemoryCompanyStore()  # type: ignore[assignment]
    gone, kept = (f"zz{uuid.uuid4().hex[:8]}" for _ in range(2))
    try:
        for code in (gone, kept):
            t.companies.put({"code": code, "status": "active", "provisioned": True})
            t.provision(code)
        yield t, gone, kept
    finally:
        with t.engine.begin() as c:
            for code in (gone, kept):
                c.execute(text(f'DROP SCHEMA IF EXISTS "t_{code}" CASCADE'))
        t.engine.dispose()


def schemas(t: Tenancy) -> set[str]:
    with t.engine.connect() as c:
        return set(c.execute(text("SELECT nspname FROM pg_namespace")).scalars())


def test_destroy_archives_the_evidence_then_removes_only_that_company(
    company: tuple[Tenancy, str, str],
) -> None:
    t, gone, kept = company
    with t.engine.begin() as c:
        c.execute(
            text(
                f'INSERT INTO "t_{gone}".evidence_ledger (partition, seq, event_id, event_type, '  # noqa: S608
                "recorded_at, body, prev_hash, entry_hash, signature, key_id) VALUES "
                "('admin', 1, 'e-1', 'org.changed', now(), CAST(:body AS jsonb), :h, :h, 's', 'k')"
            ),
            {"body": '{"a": 1}', "h": "0" * 64},
        )
    anchor = t.data / "anchors" / gone / "a.json"
    anchor.write_text("{}")
    key = t.data / "keys" / f"{gone}.pem"
    assert key.exists()

    with pytest.raises(ValueError):  # not deleted yet
        t.destroy(gone)
    t.companies.put({"code": gone, "status": "deleted", "provisioned": True})
    done = t.destroy(gone)

    assert done["evidence_records"] == 1
    with zipfile.ZipFile(t.data / "archive" / done["archive"]) as z:
        names = set(z.namelist())
        row = json.loads(z.read("ledger.jsonl"))
        head = json.loads(z.read("manifest.json"))["heads"]["admin"]
        assert b"PRIVATE" not in b"".join(z.read(n) for n in names)
    assert {"ledger-public-key.pem", "anchors/a.json", "pending.jsonl"} <= names
    assert row["event_id"] == "e-1" and row["body"] == {"a": 1} and head["seq"] == 1
    assert f"t_{gone}" not in schemas(t) and f"t_{kept}" in schemas(t)
    assert not key.exists() and not anchor.parent.exists()
    assert (t.data / "keys" / f"{kept}.pem").exists()
    # A retry (say removing a file failed the first time) keeps the archive with the evidence.
    assert t.destroy(gone) == done
