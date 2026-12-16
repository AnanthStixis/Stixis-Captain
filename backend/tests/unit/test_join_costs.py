from types import SimpleNamespace

from captain.api.admin_http import _join_costs

PRICED = {"cost": 1200, "source": "PROVIDER_REPORTED", "latency_ms": 9,
          "usage": {"input_tokens": 3, "output_tokens": 4}}  # fmt: skip


def _settled(rid: str, channel: str, usage: dict | None) -> SimpleNamespace:
    body = {"request_id": rid, "channel": channel, "usage": usage}
    return SimpleNamespace(event_type="usage.settled", body=body)


def test_a_browser_estimate_is_not_marked_charged() -> None:
    items = [{"request_id": "r1"}]
    _join_costs(items, [_settled("r1", "BROWSER", None)])
    assert items[0].get("charge") is None
    assert items[0].get("cost_micros") is None


def test_a_priced_gateway_call_is_still_charged() -> None:
    items = [{"request_id": "r2"}]
    _join_costs(items, [_settled("r2", "API", PRICED)])
    assert items[0]["charge"] == "charged"
    assert items[0]["cost_micros"] == 1200


def test_a_gateway_settlement_is_unaffected_by_the_guard() -> None:
    items = [{"request_id": "r3"}]
    _join_costs(items, [_settled("r3", "API", None)])  # today's behaviour, deliberately kept
    assert items[0]["charge"] == "charged"
