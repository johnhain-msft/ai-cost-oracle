"""Unit tests for pricing math."""

import cli
import pytest
from pricing import (
    CLAUDE_PRICES,
    ModelPrice,
    TokenUsage,
    claude_request_cost_usd,
    nano_aiu_to_aic,
    normalize_model,
    resolve_claude_price,
)


@pytest.mark.unit
def test_normalize_model_maps_dots_to_dashes():
    assert normalize_model("claude-opus-4.8") == "claude-opus-4-8"
    assert normalize_model("  Claude-Opus-5 ") == "claude-opus-5"


@pytest.mark.unit
def test_resolve_claude_price_handles_date_suffixes():
    assert resolve_claude_price("claude-sonnet-4-5-20250929").input_per_mtok == 3.00


@pytest.mark.unit
def test_resolve_claude_price_unknown_model_raises_with_guidance():
    with pytest.raises(KeyError, match="Known models"):
        resolve_claude_price("gpt-6.1-sol")


@pytest.mark.unit
def test_claude_request_cost_plain_tokens():
    usage = TokenUsage(input_tokens=1_000_000, output_tokens=1_000_000)
    assert claude_request_cost_usd("claude-opus-5", usage) == pytest.approx(30.00)


@pytest.mark.unit
def test_claude_request_cost_cache_multipliers():
    usage = TokenUsage(
        cache_read_tokens=1_000_000,  # 0.10x input rate
        cache_write_5m_tokens=1_000_000,  # 1.25x input rate
        cache_write_1h_tokens=1_000_000,  # 2.00x input rate
    )
    # Opus 5 input = $5/MTok -> 0.5 + 6.25 + 10.0
    assert claude_request_cost_usd("claude-opus-5", usage) == pytest.approx(16.75)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("model", "input_rate", "output_rate", "cache_read_rate"),
    [
        ("claude-fable-5-2", 8.00, 40.00, 0.20),
        ("claude-mythos-5-2", 8.00, 40.00, 0.20),
        ("claude-fable-5-1", 10.00, 50.00, 0.25),
        ("claude-mythos-5-1", 10.00, 50.00, 0.25),
        ("claude-fable-5", 10.00, 50.00, 1.00),
        ("claude-mythos-5", 10.00, 50.00, 1.00),
        ("claude-opus-5-6", 4.00, 20.00, 0.20),
        ("claude-opus-5-5", 4.00, 20.00, 0.20),
        ("claude-opus-5", 5.00, 25.00, 0.50),
        ("claude-opus-4-5", 5.00, 25.00, 0.50),
        ("claude-opus-4-1", 15.00, 75.00, 1.50),
        ("claude-opus-4", 15.00, 75.00, 1.50),
        ("claude-sonnet-5-6", 2.00, 10.00, 0.10),
        ("claude-sonnet-5-5", 2.00, 10.00, 0.10),
        ("claude-sonnet-5", 2.00, 10.00, 0.20),
        ("claude-sonnet-4", 3.00, 15.00, 0.30),
    ],
)
def test_published_rates(model, input_rate, output_rate, cache_read_rate):
    million = 1_000_000
    assert claude_request_cost_usd(
        model, TokenUsage(input_tokens=million)
    ) == pytest.approx(input_rate)
    assert claude_request_cost_usd(
        model, TokenUsage(output_tokens=million)
    ) == pytest.approx(output_rate)
    assert claude_request_cost_usd(
        model, TokenUsage(cache_read_tokens=million)
    ) == pytest.approx(cache_read_rate)


@pytest.mark.unit
def test_sonnet_5_plain_tokens_use_corrected_rates():
    usage = TokenUsage(input_tokens=1_000_000, output_tokens=1_000_000)
    assert claude_request_cost_usd("claude-sonnet-5", usage) == pytest.approx(12.00)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("claude-fable-5-2", 26.20),
        ("claude-mythos-5-1", 32.75),
        ("claude-opus-5-5", 13.20),
        ("claude-sonnet-5-5", 6.60),
        ("claude-fable-5", 33.50),
    ],
)
def test_model_specific_cache_hit_rates_with_both_write_tiers(model, expected):
    usage = TokenUsage(
        cache_read_tokens=1_000_000,
        cache_write_5m_tokens=1_000_000,
        cache_write_1h_tokens=1_000_000,
    )
    assert claude_request_cost_usd(model, usage) == pytest.approx(expected)


@pytest.mark.unit
def test_opus_5_6_matches_published_worked_example():
    usage = TokenUsage(
        input_tokens=10_000, cache_read_tokens=40_000, output_tokens=15_000
    )
    # 10k x $4/M + 40k x $0.20/M + 15k x $20/M = 0.04 + 0.008 + 0.30
    assert claude_request_cost_usd("claude-opus-5-6", usage) == pytest.approx(0.348)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("claude-opus-5.6", "claude-opus-5-6"),
        ("claude-sonnet-5.6", "claude-sonnet-5-6"),
        ("claude-opus-5.5", "claude-opus-5-5"),
        ("claude-opus-5", "claude-opus-5"),
        ("claude-fable-5-2", "claude-fable-5-2"),
        ("claude-fable-5", "claude-fable-5"),
        ("claude-opus-4-5-20251101", "claude-opus-4-5"),
        ("claude-opus-4-1-20250805", "claude-opus-4-1"),
        ("claude-opus-4-20250514", "claude-opus-4"),
        ("claude-sonnet-4-20250514", "claude-sonnet-4"),
        ("claude-haiku-4-5-20251001", "claude-haiku-4-5"),
    ],
)
def test_resolve_claude_price_picks_the_right_entry(model, expected):
    assert resolve_claude_price(model).model == expected


