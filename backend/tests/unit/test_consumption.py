"""Budget used by person, team, app, tool, model and cost centre (Activity's panel)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from captain.api.admin_queries import UsageRow
from captain.api.consumption import consumption, period_start

NOW = datetime(2026, 12, 3, 15, 30, tzinfo=UTC)


def limit(scope: str, lim: int, spent: int = 0, reserved: int = 0, **kw: Any) -> dict[str, Any]:
    """A budget as GET /budgets lists it."""
    return {
        "scope": scope,
        "period": kw.get("period", "MONTHLY"),
        "limit_micros": lim,
        "hard": kw.get("hard", True),
        "effective_limit_micros": kw.get("effective", lim),
        "spent_micros": spent,
        "reserved_micros": reserved,
    }


def row(key: str, cost: int, calls: int = 1, est: int = 0, refused: int = 0) -> UsageRow:
    return (key, calls, 10, 5, cost, est, refused)


def usage(**by: list[UsageRow]) -> Any:
    asked: list[tuple[str, datetime]] = []

    def f(dim: str, since: datetime) -> list[UsageRow]:
        asked.append((dim, since))
        return by.get(dim, [])

    f.asked = asked  # type: ignore[attr-defined]
    return f


def items(d: dict[str, Any], group: str) -> dict[str, dict[str, Any]]:
    return {i["key"]: i for i in d["groups"][group]["items"]}


def test_share_of_the_company_budget_and_of_each_ones_own_limit() -> None:
    budgets = [
        limit("org:acme", 1_000_000, spent=400_000, reserved=100_000),
        limit("principal:ravi@corp", 200_000, spent=150_000, reserved=10_000),
        limit("project:payments", 500_000, spent=300_000),
    ]
    u = usage(
        principal=[row("ravi@corp", 150_000, calls=3), row("app:billing", 250_000, calls=2)],
        project=[row("payments", 300_000, calls=4), row("general", 100_000)],
    )
    d = consumption(budgets, u, NOW)
    assert d["period"] == "MONTHLY" and d["since"] == "2026-12-01T00:00:00+00:00"
    assert d["spent_micros"] == 400_000
    # The company line counts money held for calls still running, as Budgets does.
    assert d["company"]["used_pct"] == 50.0 and d["company"]["limit_micros"] == 1_000_000
    ravi = items(d, "people")["ravi@corp"]
    assert ravi["spent_micros"] == 150_000 and ravi["calls"] == 3
    assert ravi["pct_of_company"] == 15.0 and ravi["pct_of_spend"] == 37.5
    assert ravi["own"]["scope"] == "principal:ravi@corp" and ravi["own"]["used_pct"] == 80.0
    # Apps own keys too, but are their own group; a person never shows as an app.
    assert list(items(d, "people")) == ["ravi@corp"]
    billing = items(d, "apps")["app:billing"]
    assert billing["pct_of_company"] == 25.0 and billing["own"] is None
    teams = items(d, "teams")
    assert list(teams) == ["payments", "general"]  # most spent first
    assert teams["payments"]["own"]["used_pct"] == 60.0 and teams["general"]["own"] is None
    # Every dimension is read once, for the company budget's current period.
    assert {since for _, since in u.asked} == {datetime(2026, 12, 1, tzinfo=UTC)}
    assert len(u.asked) == len({dim for dim, _ in u.asked})


def test_without_a_company_budget_rows_are_a_share_of_all_spend() -> None:
    d = consumption(
        [limit("team:payments", 100_000, spent=25_000)],
        usage(principal=[row("a@x", 30_000), row("b@x", 10_000)], project=[row("web", 40_000)]),
        NOW,
    )
    assert d["company"] is None and d["period"] == "MONTHLY"
    people = items(d, "people")
    assert people["a@x"]["pct_of_company"] is None and people["a@x"]["pct_of_spend"] == 75.0
    # A team limit shows even before the team spent anything; a people's-team limit
    # (team:) counts when there is no limit on the key's team (project:) of that name.
    teams = items(d, "teams")
    assert teams["payments"]["spent_micros"] == 0 and teams["payments"]["own"]["used_pct"] == 25.0
    assert list(teams) == ["web", "payments"]


def test_key_team_limit_wins_over_people_team_limit_of_the_same_name() -> None:
    d = consumption(
        [limit("team:web", 100, spent=90), limit("project:web", 1_000, spent=100)],
        usage(project=[row("web", 100)]),
        NOW,
    )
    assert items(d, "teams")["web"]["own"]["scope"] == "project:web"


def test_tools_are_counted_by_how_the_key_connects() -> None:
    d = consumption(
        [limit("org:acme", 1_000)],
        usage(app=[row("vscode", 100), row("vscode.pay.ai-dev", 50, calls=2), row("browser", 30)]),
        NOW,
    )
    tools = items(d, "tools")
    assert list(tools) == ["vscode", "browser"]
    assert tools["vscode"]["spent_micros"] == 150 and tools["vscode"]["calls"] == 3
    assert tools["vscode"]["pct_of_company"] == 15.0


def test_daily_company_budget_counts_from_today() -> None:
    u = usage()
    d = consumption([limit("org:acme", 1_000, period="DAILY")], u, NOW)
    assert d["period"] == "DAILY" and d["since"] == "2026-12-03T00:00:00+00:00"
    assert period_start("DAILY", NOW) == datetime(2026, 12, 3, tzinfo=UTC)
    assert period_start("MONTHLY", NOW) == datetime(2026, 12, 1, tzinfo=UTC)


def test_refusals_alone_are_not_spend_and_alert_only_limits_can_pass_100() -> None:
    d = consumption(
        [limit("model:gpt-4o", 100, spent=150, hard=False), limit("org:acme", 1_000)],
        usage(
            principal=[row("blocked@x", 0, calls=0, refused=4)],
            model=[row("gpt-4o", 150, est=150)],
        ),
        NOW,
    )
    assert d["groups"]["people"]["items"] == []
    gpt = items(d, "models")["gpt-4o"]
    assert gpt["own"]["used_pct"] == 150.0 and gpt["own"]["hard"] is False
    assert gpt["estimated_micros"] == 150


def test_override_is_part_of_the_limit_and_long_lists_are_cut() -> None:
    d = consumption(
        [limit("org:acme", 1_000, effective=2_000, spent=500)],
        usage(principal=[row(f"p{i}@x", 10 + i) for i in range(5)]),
        NOW,
        limit=3,
    )
    assert d["company"]["limit_micros"] == 2_000 and d["company"]["used_pct"] == 25.0
    people = d["groups"]["people"]
    assert [i["key"] for i in people["items"]] == ["p4@x", "p3@x", "p2@x"] and people["more"] == 2
