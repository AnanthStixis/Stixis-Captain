"""Media prices (ADR-012): how image and speech calls are reserved and charged."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from captain.core.models import TokenUsage
from captain.core.usage.pricing import (
    IMAGE_OUTPUT_TOKENS_MAX,
    ModelPrice,
    PriceNotFoundError,
    estimate_media,
    media_cost_basis,
    price_media,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)
PER_IMAGE = ModelPrice("dall-e-3", "openai", "v1", T0, 0, 0, per_image=40_000)
PER_TOKEN = ModelPrice("gpt-image-1", "openai", "v1", T0, 5_000_000, 40_000_000)
PER_CHAR = ModelPrice("tts-1", "openai", "v1", T0, 0, 0, per_m_chars=15_000_000)
CHAT_ONLY = ModelPrice("chat", "openai", "v1", T0, 3_000_000, 0)


def test_the_price_decides_how_a_media_call_is_charged() -> None:
    assert media_cost_basis(PER_IMAGE, "image") == "per_image"
    assert media_cost_basis(PER_TOKEN, "image") == "tokens"
    assert media_cost_basis(PER_CHAR, "speech") == "per_m_chars"
    # No fitting price: the call is refused before the provider is called.
    assert media_cost_basis(CHAT_ONLY, "image") is None
    assert media_cost_basis(PER_TOKEN, "speech") is None
    with pytest.raises(PriceNotFoundError):
        estimate_media(PER_TOKEN, "speech", 1, 10)


def test_the_reservation_is_the_most_the_call_can_cost() -> None:
    assert estimate_media(PER_IMAGE, "image", 3, 50).amount == 120_000
    worst = estimate_media(PER_TOKEN, "image", 2, 30)
    assert worst.max_output_tokens == 2 * IMAGE_OUTPUT_TOKENS_MAX
    assert worst.amount >= 2 * IMAGE_OUTPUT_TOKENS_MAX * 40  # $40/M output tokens
    assert estimate_media(PER_CHAR, "speech", 1, 1_000).amount == 15_000  # 1,000 chars at $15/M


def test_the_charge_follows_what_came_back() -> None:
    usage, cost, exact = price_media(PER_IMAGE, "image", 1, 50, None)
    assert (cost, exact) == (40_000, True)  # one image returned of those requested
    reported = TokenUsage(input_tokens=10, output_tokens=272)
    usage, cost, exact = price_media(PER_TOKEN, "image", 1, 40, reported)
    assert usage == reported and exact and cost == -(-(10 * 5 + 272 * 40) * 1_000_000 // 1_000_000)
    # A token-priced model that reports nothing is charged the worst case, marked estimated.
    usage, cost, exact = price_media(PER_TOKEN, "image", 1, 40, None)
    assert usage.output_tokens == IMAGE_OUTPUT_TOKENS_MAX and not exact
    usage, cost, exact = price_media(PER_CHAR, "speech", 1, 10, None)
    assert (cost, exact) == (150, False)
