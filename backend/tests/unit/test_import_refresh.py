"""Scheduled imports: a refresh window re-fetches recent days; sources can keep revision state."""

from __future__ import annotations

from datetime import UTC, date, datetime

from captain.integrations.telemetry.base import ActorMap
from captain.integrations.telemetry.schedule import InMemoryDone, ScheduledImport, jobs_from_env


class _Src:
    vendor = "v"

    def __init__(self) -> None:
        self.days: list[date] = []

    def fetch(self, day: date):
        self.days.append(day)
        return iter(())


class _Core:
    def record(self, ev) -> None:  # pragma: no cover - no records are produced
        pass


def _job(src: _Src, done: InMemoryDone, refresh: int) -> ScheduledImport:
    return ScheduledImport(
        "n",
        src,
        _Core(),
        ActorMap(),
        done,
        lambda *a: None,
        lookback_days=5,
        settle_hours=0,
        refresh_days=refresh,
        clock=lambda: datetime(2026, 11, 10, 12, tzinfo=UTC),
    )


def test_default_never_refetches_a_day_that_imported_cleanly():
    src, done = _Src(), InMemoryDone()
    _job(src, done, 0).run()
    assert len(src.days) == 5
    src.days.clear()
    _job(src, done, 0).run()
    assert src.days == []


def test_refresh_window_refetches_only_the_recent_days():
    src, done = _Src(), InMemoryDone()
    _job(src, done, 3).run()
    src.days.clear()
    _job(src, done, 3).run()
    assert src.days == [date(2026, 11, 7), date(2026, 11, 8), date(2026, 11, 9)]


def test_the_claude_enterprise_job_is_built_bound_to_the_state_store_and_refreshing():
    done = InMemoryDone()
    env = {"CAPTAIN_IMPORTS": '[{"source": "claude-enterprise"}]', "ANTHROPIC_ANALYTICS_KEY": "k"}
    jobs, errors = jobs_from_env(env, _Core(), done, lambda *a: None)
    assert errors == [] and len(jobs) == 1
    assert jobs[0]._src._rev is done  # revision state lives in the worker's store
    assert jobs[0]._refresh == 38  # the vendor revises days for ~7 days after month end


def test_a_missing_analytics_key_is_reported_and_other_jobs_still_build():
    env = {
        "CAPTAIN_IMPORTS": '[{"source": "claude-enterprise"}, {"source": "claude-code"}]',
        "ANTHROPIC_ADMIN_KEY": "k",
    }
    jobs, errors = jobs_from_env(env, _Core(), InMemoryDone(), lambda *a: None)
    assert len(errors) == 1 and "ANTHROPIC_ANALYTICS_KEY" in errors[0]
    assert [j.name for j in jobs] == ["claude-code"] and jobs[0]._refresh == 0


class _Persisted(dict):
    """Stands in for the worker's state table: it survives while importer objects do not."""

    def mark(self, key, info):
        self[key] = info


def _ids(store, figures):
    from captain.integrations.telemetry.claude_analytics import ClaudeEnterpriseAnalytics

    out = []
    for digest in figures:  # a fresh importer each time = a worker restart or a manual CLI run
        imp = ClaudeEnterpriseAnalytics("k")
        imp.bind_revisions(store)
        out.append(imp._source_id("2026-11-01|u|m", digest))
    return out


def test_a_b_a_stays_three_distinct_events_across_restarts():
    ids = _ids(_Persisted(), ["A", "B", "A"])
    assert len(set(ids)) == 3


def test_a_retry_or_a_manual_rerun_of_unchanged_figures_reuses_the_same_event_id():
    store = _Persisted()
    first = _ids(store, ["A", "A", "A"])
    assert len(set(first)) == 1