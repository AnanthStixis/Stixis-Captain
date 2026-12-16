"""Versioned model pricing and cost calculation.

- Prices are integer micro-units per 1,000,000 tokens; never floats.
- Every price row has a version and an effective_from. A call record stores the
  version used, so historic costs stay reproducible after price changes.
- Rounding is always up (ceil) so estimates and charges never under-count.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from captain.core.models import CostBasis, CostEstimate, TokenBasis, TokenUsage

PER_MILLION = 1_000_000


class PriceNotFoundError(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class ModelPrice:
    model: str  # Captain model alias, e.g. "claude-sonnet"
    provider: str
    version: str
    effective_from: datetime
    input_per_m: int  # micro-units per 1M input tokens
    output_per_m: int
    cached_input_per_m: int | None = None  # None → billed as normal input
    cache_write_per_m: int | None = None
    currency: str = "USD"
    # Media (ADR-012). Image models that report no token usage are priced per image;
    # speech is priced per 1M characters of input text (the provider reports no usage).
    per_image: int | None = None  # micro-units per generated image
    per_m_chars: int | None = None  # micro-units per 1M characters


def _ceil_div(a: int, b: int) -> int:
    return -(-a // b)


class PriceCatalog:
    """`persist` stores a new price (Postgres); `reload` re-reads all prices, used when a
    model has no price here yet, so a price set on the console reaches every gateway
    without a restart (at most once per `reload_every_s`)."""

    def __init__(
        self,
        persist: Callable[[ModelPrice], None] | None = None,
        reload: Callable[[], list[ModelPrice]] | None = None,
        reload_every_s: float = 5.0,
    ) -> None:
        self._rows: dict[str, list[ModelPrice]] = {}
        self._lock = threading.Lock()
        self._persist, self._reload = persist, reload
        self._reload_every, self._last_reload = reload_every_s, 0.0

    def publish(self, price: ModelPrice) -> None:
        """A new price version from the console: stored, then in force here at once."""
        if self._persist is not None:
            self._persist(price)
        self.add(price)

    def latest(self) -> list[ModelPrice]:
        with self._lock:
            return [rows[-1] for rows in self._rows.values() if rows]

    def _refresh(self) -> bool:
        now = time.monotonic()
        if self._reload is None or now - self._last_reload < self._reload_every:
            return False
        self._last_reload = now
        fresh = self._reload()
        with self._lock:
            for p in fresh:
                rows = self._rows.setdefault(p.model, [])
                if not any(r.version == p.version for r in rows):
                    rows.append(p)
                    rows.sort(key=lambda r: r.effective_from)
        return True

    def add(self, price: ModelPrice) -> None:
        with self._lock:
            rows = self._rows.setdefault(price.model, [])
            if any(r.version == price.version for r in rows):
                raise ValueError(f"price version {price.version} already exists for {price.model}")
            rows.append(price)
            rows.sort(key=lambda r: r.effective_from)

    def price_at(self, model: str, at: datetime | None = None) -> ModelPrice:
        at = at or datetime.now(UTC)
        rows = [r for r in self._rows.get(model, []) if r.effective_from <= at]
        if not rows and self._refresh():
            rows = [r for r in self._rows.get(model, []) if r.effective_from <= at]
        if not rows:
            raise PriceNotFoundError(f"no price for {model} at {at.isoformat()}")
        return rows[-1]

    def by_version(self, model: str, version: str) -> ModelPrice:
        for r in self._rows.get(model, []):
            if r.version == version:
                return r
        raise PriceNotFoundError(f"{model}@{version}")


@dataclass(frozen=True, slots=True)
class CostResult:
    amount: int
    basis: CostBasis
    caveats: tuple[str, ...]


def cost_breakdown(usage: TokenUsage, price: ModelPrice, notes: tuple[str, ...] = ()) -> CostResult:
    """Price one call and say how far the number can be trusted.

    `input_tokens` already contains cache reads and writes, so each token is priced exactly
    once: normal input, cached input and cache-write input are disjoint buckets that add up to
    the input count. A bucket with no price of its own is billed as normal input. Reasoning
    tokens are inside `output_tokens` and are billed as output.

    The cost is CALCULATED only when nothing it depends on is missing. It is ESTIMATED, with a
    caveat naming why, when a token count was estimated, when a cache count the price table
    cares about is unavailable, when cache tokens exist but the table has no price for them, or
    when the counts contradict each other. Token counts being exact never makes it exact by
    itself: the price table is Captain's, not the provider's invoice."""
    inp = usage.input_tokens
    cached = min(usage.cached_input_tokens, inp)
    write = min(usage.cache_write_tokens, inp - cached)
    normal = inp - cached - write
    cached_rate = (
        price.cached_input_per_m if price.cached_input_per_m is not None else price.input_per_m
    )
    write_rate = (
        price.cache_write_per_m if price.cache_write_per_m is not None else price.input_per_m
    )
    total = (
        normal * price.input_per_m
        + cached * cached_rate
        + write * write_rate
        + usage.output_tokens * price.output_per_m
    )

    caveats: list[str] = list(notes)
    for f, label in (("input_tokens", "input"), ("output_tokens", "output")):
        if usage.basis_of(f) is TokenBasis.ESTIMATED:
            caveats.append(f"tokens_estimated:{label}")
    if (
        price.cached_input_per_m is not None
        and price.cached_input_per_m != price.input_per_m
        and usage.is_unavailable("cached_input_tokens")
    ):
        caveats.append("cached_tokens_unavailable")
    if (
        price.cache_write_per_m is not None
        and price.cache_write_per_m != price.input_per_m
        and usage.is_unavailable("cache_write_tokens")
    ):
        caveats.append("cache_write_tokens_unavailable")
    if usage.cached_input_tokens > 0 and price.cached_input_per_m is None:
        caveats.append("cached_price_missing")
    if usage.cache_write_tokens > 0 and price.cache_write_per_m is None:
        caveats.append("cache_write_price_missing")
    counted = (TokenBasis.REPORTED, TokenBasis.DERIVED)
    if (
        usage.provider_total_tokens is not None
        and usage.provider_total_tokens > usage.total_tokens
        and usage.basis_of("input_tokens") in counted
        and usage.basis_of("output_tokens") in counted
    ):
        # The provider billed more tokens than it itemised (Gemini's compatibility layer
        # excludes thinking tokens from completion_tokens). They are not priced here.
        caveats.append("provider_total_exceeds_input_plus_output")
    caveats = list(dict.fromkeys(caveats))
    return CostResult(
        amount=_ceil_div(total, PER_MILLION),
        basis=CostBasis.ESTIMATED if caveats else CostBasis.CALCULATED,
        caveats=tuple(caveats),
    )


def cost_of(usage: TokenUsage, price: ModelPrice) -> int:
    return cost_breakdown(usage, price).amount


def estimate_output_tokens(text_chars: int) -> int:
    """Estimate of tokens produced from the characters actually produced: no framing
    overhead, and 0 characters is 0 tokens (an embedding or an empty reply invents none)."""
    return math.ceil(text_chars / 3)


def estimate_input_tokens(text_chars: int) -> int:
    """Conservative pre-call estimate when no provider tokenizer is available:
    ~1 token per 3 characters (real tokenizers average ~4). Over-estimating is the
    safe direction for budget reservation."""
    return math.ceil(text_chars / 3) + 8  # + message framing overhead


# The most output tokens one image costs on token-priced image models (the largest size
# at the highest quality); used to reserve budget before the image exists.
IMAGE_OUTPUT_TOKENS_MAX = 6240
MEDIA_KINDS = ("image", "speech")


def media_cost_basis(price: ModelPrice, kind: str) -> str | None:
    """How a media call is priced: "per_image", "tokens", "per_m_chars", or None when the
    model has no price that fits (the call is refused before the provider is called)."""
    if kind == "image":
        if price.per_image is not None:
            return "per_image"
        return "tokens" if price.output_per_m > 0 else None
    if kind == "speech":
        return "per_m_chars" if price.per_m_chars is not None else None
    return None


def estimate_media(price: ModelPrice, kind: str, units: int, input_chars: int) -> CostEstimate:
    """Upper-bound cost of a media call, for budget reservation. Raises PriceNotFoundError
    when the model has no price for this kind of call."""
    basis = media_cost_basis(price, kind)
    tokens_in = estimate_input_tokens(input_chars)
    if basis == "per_image":
        amount = units * (price.per_image or 0)
    elif basis == "tokens":
        return estimate_cost(price, tokens_in, units * IMAGE_OUTPUT_TOKENS_MAX)
    elif basis == "per_m_chars":
        amount = _ceil_div(input_chars * (price.per_m_chars or 0), PER_MILLION)
    else:
        what = "per image" if kind == "image" else "per 1M characters"
        raise PriceNotFoundError(f"no price {what} for '{price.model}'")
    return CostEstimate(
        input_tokens=tokens_in, max_output_tokens=0, amount=amount, price_version=price.version
    )


def price_media(
    price: ModelPrice,
    kind: str,
    units: int,
    input_chars: int,
    reported: TokenUsage | None,
) -> tuple[TokenUsage, int, bool]:
    """Actual cost of a finished media call: (usage, cost, provider_reported).
    - per image: the number of images the provider returned × the price per image;
    - tokens: the provider's token usage when it reports it, else a worst-case estimate;
    - speech: characters sent × the price per 1M characters (computed, not reported)."""
    basis = media_cost_basis(price, kind)
    tokens_in = estimate_input_tokens(input_chars)
    if basis == "per_image":
        return TokenUsage(input_tokens=tokens_in), units * (price.per_image or 0), True
    if basis == "tokens":
        if reported is not None and reported.total_tokens > 0:
            return reported, cost_of(reported, price), True
        worst = TokenUsage(input_tokens=tokens_in, output_tokens=units * IMAGE_OUTPUT_TOKENS_MAX)
        return worst, cost_of(worst, price), False
    if basis == "per_m_chars":
        cost = _ceil_div(input_chars * (price.per_m_chars or 0), PER_MILLION)
        return TokenUsage(input_tokens=tokens_in), cost, False
    raise PriceNotFoundError(f"no media price for '{price.model}'")


def estimate_cost(price: ModelPrice, input_tokens: int, max_output_tokens: int) -> CostEstimate:
    worst = TokenUsage(input_tokens=input_tokens, output_tokens=max_output_tokens)
    return CostEstimate(
        input_tokens=input_tokens,
        max_output_tokens=max_output_tokens,
        amount=cost_of(worst, price),
        price_version=price.version,
    )
