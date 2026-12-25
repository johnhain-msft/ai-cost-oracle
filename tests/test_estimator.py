"""Tests for the estimator: corpus percentiles -> cost estimates."""

import json

import corpus
import estimator
import pytest
from pricing import TokenUsage, claude_request_cost_usd
from stats_util import summarize


def _train_claude(tmp_path, requests: list[tuple[str, TokenUsage]]) -> dict:
    projects = tmp_path / "projects"
    transcript = projects / "fixture" / "session.jsonl"
    transcript.parent.mkdir(parents=True)
    records = []
    for index, (model, usage) in enumerate(requests):
        records.append(
            {
                "type": "assistant",
                "requestId": f"req-{index}",
                "timestamp": "2026-10-01T00:00:00Z",
                "message": {
                    "model": model,
                    "usage": {
                        "input_tokens": usage.input_tokens,
                        "output_tokens": usage.output_tokens,
                        "cache_read_input_tokens": usage.cache_read_tokens,
                        "cache_creation": {
                            "ephemeral_5m_input_tokens": usage.cache_write_5m_tokens,
                            "ephemeral_1h_input_tokens": usage.cache_write_1h_tokens,
                        },
                    },
                },
            }
        )
    transcript.write_text("\n".join(json.dumps(record) for record in records), encoding="utf-8")
    return corpus.build(claude_dir=projects, copilot_db=tmp_path / "missing.db")


def _corpus(claude_requests: int = 100, copilot_requests: int = 100) -> dict:
    token_values = [float(i) for i in range(1, 101)]  # p50 = 50.5
    aic_values = [float(i) / 10 for i in range(1, 101)]  # p50 = 5.05
    tokens = {
        "input_tokens": summarize(token_values),
        "output_tokens": summarize(token_values),
        "cache_read_tokens": summarize([0.0] * 100),
        "cache_write_5m_tokens": summarize([0.0] * 100),
        "cache_write_1h_tokens": summarize([0.0] * 100),
    }
    return {
        "version": 2,
        "trained_at": "2026-10-24T00:00:00+00:00",
        "providers": {
            "claude": {
                "requests": claude_requests,
                "sessions": 10,
                "models": {
                    "claude-opus-5": {
                        "tokens_per_request": tokens,
                        "cost_usd_per_request": summarize(token_values),
                    }
                },
                "all_models": {
                    "tokens_per_request": tokens,
                    "cost_usd_per_request": summarize(token_values),
                },
                "requests_per_session": summarize([10.0] * 100),
                "cost_usd_per_session": summarize(token_values),
            },
            "copilot": {
                "requests": copilot_requests,
                "sessions": 10,
                "models": {
                    "claude-opus-5": {
                        "aic_per_request": summarize(aic_values),
                        "request_multiplier": summarize([1.0] * 100),
                    }
                },
                "all_models": {"aic_per_request": summarize(aic_values)},
                "requests_per_session": summarize([10.0] * 100),
                "aic_per_session": summarize(aic_values),
            },
        },
    }


@pytest.mark.unit
def test_claude_estimate_prices_tokens_at_model_rates():
    result = estimator.estimate_claude(
        _corpus(), "claude-opus-5", "add tests", "moderate", calibration=1.0
    )
    # p50 tokens = 50.5 in + 50.5 out at $5/$25 per MTok, x10 requests
    per_request = 50.5 * 5 / 1e6 + 50.5 * 25 / 1e6
    assert result.expected == pytest.approx(per_request * 10)
    assert result.unit == "USD"
    assert result.low < result.expected < result.high
    assert "claude-opus-5 history" in result.basis
    assert "prompt lengths unavailable" not in result.basis


@pytest.mark.unit
def test_claude_estimate_unseen_model_uses_baseline_tokens_and_new_rates():
    cheap = estimator.estimate_claude(
        _corpus(), "claude-haiku-4-5", "add tests", "moderate", calibration=1.0
    )
    pricey = estimator.estimate_claude(
        _corpus(), "claude-fable-5", "add tests", "moderate", calibration=1.0
    )
    assert "all-model baseline" in cheap.basis
    # Same token profile, different rates: fable 5 is 10x haiku on both axes.
    assert pricey.expected == pytest.approx(cheap.expected * 10)


