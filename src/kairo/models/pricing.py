"""USD prices per million tokens (input, output), where known.

Prices change; this table is a best-effort default (verified for Anthropic
against the published rate card of 2026-11). Local providers cost 0. Unknown
models return ``None`` rather than a guess. On a miss the platform table
``kairo.engine.cloud.PRICING`` is consulted lazily.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Mapping

from kairo.models.catalog import PROVIDERS

PRICES: dict[str, dict[str, tuple[float, float]]] = {
    "anthropic": {
        "claude-fable-5-2": (8.00, 40.00),
        "claude-fable-5-1": (10.00, 50.00),
        "claude-opus-5-5": (4.00, 20.00),
        "claude-opus-5": (5.00, 25.00),
        "claude-opus-4": (5.00, 25.00),
        "claude-sonnet-5-5": (2.00, 10.00),
        "claude-sonnet-5": (2.00, 10.00),
        "claude-sonnet-4": (3.00, 15.00),
        "claude-haiku-5-5": (0.10, 0.50),
        "claude-haiku-4-5": (1.00, 5.00),
    },
    "openai": {
        "gpt-4o-mini": (0.15, 0.60),
        "gpt-4o": (2.50, 10.00),
        "gpt-4.1-mini": (0.40, 1.60),
        "gpt-4.1-nano": (0.10, 0.40),
        "gpt-4.1": (2.00, 8.00),
        "gpt-5-mini": (0.25, 2.00),
        "gpt-5-nano": (0.05, 0.40),
        "gpt-5": (1.25, 10.00),
        "o4-mini": (1.10, 4.40),
        "o3-mini": (1.10, 4.40),
        "o3": (2.00, 8.00),
    },
    "google": {
        "gemini-2.5-flash-lite": (0.10, 0.40),
        "gemini-2.5-flash": (0.30, 2.50),
        "gemini-2.5-pro": (1.25, 10.00),
        "gemini-3-flash": (0.50, 3.00),
        "gemini-3-pro": (2.00, 12.00),
    },
    "groq": {
        "llama-3.3-70b-versatile": (0.59, 0.79),
        "llama-3.1-8b-instant": (0.05, 0.08),
    },
    "deepseek": {
        "deepseek-chat": (0.27, 1.10),
        "deepseek-reasoner": (0.55, 2.19),
    },
    "mistral": {
        "mistral-large-latest": (2.00, 6.00),
        "mistral-small-latest": (0.10, 0.30),
    },
}


def price_for(provider: str, model: str) -> tuple[float, float] | None:
    """(input, output) USD per 1M tokens, or None when unknown."""
    spec = PROVIDERS.get(provider)
    if spec is not None and spec.local:
        return (0.0, 0.0)
    hit = _longest_prefix(PRICES.get(provider, {}), model)
    if hit is None and provider in (
        "openai",
        "anthropic",
        "google",
        "deepseek",
        "azure-openai",
    ):
        hit = _longest_prefix(_platform_prices(), model)
    return hit


def cost_usd(
    provider: str, model: str, input_tokens: int, output_tokens: int
) -> float | None:
    prices = price_for(provider, model)
    if prices is None:
        return None
    return round(
        input_tokens / 1_000_000 * prices[0] + output_tokens / 1_000_000 * prices[1],
        8,
    )


def _longest_prefix(
    table: Mapping[str, tuple[float, float]], model: str
) -> tuple[float, float] | None:
    if model in table:
        return table[model]
    best = ""
    for key in table:
        if model.startswith(key) and len(key) > len(best):
            best = key
    return table[best] if best else None


@lru_cache(maxsize=1)
def _platform_prices() -> dict[str, tuple[float, float]]:
    try:
        from kairo.engine.cloud import PRICING
    except Exception:  # noqa: BLE001 - optional platform table
        return {}
    return dict(PRICING)


__all__ = ["PRICES", "cost_usd", "price_for"]