@pytest.mark.unit
def test_no_id_is_shadowed_by_an_earlier_prefix():
    ids = list(CLAUDE_PRICES)
    for position, model in enumerate(ids):
        assert not any(model.startswith(earlier) for earlier in ids[:position])


@pytest.mark.unit
def test_haiku_5_5_standard_rates_up_to_the_threshold():
    usage = TokenUsage(input_tokens=100_000, output_tokens=10_000)
    # 100k x $0.10/M + 10k x $0.50/M = 0.01 + 0.005
    assert claude_request_cost_usd("claude-haiku-5-5", usage) == pytest.approx(0.015)


@pytest.mark.unit
def test_haiku_5_5_published_base_rates():
    model = "claude-haiku-5-5"
    assert claude_request_cost_usd(
        model, TokenUsage(input_tokens=100_000)
    ) == pytest.approx(0.01)
    assert claude_request_cost_usd(
        model, TokenUsage(output_tokens=1_000_000)
    ) == pytest.approx(0.50)
    assert claude_request_cost_usd(
        model, TokenUsage(cache_read_tokens=100_000)
    ) == pytest.approx(0.001)


@pytest.mark.unit
def test_haiku_5_5_pr5_exact_threshold_and_first_token_over():
    usage = TokenUsage(input_tokens=60_000, cache_read_tokens=40_000, output_tokens=10_000)
    assert claude_request_cost_usd("claude-haiku-5-5", usage) == pytest.approx(0.0114)

    usage = TokenUsage(
        input_tokens=1, cache_read_tokens=50_000, cache_write_5m_tokens=30_000,
        cache_write_1h_tokens=20_000, output_tokens=10_000,
    )
    assert usage.prompt_tokens == 100_001
    assert claude_request_cost_usd("claude-haiku-5-5", usage) == pytest.approx(0.0662505)


@pytest.mark.unit
def test_haiku_tier_is_strictly_above_threshold_even_for_fractional_percentiles():
    price = resolve_claude_price("claude-haiku-5-5")
    assert price.rates_for_prompt(99_999.75) == (0.10, 0.50)
    assert price.rates_for_prompt(100_000) == (0.10, 0.50)
    assert price.rates_for_prompt(100_000.25) == (0.50, 2.50)


@pytest.mark.unit
def test_estimated_prompt_override_only_changes_tier_selection():
    usage = TokenUsage(input_tokens=60_000, cache_read_tokens=60_000, output_tokens=1_000)
    assert claude_request_cost_usd("claude-haiku-5-5", usage) == pytest.approx(0.0355)
    assert claude_request_cost_usd(
        "claude-haiku-5-5", usage, prompt_tokens=60_000
    ) == pytest.approx(0.0071)
    assert claude_request_cost_usd(
        "claude-haiku-5-5", usage, prompt_tokens=0
    ) == pytest.approx(0.0071)


@pytest.mark.unit
def test_haiku_5_5_long_prompt_reprices_the_whole_request():
    usage = TokenUsage(
        input_tokens=20_000,
        cache_read_tokens=60_000,
        cache_write_5m_tokens=20_000,
        cache_write_1h_tokens=20_000,
        output_tokens=10_000,
    )
    # Prompt = 120k > 100k, so input $0.50/M and output $2.50/M:
    # 0.01 + 60k x $0.05/M + 20k x $0.625/M + 20k x $1/M + 10k x $2.50/M
    # = 0.01 + 0.003 + 0.0125 + 0.02 + 0.025
    assert claude_request_cost_usd("claude-haiku-5-5", usage) == pytest.approx(0.0705)


@pytest.mark.unit
def test_haiku_5_5_output_does_not_count_toward_the_threshold():
    usage = TokenUsage(input_tokens=90_000, output_tokens=20_000)
    # 90k x $0.10/M + 20k x $0.50/M = 0.009 + 0.01
    assert claude_request_cost_usd("claude-haiku-5-5", usage) == pytest.approx(0.019)


@pytest.mark.unit
@pytest.mark.parametrize(
    "tier",
    [{"long_context_threshold": 100_000}, {"long_input_per_mtok": 2, "long_output_per_mtok": 10}],
    ids=["threshold-without-rates", "rates-without-threshold"],
)
def test_incomplete_long_context_pricing_is_rejected(tier):
    with pytest.raises(ValueError, match="Incomplete long-context pricing"):
        ModelPrice("claude-test", 1.00, 5.00, **tier)


@pytest.mark.unit
def test_models_command_lists_long_prompt_rates(capsys):
    assert cli.main(["models"]) == 0
    lines = [line.split() for line in capsys.readouterr().out.splitlines()]
    haiku = lines.index(["claude-haiku-5-5", "$", "0.10", "/", "$", "0.50"])
    assert lines[haiku + 1] == ["prompt", ">", "100,000", "$", "0.50", "/", "$", "2.50"]


@pytest.mark.unit
def test_nano_aiu_to_aic():
    assert nano_aiu_to_aic(2_986_950_000) == pytest.approx(2.98695)