@pytest.mark.unit
def test_copilot_estimate_uses_aic_distribution():
    result = estimator.estimate_copilot(
        _corpus(), "claude-opus-5", "fix bug", "moderate", calibration=1.0
    )
    assert result.unit == "AIC"
    assert result.expected == pytest.approx(5.05 * 10)


@pytest.mark.unit
def test_calibration_scales_linearly():
    base = estimator.estimate_copilot(
        _corpus(), "claude-opus-5", "", "moderate", calibration=1.0
    )
    scaled = estimator.estimate_copilot(
        _corpus(), "claude-opus-5", "", "moderate", calibration=1.5
    )
    assert scaled.expected == pytest.approx(base.expected * 1.5)


@pytest.mark.unit
def test_explicit_request_count_overrides_tier():
    result = estimator.estimate_claude(
        _corpus(), "claude-opus-5", "", "epic", calibration=1.0, n_requests=1
    )
    assert result.n_requests == 1


@pytest.mark.unit
def test_complexity_tiers_are_monotonic():
    costs = [
        estimator.estimate_copilot(
            _corpus(), "claude-opus-5", "", tier, calibration=1.0, n_requests=1
        ).expected
        for tier in ("quick", "simple", "moderate", "complex", "epic")
    ]
    assert costs == sorted(costs)


@pytest.mark.unit
def test_empty_corpus_raises():
    empty = _corpus()
    empty["providers"]["claude"]["requests"] = 0
    with pytest.raises(ValueError, match="no session history"):
        estimator.estimate_claude(empty, "claude-opus-5", "", "moderate", 1.0)


@pytest.mark.unit
def test_invalid_request_count_raises():
    with pytest.raises(ValueError, match="positive"):
        estimator.estimate_claude(
            _corpus(), "claude-opus-5", "", "moderate", 1.0, n_requests=0
        )


@pytest.mark.integration
@pytest.mark.parametrize(
    ("first", "second", "prompt_length", "short_cost", "old_cost", "observed_costs"),
    [
        # #5: 15 of each; p75 independently picks 60k input and 60k cache read.
        (
            TokenUsage(input_tokens=60_000, cache_read_tokens=40_000),
            TokenUsage(input_tokens=40_000, cache_read_tokens=60_000),
            100_000,
            0.0066,
            0.033,
            (0.0064, 0.0046),
        ),
        # #7: 15 of each; the synthetic p75 prompt is 120k, each real prompt 60k.
        (
            TokenUsage(input_tokens=60_000, output_tokens=1_000),
            TokenUsage(cache_read_tokens=60_000, output_tokens=1_000),
            60_000,
            0.0071,
            0.0355,
            (0.0065, 0.0011),
        ),
    ],
    ids=["pr5-mixed-cache-split", "pr7-mixed-cached-and-uncached"],
)
def test_haiku_tier_uses_joint_prompt_lengths_for_mixed_requests(
    tmp_path, first, second, prompt_length, short_cost, old_cost, observed_costs
):
    model = "claude-haiku-5-5"
    trained = _train_claude(tmp_path, [(model, first)] * 15 + [(model, second)] * 15)
    stats = trained["providers"]["claude"]["models"][model]
    tokens = stats["tokens_per_request"]
    assert tokens["input_tokens"]["p75"] + tokens["cache_read_tokens"]["p75"] == 120_000
    assert [
        claude_request_cost_usd(model, usage) for usage in (first, second)
    ] == pytest.approx(observed_costs)

    result = estimator.estimate_claude(
        trained, model, "mixed requests", "complex", calibration=1.0, n_requests=1
    )

    assert f"{model} history" in result.basis
    assert result.expected == pytest.approx(short_cost)
    assert result.expected < old_cost
    assert stats["prompt_tokens_per_request"] == summarize([prompt_length] * 30)


