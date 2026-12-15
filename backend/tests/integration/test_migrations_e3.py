"""Migrations 0014-0016 on an install that already holds data.

A fresh database gets the current tables from the first migration, so a plain upgrade never
runs their real work. Here the database is taken back to 0013 first."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from captain.core.identity.model import PrincipalRecord
from captain.core.models import PrincipalType
from captain.core.usage.pricing import ModelPrice
from captain.db.stores import PgIdentityStore, load_price_catalog, save_price
from tests.integration.conftest import URL, _alembic

pytestmark = pytest.mark.integration


def _columns(pg: Engine, table: str) -> set[str]:
    return {c["name"] for c in inspect(pg).get_columns(table)}


def test_an_older_install_is_upgraded_in_place(pg: Engine) -> None:
    assert URL
    cfg = _alembic(URL)
    command.downgrade(cfg, "0013")
    try:
        assert "attributes" not in _columns(pg, "principals")
        assert not {"per_image", "per_m_chars"} & _columns(pg, "model_prices")
        assert not inspect(pg).has_table("cp_release_channels")
        with pg.begin() as c:  # rows written before the upgrade
            c.execute(text(
                "INSERT INTO principals (id, type, org_id, display_name) "
                "VALUES ('old-user', 'USER', 'org-1', 'Old')"
            ))  # fmt: skip
            c.execute(text(
                "INSERT INTO model_prices (model, version, provider, effective_from, "
                "input_per_m, output_per_m, currency) "
                "VALUES ('old-model', 'v1', 'p', '2026-01-01Z', 1, 2, 'USD')"
            ))  # fmt: skip
    finally:
        command.upgrade(cfg, "head")

    store = PgIdentityStore(pg)
    old = store.get_principal("old-user")
    assert old is not None and old.attributes == {}
    price = load_price_catalog(pg).price_at("old-model")
    assert price.per_image is None and price.per_m_chars is None
    assert inspect(pg).has_table("cp_release_channels")

    store.put_principal(
        PrincipalRecord(
            id="new-user",
            type=PrincipalType.USER,
            org_id="org-1",
            display_name="New",
            attributes={"department": "HR"},
        )
    )
    new = store.get_principal("new-user")
    assert new is not None and new.attributes == {"department": "HR"}
    save_price(pg, ModelPrice("img", "p", "v1", datetime(2026, 1, 1, tzinfo=UTC), 0, 0,
                              per_image=40_000, per_m_chars=15_000_000))  # fmt: skip
    saved = load_price_catalog(pg).price_at("img")
    assert (saved.per_image, saved.per_m_chars) == (40_000, 15_000_000)
