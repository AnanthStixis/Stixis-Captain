"""Migration 0015 on real PostgreSQL: add the key channel column, and roll it back."""

from __future__ import annotations

import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from captain.core.identity.model import KeyRecord, PrincipalRecord
from captain.core.models import AutonomyLevel, Channel, Environment, RegisterEntry, RiskTier
from captain.db.stores import PgIdentityStore, PgRegisterStore
from tests.integration.conftest import URL, _alembic

pytestmark = pytest.mark.integration


def _cols(engine: Engine) -> set[str]:
    return {c["name"] for c in inspect(engine).get_columns("virtual_keys")}


def test_upgrade_downgrade_upgrade_keeps_keys_and_returns_them_to_inspection(pg: Engine) -> None:
    assert URL
    from datetime import UTC, datetime

    store = PgIdentityStore(pg)
    now = datetime.now(UTC)

    def key(kid: str, channel: Channel | None) -> KeyRecord:
        return KeyRecord(
            key_id=kid, secret_hash="h", principal_id="p", register_id="r", project_id="pr",
            application_id="a", environment=Environment.DEVELOPMENT, created_at=now,
            channel=channel,
        )  # fmt: skip

    store.put_principal(PrincipalRecord(id="p", type="APPLICATION", org_id="o", display_name="p"))
    PgRegisterStore(pg).put(
        RegisterEntry(
            id="r", name="r", risk_tier=RiskTier.TIER_3, autonomy=AutonomyLevel.A2, owner_id="o",
            cost_centre="c", purpose="t",
        )
    )  # fmt: skip
    store.put_key(key("kold", None))
    store.put_key(key("kbound", Channel.SDK))
    assert store.get_key("kbound").channel is Channel.SDK  # type: ignore[union-attr]
    cfg = _alembic(URL)
    assert "channel" in _cols(pg)
    command.downgrade(cfg, "0014")
    pg.dispose()
    assert "channel" not in _cols(pg)
    with pg.connect() as c:  # the keys themselves survive the rollback
        assert c.execute(text("select count(*) from virtual_keys")).scalar_one() == 2
    command.upgrade(cfg, "head")
    pg.dispose()
    assert "channel" in _cols(pg)
    store = PgIdentityStore(pg)
    assert store.get_key("kold").channel is None  # type: ignore[union-attr]
    assert store.get_key("kbound").channel is None  # type: ignore[union-attr]  # rolled back: inspected