@pytest.mark.integration
@pytest.mark.parametrize("alias", ["claude-haiku-5.5", "  Claude-Haiku-5.5  "])
def test_haiku_model_aliases_use_the_same_joint_history(tmp_path, alias):
    model = "claude-haiku-5-5"
    requests = [
        (model, TokenUsage(input_tokens=60_000, output_tokens=1_000)),
    ] * 15 + [
        (model, TokenUsage(cache_read_tokens=60_000, output_tokens=1_000)),
    ] * 15
    requests += [
        (
            "claude-opus-5",
            TokenUsage(input_tokens=60_000, cache_read_tokens=60_000, output_tokens=1_000),
        )
    ] * 30
    trained = _train_claude(tmp_path, requests)
    section = trained["providers"]["claude"]
    own = section["models"][model]
    baseline = section["all_models"]
    for field in ("input_tokens", "cache_read_tokens"):
        assert own["tokens_per_request"][field]["p75"] == 60_000
        assert baseline["tokens_per_request"][field]["p75"] == 60_000
    assert own["prompt_tokens_per_request"]["p75"] == 60_000
    assert baseline["prompt_tokens_per_request"]["p75"] == 120_000

    canonical = estimator.estimate_claude(trained, model, "", "complex", 1.0, n_requests=1)
    selected = estimator.estimate_claude(trained, alias, "", "complex", 1.0, n_requests=1)

    assert canonical.expected == selected.expected == pytest.approx(0.0071)
    assert f"{model} history" in selected.basis
    assert "all-model baseline" not in selected.basis
    assert selected.model == alias


@pytest.mark.unit
def test_copilot_model_alias_uses_normalized_history_key():
    trained = _corpus()
    models = trained["providers"]["copilot"]["models"]
    models["claude-opus-4-8"] = models.pop("claude-opus-5")
    models["claude-opus-4-8"]["aic_per_request"] = summarize([15.0] * 20)

    canonical = estimator.estimate_copilot(
        trained, "claude-opus-4-8", "", "moderate", 1.0, n_requests=1
    )
    alias = estimator.estimate_copilot(
        trained, "claude-opus-4.8", "", "moderate", 1.0, n_requests=1
    )

    assert canonical.expected == alias.expected == pytest.approx(15.0)
    assert "claude-opus-4-8 history" in alias.basis
    assert "all-model baseline" not in alias.basis


@pytest.mark.integration
def test_haiku_estimate_selects_each_band_from_observed_prompt_percentiles(tmp_path):
    model = "claude-haiku-5-5"
    requests = [
        (model, TokenUsage(input_tokens=size, output_tokens=1_000))
        for size in (60_000, 100_000, 120_000)
        for _ in range(10)
    ]
    trained = _train_claude(tmp_path, requests)
    stats = trained["providers"]["claude"]["models"][model]["prompt_tokens_per_request"]
    assert stats["p25"] == 60_000
    assert stats["p50"] == 100_000  # exactly the threshold still uses short rates
    assert stats["p75"] == 120_000

    moderate = estimator.estimate_claude(
        trained, model, "", "moderate", calibration=1.0, n_requests=1
    )
    complex_ = estimator.estimate_claude(
        trained, model, "", "complex", calibration=1.0, n_requests=1
    )

    assert moderate.low == pytest.approx(0.0065)
    assert moderate.expected == pytest.approx(0.0105)
    assert moderate.high == pytest.approx(0.0625)
    assert complex_.low == moderate.expected
    assert complex_.expected == moderate.high
    assert complex_.high == moderate.high


@pytest.mark.integration
@pytest.mark.parametrize(
    ("complexity", "band", "sizes"),
    [
        ("epic", "p90", [98_737] * 16 + [102_947] * 2),
        ("quick", "p10", [91_459] * 2 + [100_949] * 18),
    ],
    ids=["epic-p90", "quick-p10"],
)
def test_haiku_interpolated_prompt_at_threshold_stays_short(tmp_path, complexity, band, sizes):
    model = "claude-haiku-5-5"
    requests = [
        (model, TokenUsage(input_tokens=size, output_tokens=1_000)) for size in sizes
    ]
    trained = _train_claude(tmp_path, requests)
    loaded = corpus.load(corpus.save(trained))
    result = estimator.estimate_claude(loaded, model, "", complexity, 1.0, n_requests=1)

    assert result.expected == pytest.approx(0.0105)
    assert "prompt lengths unavailable" not in result.basis
    stats = loaded["providers"]["claude"]["models"][model]
    assert stats["prompt_tokens_per_request"][band] == 100_000
    assert stats["tokens_per_request"]["input_tokens"][band] == 100_000


@pytest.mark.integration
def test_haiku_interpolated_prompt_just_above_threshold_uses_long_tier(tmp_path):
    model = "claude-haiku-5-5"
    requests = [
        (model, TokenUsage(input_tokens=size, output_tokens=1_000))
        for size in [98_737] * 16 + [102_948] * 2
    ]
    trained = _train_claude(tmp_path, requests)
    stats = trained["providers"]["claude"]["models"][model]
    assert stats["prompt_tokens_per_request"]["p90"] == 100_000.3

    epic = estimator.estimate_claude(trained, model, "", "epic", 1.0, n_requests=1)

    assert epic.expected == pytest.approx(0.05250015)


