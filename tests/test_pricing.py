"""Unit tests for pricing math."""

import pytest

from pricing import (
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
    ("model", "input_rate", "output_rate"),
    [
        ("claude-fable-5-2", 8.00, 40.00),
        ("claude-mythos-5-2", 8.00, 40.00),
        ("claude-fable-5-1", 10.00, 50.00),
        ("claude-mythos-5-1", 10.00, 50.00),
        ("claude-opus-5-5", 4.00, 20.00),
        ("claude-sonnet-5-5", 2.00, 10.00),
        ("claude-sonnet-5", 2.00, 10.00),
        ("claude-haiku-5-5", 0.10, 0.50),
        ("claude-opus-4-5", 5.00, 25.00),
        ("claude-opus-4-1", 15.00, 75.00),
        ("claude-opus-4", 15.00, 75.00),
        ("claude-sonnet-4", 3.00, 15.00),
    ],
)
def test_published_base_rates(model, input_rate, output_rate):
    price = resolve_claude_price(model)
    assert price.input_per_mtok == input_rate
    assert price.output_per_mtok == output_rate


@pytest.mark.unit
def test_point_releases_resolve_to_their_own_rates_not_the_base_family():
    # claude-opus-5 is a prefix of claude-opus-5-5; each must keep its own rate.
    assert resolve_claude_price("claude-opus-5.5").input_per_mtok == 4.00
    assert resolve_claude_price("claude-opus-5").input_per_mtok == 5.00
    assert resolve_claude_price("claude-fable-5-2").input_per_mtok == 8.00
    assert resolve_claude_price("claude-fable-5").input_per_mtok == 10.00


@pytest.mark.unit
def test_resolve_retired_date_suffixed_ids():
    assert resolve_claude_price("claude-opus-4-20250514").input_per_mtok == 15.00
    assert resolve_claude_price("claude-opus-4-1-20250805").input_per_mtok == 15.00
    assert resolve_claude_price("claude-opus-4-5-20251101").input_per_mtok == 5.00
    assert resolve_claude_price("claude-sonnet-4-20250514").input_per_mtok == 3.00


@pytest.mark.unit
def test_claude_request_cost_sonnet_5_plain_tokens():
    usage = TokenUsage(input_tokens=1_000_000, output_tokens=1_000_000)
    # $2 + $10
    assert claude_request_cost_usd("claude-sonnet-5", usage) == pytest.approx(12.00)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("model", "expected"),
    [
        # cache hit $0.20, 5m write $10, 1h write $16
        ("claude-fable-5-2", 26.20),
        # cache hit $0.25, 5m write $12.50, 1h write $20
        ("claude-mythos-5-1", 32.75),
        # cache hit $0.20, 5m write $5, 1h write $8
        ("claude-opus-5-5", 13.20),
        # cache hit $0.10, 5m write $2.50, 1h write $4
        ("claude-sonnet-5-5", 6.60),
        # cache hit $1 (standard 0.1x), 5m write $12.50, 1h write $20
        ("claude-fable-5", 33.50),
    ],
)
def test_claude_request_cost_model_specific_cache_hit_multipliers(model, expected):
    usage = TokenUsage(
        cache_read_tokens=1_000_000,
        cache_write_5m_tokens=1_000_000,
        cache_write_1h_tokens=1_000_000,
    )
    assert claude_request_cost_usd(model, usage) == pytest.approx(expected)


@pytest.mark.unit
def test_haiku_5_5_short_prompt_uses_base_rates():
    # 100,000-token prompt is not over the threshold:
    # 60,000 x $0.10 + 40,000 x $0.01 (cache hit) + 10,000 x $0.50, per MTok
    usage = TokenUsage(
        input_tokens=60_000, cache_read_tokens=40_000, output_tokens=10_000
    )
    expected = 0.006 + 0.0004 + 0.005
    assert claude_request_cost_usd("claude-haiku-5-5", usage) == pytest.approx(expected)


@pytest.mark.unit
def test_haiku_5_5_long_prompt_uses_higher_rates_on_every_category():
    # 100,001-token prompt (cache tokens count) is over the threshold:
    # 1 x $0.50 + 50,000 x $0.05 (hit) + 30,000 x $0.625 (5m)
    # + 20,000 x $1.00 (1h) + 10,000 x $2.50 (output), per MTok
    usage = TokenUsage(
        input_tokens=1,
        cache_read_tokens=50_000,
        cache_write_5m_tokens=30_000,
        cache_write_1h_tokens=20_000,
        output_tokens=10_000,
    )
    expected = 0.0000005 + 0.0025 + 0.01875 + 0.02 + 0.025
    assert claude_request_cost_usd("claude-haiku-5-5", usage) == pytest.approx(expected)


@pytest.mark.unit
def test_nano_aiu_to_aic():
    assert nano_aiu_to_aic(2_986_950_000) == pytest.approx(2.98695)
