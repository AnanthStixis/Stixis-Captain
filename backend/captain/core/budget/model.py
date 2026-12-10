"""Budget definitions and period bucketing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum


class Period(StrEnum):
    DAILY = "DAILY"
    MONTHLY = "MONTHLY"


@dataclass(frozen=True, slots=True)
class BudgetDefinition:
    """`scope` is a Core scope string, e.g. org:o1, cost_centre:CC-1, team:t1,
    project:p1, app:a1, principal:u1, key:k1, model:claude-sonnet."""

    scope: str
    period: Period
    limit: int  # micro-units
    hard: bool = True
    alert_thresholds: tuple[float, ...] = (0.8, 1.0)

    def bucket(self, at: datetime | None = None) -> str:
        at = (at or datetime.now(UTC)).astimezone(UTC)
        stamp = at.strftime("%Y-%m-%d") if self.period is Period.DAILY else at.strftime("%Y-%m")
        return f"budget:{self.scope}:{self.period.value}:{stamp}"

    def elapsed(self, at: datetime) -> float:
        """Share of the current period already gone, 0 to 1."""
        at = at.astimezone(UTC)
        start = at.replace(hour=0, minute=0, second=0, microsecond=0)
        if self.period is Period.DAILY:
            end = start + timedelta(days=1)
        else:
            start = start.replace(day=1)
            end = (start + timedelta(days=32)).replace(day=1)
        return (at - start) / (end - start)


@dataclass(frozen=True, slots=True)
class RateLimitDefinition:
    scope: str
    requests_per_minute: int | None = None
    tokens_per_minute: int | None = None


@dataclass(frozen=True, slots=True)
class BudgetLevel:
    """One budget bucket checked in a reservation."""

    bucket: str
    limit: int
    hard: bool


@dataclass(frozen=True, slots=True)
class BucketState:
    limit: int
    spent: int
    reserved: int