@pytest.mark.integration
def test_haiku_estimate_uses_all_model_prompt_stats_for_unseen_model(tmp_path):
    requests = [
        ("claude-opus-5", TokenUsage(input_tokens=120_000, output_tokens=1_000))
    ] * 30
    trained = _train_claude(tmp_path, requests)
    assert "claude-haiku-5-5" not in trained["providers"]["claude"]["models"]

    result = estimator.estimate_claude(
        trained, "claude-haiku-5-5", "", "complex", calibration=1.0, n_requests=1
    )

    assert "all-model baseline" in result.basis
    assert result.expected == pytest.approx(0.0625)


@pytest.mark.integration
def test_haiku_sparse_history_switches_prompt_source_at_minimum_sample_count(tmp_path):
    model = "claude-haiku-5-5"
    short = (model, TokenUsage(input_tokens=60_000, output_tokens=1_000))
    long = [
        TokenUsage(input_tokens=120_000, output_tokens=1_000),
        TokenUsage(cache_read_tokens=120_000, output_tokens=1_000),
        TokenUsage(cache_write_5m_tokens=120_000, output_tokens=1_000),
    ]
    other = [("claude-opus-5", usage) for usage in long for _ in range(12)]
    sparse = _train_claude(tmp_path / "sparse", [short] * 14 + other)
    sufficient = _train_claude(tmp_path / "sufficient", [short] * 15 + other)

    fallback = estimator.estimate_claude(sparse, model, "", "moderate", 1.0, n_requests=1)
    own = estimator.estimate_claude(sufficient, model, "", "moderate", 1.0, n_requests=1)

    # Both p50 marginal profiles have 60k input and 1k output. The all-model
    # joint p50 is 120k, but Haiku's own joint p50 is 60k.
    assert "all-model baseline" in fallback.basis
    assert fallback.expected == pytest.approx(0.0325)
    assert f"{model} history" in own.basis
    assert own.expected == pytest.approx(0.0065)


@pytest.mark.integration
@pytest.mark.parametrize("source_model", ["claude-opus-5", "claude-haiku-5-5"])
def test_legacy_v2_corpus_loads_and_uses_short_tier_without_prompt_stats(tmp_path, source_model):
    # v2 (current main) retained category summaries only and did not know Haiku 5.5.
    requests = [
        (source_model, TokenUsage(input_tokens=60_000, output_tokens=1_000)),
        (source_model, TokenUsage(cache_read_tokens=60_000, output_tokens=1_000)),
    ] * 15
    trained = _train_claude(tmp_path, requests)
    trained["version"] = 2
    section = trained["providers"]["claude"]
    for entry in [section["all_models"], *section["models"].values()]:
        entry.pop("prompt_tokens_per_request", None)
    path = corpus.save(trained)
    loaded = corpus.load(path)
    assert loaded["version"] == 2
    assert "prompt_tokens_per_request" not in loaded["providers"]["claude"]["all_models"]

    result = estimator.estimate_claude(
        loaded, "claude-haiku-5-5", "", "complex", calibration=1.0, n_requests=1
    )

    expected_basis = "history" if source_model == "claude-haiku-5-5" else "all-model baseline"
    assert expected_basis in result.basis
    assert "prompt lengths unavailable, using base tier" in result.basis
    assert result.expected == pytest.approx(0.0071)


@pytest.mark.unit
def test_empty_prompt_stats_fall_back_to_short_tier():
    trained = _corpus()
    models = trained["providers"]["claude"]["models"]
    stats = models["claude-haiku-5-5"] = models["claude-opus-5"]
    stats["prompt_tokens_per_request"] = {"count": 0}
    stats["tokens_per_request"]["input_tokens"] = summarize([60_000.0] * 100)
    stats["tokens_per_request"]["cache_read_tokens"] = summarize([60_000.0] * 100)
    stats["tokens_per_request"]["output_tokens"] = summarize([1_000.0] * 100)

    result = estimator.estimate_claude(
        trained, "claude-haiku-5-5", "", "complex", calibration=1.0, n_requests=1
    )

    assert result.expected == pytest.approx(0.0071)
    assert "retrain for observed tiers" in result.basis
