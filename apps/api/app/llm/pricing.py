"""Model price table (USD per 1M tokens). Estimates — keep in sync with the provider's
pricing page; the observability drawer labels all costs as estimates."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    cached_input: float | None = None
    audio_input: float | None = None
    audio_output: float | None = None


PRICES: dict[str, Price] = {
    "gpt-5.4-mini": Price(0.75, 4.50, 0.075),
    "gpt-5.4-nano": Price(0.20, 1.25, 0.02),
    "gpt-4.1": Price(2.00, 8.00, 0.50),
    "gpt-4.1-mini": Price(0.40, 1.60, 0.10),
    "gpt-4.1-nano": Price(0.10, 0.40, 0.025),
    "gpt-4o-mini": Price(0.15, 0.60, 0.075),
    "text-embedding-3-small": Price(0.02, 0.0),
    "gpt-realtime": Price(4.00, 16.00, 0.40, audio_input=32.00, audio_output=64.00),
    "gpt-realtime-mini": Price(0.60, 2.40, 0.06, audio_input=10.00, audio_output=20.00),
}
_FALLBACK = Price(1.00, 4.00)


def price_for(model: str) -> Price:
    if model in PRICES:
        return PRICES[model]
    # dated snapshots, e.g. "gpt-4.1-mini-2025-04-14"
    for name in sorted(PRICES, key=len, reverse=True):
        if model.startswith(name):
            return PRICES[name]
    return _FALLBACK


def cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cached_input_tokens: int = 0,
    audio_input_tokens: int = 0,
    audio_output_tokens: int = 0,
) -> float:
    p = price_for(model)
    uncached = max(input_tokens - cached_input_tokens - audio_input_tokens, 0)
    text_out = max(output_tokens - audio_output_tokens, 0)
    total = uncached * p.input + text_out * p.output
    total += cached_input_tokens * (p.cached_input if p.cached_input is not None else p.input)
    total += audio_input_tokens * (p.audio_input or p.input)
    total += audio_output_tokens * (p.audio_output or p.output)
    return round(total / 1_000_000, 8)
