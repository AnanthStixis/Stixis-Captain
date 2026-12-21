"""Normalize provider usage payloads into Captain's TokenUsage.

The parser is chosen by the upstream RESPONSE CONTRACT the client speaks, never by the
provider's name: an Anthropic or Gemini model reached through an OpenAI-compatible endpoint
answers in the OpenAI shape. Only documented fields are read. A field the provider did not
send is UNAVAILABLE, never 0; an explicit 0 from the provider is a real 0.

Canonical meaning of the result: `input_tokens` is every prompt token (normal input, cache
reads and cache writes); `cached_input_tokens` and `cache_write_tokens` are subsets of it and
`reasoning_tokens` is a subset of `output_tokens`. Each count carries a TokenBasis.

Contracts (sources, checked against current documentation):
- "openai" (also the names "azure" and "litellm"): Chat Completions / Embeddings `usage` with
  prompt_tokens, completion_tokens, total_tokens, prompt_tokens_details.cached_tokens and
  completion_tokens_details.reasoning_tokens. `prompt_tokens` includes cached tokens and
  `completion_tokens` includes reasoning tokens. Compatible servers may leave the details out,
  send them as null, or (Anthropic's own compatibility endpoint) always leave them empty:
  those fields are then unavailable. LiteLLM documents a top-level `cache_creation_input_tokens`
  (Anthropic-only) and also sends `cache_read_input_tokens`; both are read when present.
- "openai_responses": the Responses API `usage` with input_tokens, output_tokens, total_tokens,
  input_tokens_details.cached_tokens and output_tokens_details.reasoning_tokens. As in Chat
  Completions, `input_tokens` includes cached tokens and `output_tokens` includes reasoning
  tokens. Responses reports no cache-write count.
- "anthropic": the native Messages `usage`, where `input_tokens` EXCLUDES cache reads and
  writes, which arrive as cache_read_input_tokens / cache_creation_input_tokens.

Unknown contracts return no usage, so the caller estimates and says so.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from captain.core.models import TokenBasis, TokenUsage, UsageSource
from captain.core.usage.pricing import estimate_input_tokens, estimate_output_tokens

# Notes the parser attaches to a result; pricing turns them into cost caveats.
NOTE_CACHE_WRITE_OUTSIDE_PROMPT = "cache_write_counted_outside_prompt_tokens"
NOTE_CACHE_EXCEEDS_INPUT = "cache_counts_exceed_input"

FIELDS = (
    "input_tokens",
    "output_tokens",
    "cached_input_tokens",
    "cache_write_tokens",
    "reasoning_tokens",
)


def _count(v: object) -> int | None:
    """A reported count, or None when the provider sent nothing usable (absent, null, a
    string, a negative, a bool). 0 is a legitimate reported count."""
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _sub(d: Mapping[str, object], key: str) -> Mapping[str, object]:
    v = d.get(key)
    return v if isinstance(v, Mapping) else {}


@dataclass(frozen=True, slots=True)
class Parsed:
    """What a provider reported, before any estimating. None = not reported."""

    input: int | None = None
    output: int | None = None
    cached: int | None = None
    cache_write: int | None = None
    reasoning: int | None = None
    total: int | None = None
    # input was derived from several reported values (native Anthropic, exclusive writes)
    input_derived: bool = False
    notes: tuple[str, ...] = ()


def parse_openai(usage: Mapping[str, object]) -> Parsed:
    prompt = _count(usage.get("prompt_tokens"))
    cached = _count(_sub(usage, "prompt_tokens_details").get("cached_tokens"))
    if cached is None:
        cached = _count(usage.get("cache_read_input_tokens"))
    write = _count(usage.get("cache_creation_input_tokens"))
    notes: tuple[str, ...] = ()
    derived = False
    if prompt is not None and write is not None and prompt < (cached or 0) + write:
        # The writes cannot be a subset of the prompt count, so this server reported the
        # prompt tokens WITHOUT them (the Anthropic convention). Fold them in and say so.
        prompt, derived = prompt + write, True
        notes = (NOTE_CACHE_WRITE_OUTSIDE_PROMPT,)
    return Parsed(
        input=prompt,
        output=_count(usage.get("completion_tokens")),
        cached=cached,
        cache_write=write,
        reasoning=_count(_sub(usage, "completion_tokens_details").get("reasoning_tokens")),
        total=_count(usage.get("total_tokens")),
        input_derived=derived,
        notes=notes,
    )


def parse_openai_responses(usage: Mapping[str, object]) -> Parsed:
    return Parsed(
        input=_count(usage.get("input_tokens")),
        output=_count(usage.get("output_tokens")),
        cached=_count(_sub(usage, "input_tokens_details").get("cached_tokens")),
        reasoning=_count(_sub(usage, "output_tokens_details").get("reasoning_tokens")),
        total=_count(usage.get("total_tokens")),
    )


def parse_anthropic(usage: Mapping[str, object]) -> Parsed:
    base = _count(usage.get("input_tokens"))
    read = _count(usage.get("cache_read_input_tokens"))
    write = _count(usage.get("cache_creation_input_tokens"))
    # Native input_tokens excludes cache traffic: the canonical input is the sum. It is only
    # computable when the base count was reported.
    total_in = None if base is None else base + (read or 0) + (write or 0)
    return Parsed(
        input=total_in,
        output=_count(usage.get("output_tokens")),
        cached=read,
        cache_write=write,
        input_derived=total_in is not None and (read is not None or write is not None),
    )


def parse(contract: str, usage: Mapping[str, object] | None) -> Parsed | None:
    if not usage:
        return None
    match contract:
        case "openai" | "azure" | "litellm":
            return parse_openai(usage)
        case "openai_responses":
            return parse_openai_responses(usage)
        case "anthropic":
            return parse_anthropic(usage)
        case _:
            return None


@dataclass(frozen=True, slots=True)
class ResolvedUsage:
    usage: TokenUsage
    source: UsageSource
    notes: tuple[str, ...] = ()


def resolve_usage(
    contract: str,
    raw: Mapping[str, object] | None,
    in_chars: int,
    out_chars: int,
    *,
    output_expected: bool = True,
) -> ResolvedUsage:
    """One place that turns a provider's usage (or its absence) into TokenUsage. Reported
    values are kept as reported; only a missing input or output count is estimated, and every
    field says which it is. Embeddings pass output_expected=False: they have no output tokens,
    so none are invented. The gateway and every wire format call this with the same inputs, so
    what a client sees equals what the ledger records."""
    p = parse(contract, raw) or Parsed()
    basis: dict[str, TokenBasis] = {}

    if p.input is not None:
        inp = p.input
        basis["input_tokens"] = TokenBasis.DERIVED if p.input_derived else TokenBasis.REPORTED
    else:
        inp = estimate_input_tokens(in_chars)
        basis["input_tokens"] = TokenBasis.ESTIMATED

    if not output_expected:
        out = 0
        basis["output_tokens"] = TokenBasis.NOT_APPLICABLE
    elif p.output is not None:
        out = p.output
        basis["output_tokens"] = TokenBasis.REPORTED
    else:
        out = estimate_output_tokens(out_chars)
        basis["output_tokens"] = TokenBasis.ESTIMATED

    def detail(name: str, value: int | None, parent: int | None, applicable: bool = True) -> int:
        """A subset count (cached, cache write, reasoning). It is only meaningful next to its
        parent count being reported: a detail of an estimated figure is unknowable."""
        if not applicable:
            basis[name] = TokenBasis.NOT_APPLICABLE
            return 0
        if value is None or parent is None:
            basis[name] = TokenBasis.UNAVAILABLE
            return 0
        basis[name] = TokenBasis.REPORTED
        return value

    cached = detail("cached_input_tokens", p.cached, p.input)
    write = detail("cache_write_tokens", p.cache_write, p.input)
    reasoning = detail("reasoning_tokens", p.reasoning, p.output, applicable=output_expected)

    reported = {
        "input_tokens": basis["input_tokens"] in (TokenBasis.REPORTED, TokenBasis.DERIVED),
        "output_tokens": basis["output_tokens"] is TokenBasis.REPORTED,
    }
    if not output_expected:
        reported["output_tokens"] = reported["input_tokens"]  # nothing to report on output
    if reported["input_tokens"] and reported["output_tokens"]:
        source = UsageSource.PROVIDER_REPORTED
    elif p.input is not None or (p.output is not None and output_expected):
        source = UsageSource.PARTIAL
    else:
        source = UsageSource.ESTIMATED

    notes = list(p.notes)
    if cached + write > inp:
        notes.append(NOTE_CACHE_EXCEEDS_INPUT)
    return ResolvedUsage(
        usage=TokenUsage(
            input_tokens=inp,
            output_tokens=out,
            cached_input_tokens=cached,
            reasoning_tokens=reasoning,
            cache_write_tokens=write,
            provider_total_tokens=p.total,
            basis=basis,
        ),
        source=source,
        notes=tuple(dict.fromkeys(notes)),
    )


def from_tokens(usage: Mapping[str, object]) -> TokenUsage:
    """`usage` with input_tokens / output_tokens, as image models that report token usage
    send it (gpt-image-1: input_tokens covers text and image input). A missing count is 0:
    the media price decides whether the reported tokens are enough to cost the call."""
    return TokenUsage(
        input_tokens=_count(usage.get("input_tokens")) or 0,
        output_tokens=_count(usage.get("output_tokens")) or 0,
    )
