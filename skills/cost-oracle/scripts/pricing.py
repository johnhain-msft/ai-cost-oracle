"""Pricing tables and cost math.

Claude costs are computed from tokens at published API rates (USD per
million tokens). Copilot costs are measured in AIC (AI credits) — the unit
Copilot's own session store records as ``total_nano_aiu`` — so no USD table
is needed: AIC spend is learned directly from session history.
"""

from __future__ import annotations

from dataclasses import dataclass

# Cache pricing relative to base input rate (standard Anthropic multipliers).
# Models with a cheaper cache read override it in ``ModelPrice``.
CACHE_READ_MULTIPLIER: float = 0.10
CACHE_WRITE_5M_MULTIPLIER: float = 1.25
CACHE_WRITE_1H_MULTIPLIER: float = 2.00

NANO_AIU_PER_AIC: int = 1_000_000_000


@dataclass(frozen=True)
class ModelPrice:
    """USD per million tokens for one Claude model.

    When ``long_context_threshold`` is set, a request whose prompt (input,
    cache-read and cache-write tokens) exceeds it is priced entirely at the
    ``long_*`` rates.
    """

    model: str
    input_per_mtok: float
    output_per_mtok: float
    cache_read_multiplier: float = CACHE_READ_MULTIPLIER
    long_context_threshold: int | None = None
    long_input_per_mtok: float | None = None
    long_output_per_mtok: float | None = None

    def __post_init__(self) -> None:
        tier = (
            self.long_context_threshold,
            self.long_input_per_mtok,
            self.long_output_per_mtok,
        )
        if any(v is None for v in tier) and any(v is not None for v in tier):
            raise ValueError(f"Incomplete long-context pricing for '{self.model}'")

    def rates_for_prompt(self, prompt_tokens: float) -> tuple[float, float]:
        """Input and output USD per MTok for a request with this prompt size."""
        if (
            self.long_context_threshold is not None
            and self.long_input_per_mtok is not None
            and self.long_output_per_mtok is not None
            and prompt_tokens > self.long_context_threshold
        ):
            return self.long_input_per_mtok, self.long_output_per_mtok
        return self.input_per_mtok, self.output_per_mtok


# Published Claude API rates (USD / MTok), last confirmed 2026-12-22:
# https://platform.claude.com/docs/en/about-claude/pricing
# Prefix lookup follows this order, so an id that is a prefix of another comes
# after it. Retired models stay: old transcripts still name them.
CLAUDE_PRICES: dict[str, ModelPrice] = {
    price.model: price
    for price in (
        ModelPrice("claude-fable-5-2", 8.00, 40.00, cache_read_multiplier=0.025),
        ModelPrice("claude-fable-5-1", 10.00, 50.00, cache_read_multiplier=0.025),
        ModelPrice("claude-fable-5", 10.00, 50.00),
        ModelPrice("claude-mythos-5-2", 8.00, 40.00, cache_read_multiplier=0.025),
        ModelPrice("claude-mythos-5-1", 10.00, 50.00, cache_read_multiplier=0.025),
        ModelPrice("claude-mythos-5", 10.00, 50.00),
        ModelPrice("claude-opus-5-6", 4.00, 20.00, cache_read_multiplier=0.05),
        ModelPrice("claude-opus-5-5", 4.00, 20.00, cache_read_multiplier=0.05),
        ModelPrice("claude-opus-5", 5.00, 25.00),
        ModelPrice("claude-opus-4-8", 5.00, 25.00),
        ModelPrice("claude-opus-4-7", 5.00, 25.00),
        ModelPrice("claude-opus-4-6", 5.00, 25.00),
        ModelPrice("claude-opus-4-5", 5.00, 25.00),
        ModelPrice("claude-opus-4-1", 15.00, 75.00),
        ModelPrice("claude-opus-4", 15.00, 75.00),
        ModelPrice("claude-sonnet-5-6", 2.00, 10.00, cache_read_multiplier=0.05),
        ModelPrice("claude-sonnet-5-5", 2.00, 10.00, cache_read_multiplier=0.05),
        ModelPrice("claude-sonnet-5", 2.00, 10.00),
        ModelPrice("claude-sonnet-4-6", 3.00, 15.00),
        ModelPrice("claude-sonnet-4-5", 3.00, 15.00),
        ModelPrice("claude-sonnet-4", 3.00, 15.00),
        ModelPrice(
            "claude-haiku-5-5",
            0.10,
            0.50,
            long_context_threshold=100_000,
            long_input_per_mtok=0.50,
            long_output_per_mtok=2.50,
        ),
        ModelPrice("claude-haiku-4-5", 1.00, 5.00),
    )
}


@dataclass(frozen=True)
class TokenUsage:
    """Token counts for a single request."""

    input_tokens: float = 0
    output_tokens: float = 0
    cache_read_tokens: float = 0
    cache_write_5m_tokens: float = 0
    cache_write_1h_tokens: float = 0

    @property
    def prompt_tokens(self) -> float:
        return (
            self.input_tokens
            + self.cache_read_tokens
            + self.cache_write_5m_tokens
            + self.cache_write_1h_tokens
        )

    @property
    def total_tokens(self) -> float:
        return self.prompt_tokens + self.output_tokens


def normalize_model(model: str) -> str:
    """Normalize model ids across providers (``claude-opus-4.8`` → ``-4-8``)."""
    return model.strip().lower().replace(".", "-")


def resolve_claude_price(model: str) -> ModelPrice:
    """Look up pricing for a Claude model, raising with guidance if unknown."""
    normalized = normalize_model(model)
    if normalized in CLAUDE_PRICES:
        return CLAUDE_PRICES[normalized]
    # Date-suffixed ids (claude-sonnet-4-5-20250929) map to the base id.
    for known, price in CLAUDE_PRICES.items():
        if normalized.startswith(known):
            return price
    known_ids = ", ".join(sorted(CLAUDE_PRICES))
    raise KeyError(f"No pricing for model '{model}'. Known models: {known_ids}")


def claude_request_cost_usd(
    model: str, usage: TokenUsage, *, prompt_tokens: float | None = None
) -> float:
    """USD cost at published rates for exact usage or an estimated token profile.

    ``prompt_tokens`` overrides only tier selection when an estimate has an
    observed joint prompt length. Omit it for exact requests, where tier
    selection comes from that request's own usage.
    """
    price = resolve_claude_price(model)
    if prompt_tokens is None:
        prompt_tokens = usage.prompt_tokens
    input_per_mtok, output_per_mtok = price.rates_for_prompt(prompt_tokens)
    input_rate = input_per_mtok / 1_000_000
    output_rate = output_per_mtok / 1_000_000
    return (
        usage.input_tokens * input_rate
        + usage.output_tokens * output_rate
        + usage.cache_read_tokens * input_rate * price.cache_read_multiplier
        + usage.cache_write_5m_tokens * input_rate * CACHE_WRITE_5M_MULTIPLIER
        + usage.cache_write_1h_tokens * input_rate * CACHE_WRITE_1H_MULTIPLIER
    )


def nano_aiu_to_aic(nano_aiu: float) -> float:
    """Convert Copilot's stored nano-AIU to AIC (AI credits)."""
    return nano_aiu / NANO_AIU_PER_AIC
