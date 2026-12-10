"""Permanently destroy a deleted company's data on a shared Captain (ADR-008).

First an archive of its evidence is written to <data>/archive/<code>-<time>.zip and read
back: the sealed ledger, events not yet sealed, anchor ranges, the signed anchors and the
PUBLIC signing key (never the private one). Only then are the company's schema, anchors and
private key removed. If the archive cannot be written or read back, nothing is removed.

The archive holds evidence only. Users, AI keys, budgets, settings and, where erasure
(ADR-005) is on, the pseudonym-to-person mapping are destroyed with the schema, so
pseudonyms in the archive can no longer be linked to anyone.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from sqlalchemy import select, text
from sqlalchemy.engine import Connection

from captain.core.ledger.signers import PemFileSigner
from captain.db import schema as s

log = logging.getLogger("captain.tenancy")


class NothingRemoved(OSError):
    """Destroying failed before anything was removed: the company's data is whole."""


def _export(c: Connection, z: zipfile.ZipFile, name: str, table: Any, order: list[Any]) -> int:
    """One JSON object per row. Returns the number of rows."""
    n = 0
    rows = c.execute(select(table).order_by(*order), execution_options={"yield_per": 1000})
    with z.open(name, "w", force_zip64=True) as f:
        for row in rows:
            line = json.dumps(dict(row._mapping), default=str, ensure_ascii=False)
            f.write(line.encode() + b"\n")
            n += 1
    return n


def _has_ledger(engine: Any, schema: str) -> bool:
    with engine.connect() as c:
        found = c.execute(text("SELECT to_regclass(:t)"), {"t": f"{schema}.evidence_ledger"})
        return found.scalar() is not None


def _write_archive(engine: Any, data: Path, code: str) -> Path:
    schema = f"t_{code}"
    key, anchors = data / "keys" / f"{code}.pem", data / "anchors" / code
    folder = data / "archive"
    folder.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    path = folder / f"{code}-{now.strftime('%Y%m%dT%H%M%SZ')}.zip"
    part = path.with_suffix(".part")
    manifest: dict[str, Any] = {"company": code, "created_at": now.isoformat()}
    counts = {"ledger": 0, "pending": 0, "anchor_ranges": 0}
    heads: dict[str, dict[str, Any]] = {}

    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
        if _has_ledger(engine, schema):  # not: the company's storage was never created
            with engine.connect() as c:
                c = c.execution_options(schema_translate_map={None: schema})
                L, P, A = s.evidence_ledger, s.ledger_outbox, s.ledger_anchor_ranges  # noqa: N806
                counts["ledger"] = _export(c, z, "ledger.jsonl", L, [L.c.partition, L.c.seq])
                counts["pending"] = _export(c, z, "pending.jsonl", P, [P.c.id])
                counts["anchor_ranges"] = _export(
                    c, z, "anchor-ranges.jsonl", A, [A.c.partition, A.c.first_seq]
                )
                last = select(L.c.partition, L.c.seq, L.c.entry_hash).distinct(L.c.partition)
                for r in c.execute(last.order_by(L.c.partition, L.c.seq.desc())):
                    heads[r.partition] = {"seq": r.seq, "entry_hash": r.entry_hash}
        for f in sorted(anchors.rglob("*")) if anchors.is_dir() else []:
            if f.is_file():
                z.write(f, f"anchors/{f.relative_to(anchors).as_posix()}")
        if key.exists():
            public = PemFileSigner(f"{code}-ledger-1", key).public_key()
            z.writestr(
                "ledger-public-key.pem",
                public.public_bytes(
                    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
                ),
            )
        manifest |= {"rows": counts, "heads": heads}
        z.writestr("manifest.json", json.dumps(manifest, indent=2))

    with zipfile.ZipFile(part) as z:
        bad = z.testzip()
    if bad is not None:
        raise OSError(f"the evidence archive is damaged ({bad}); nothing was destroyed")
    with open(part, "rb+") as written:
        os.fsync(written.fileno())
    part.replace(path)
    return path


def destroy_company(engine: Any, data: Path, code: str) -> dict[str, Any]:
    """`code` must already be validated and belong to a deleted company."""
    schema = f"t_{code}"
    key, anchors = data / "keys" / f"{code}.pem", data / "anchors" / code
    # A retry after the schema was already dropped must keep the archive that holds the
    # evidence, not write a new empty one.
    earlier = sorted((data / "archive").glob(f"{code}-*.zip"))
    try:
        if earlier and not _has_ledger(engine, schema):
            path = earlier[-1]
        else:
            path = _write_archive(engine, data, code)
        with zipfile.ZipFile(path) as z:
            rows = json.loads(z.read("manifest.json"))["rows"]

        with engine.begin() as c:
            # Fail (and let the admin retry) rather than hang behind a connection in use.
            c.execute(text("SET LOCAL lock_timeout = '10s'"))
            c.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
    except Exception as e:
        raise NothingRemoved(str(e)) from e
    if anchors.is_dir():
        shutil.rmtree(anchors)
    key.unlink(missing_ok=True)
    log.warning("company %s: data destroyed; evidence archived to %s", code, path)
    return {
        "archive": path.name,
        "archive_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "evidence_records": rows["ledger"] + rows["pending"],
    }
