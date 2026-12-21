"""Task 1.3 (orchestrator-api): ``orchestrator_cost_nano`` (orchestrator-pricing-tiers
"Cost from tokens", "Cache counts", "Long-context rates", "Unpriceable calls are unknown")."""

import json

import pytest
from fixture_support import FIXTURE_DIR

from mcp_perplexity_pro.pricing import orchestrator_cost_nano as cost

LUNA = "openai/gpt-6-luna"


def usage(name):
    return json.loads((FIXTURE_DIR / f"{name}.json").read_text())["usage"]


def test_plain_call_is_3700():
    assert cost(LUNA, 12, 5, 0, 0) == 3700
    assert cost(LUNA, 12, 5) == 3700  # cache counts default to omitted, which is 0


def test_recorded_cache_write_call_is_361050():
    u = usage("orchestrator_chat_cache_write")
    write = u["prompt_tokens_details"]["cache_write_tokens"]
    assert (u["prompt_tokens"], u["completion_tokens"], write) == (2869, 5, 2866)
    assert cost(LUNA, 2869, 5, 0, 2866) == 3 * 100 + 2866 * 125 + 5 * 500 == 361_050


def test_recorded_cache_read_call_is_31460():
    u = usage("orchestrator_chat_cache_read")
    read = u["prompt_tokens_details"]["cached_tokens"]
    assert cost(LUNA, 2869, 5, read, 0) == 3 * 100 + 2866 * 10 + 5 * 500 == 31_460


def test_the_three_worked_examples_together():
    assert [
        cost(LUNA, 12, 5, 0, 0),
        cost(LUNA, 2869, 5, 0, 2866),
        cost(LUNA, 2869, 5, 2866, 0),
    ] == [
        3700,
        361_050,
        31_460,
    ]


def test_completion_tokens_include_reasoning_and_are_charged_once():
    # 100 completion tokens (80 of them reasoning) cost 100 x output, never 180
    assert cost(LUNA, 0, 100) == 100 * 500


def test_above_the_long_context_threshold_the_long_rates_apply_throughout():
    assert cost("openai/gpt-6.1-sol", 300_000, 1_000) == 300_000 * 4000 + 1_000 * 15_000
    assert cost("openai/gpt-6.1-sol", 300_000, 1_000) == 1_215_000_000


def test_long_context_cache_read_uses_the_long_cache_read_rate():
    assert cost("openai/gpt-6.1-sol", 300_000, 0, 100_000, 0) == 200_000 * 4000 + 100_000 * 200


@pytest.mark.parametrize(
    ("model", "prompt", "per_input", "per_output"),
    [
        ("openai/gpt-6.1-sol", 272_000, 2000, 10_000),
        ("openai/gpt-6.1-sol", 272_001, 4000, 15_000),
        ("xai/grok-4.7", 199_999, 2000, 6000),
        ("xai/grok-4.7", 200_000, 4000, 12_000),
        ("anthropic/claude-haiku-5-5", 100_000, 100, 500),
        ("anthropic/claude-haiku-5-5", 100_001, 500, 2500),
    ],
)
def test_boundaries_follow_the_pages_wording(model, prompt, per_input, per_output):
    assert cost(model, prompt, 10) == prompt * per_input + 10 * per_output


def test_a_long_context_call_with_a_cache_write_is_unknown():
    assert cost("openai/gpt-6.1-sol", 300_000, 5, 0, 1) is None


def test_the_boundary_token_count_with_a_cache_write_is_unknown_never_mixed_rates():
    assert cost("xai/grok-4.7", 200_000, 5, 0, 10) is None
    assert cost("xai/grok-4.7", 199_999, 5, 0, 10) is not None


def test_a_missing_cache_write_rate_is_unknown_only_when_the_count_is_positive():
    assert cost("perplexity/kimi-k3", 100, 5, 0, 1) is None
    assert cost("perplexity/kimi-k3", 100, 5, 0, 0) == 100 * 3000 + 5 * 15_000


def test_a_model_not_in_the_table_is_unknown():
    for model in ("openai/gpt-5", "perplexity/auto", "openai/gpt-image-2", "nope", ""):
        assert cost(model, 10, 5) is None


def test_cache_counts_above_the_prompt_are_unknown():
    assert cost(LUNA, 10, 5, 6, 5) is None
    assert cost(LUNA, 10, 5, 11, 0) is None
    assert cost(LUNA, 10, 5, 5, 5) is not None  # exactly the prompt is fine


@pytest.mark.parametrize("bad", [True, False, -1, 1.5, "5", None, [1], 10**12 + 1, 10**30])
def test_unusable_counts_are_unknown_and_never_raise(bad):
    assert cost(LUNA, bad, 5) is None
    assert cost(LUNA, 12, bad) is None
    assert cost(LUNA, 12, 5, bad, 0) is None
    assert cost(LUNA, 12, 5, 0, bad) is None


@pytest.mark.parametrize("model", [None, 5, ["a"], {"a": 1}, b"x", object()])
def test_a_model_that_is_not_text_is_unknown_and_never_raises(model):
    assert cost(model, 12, 5) is None


def test_the_largest_valid_counts_are_priced_exactly():
    assert cost(LUNA, 10**12, 0) is not None and isinstance(cost(LUNA, 10**12, 0), int)


def test_an_omitted_cache_figure_is_zero_but_an_unreadable_one_is_unknown():
    assert cost(LUNA, 2869, 5, 0, 0) == 2869 * 100 + 5 * 500
    assert cost(LUNA, 2869, 5, None, 0) is None  # what the parser gives for a malformed figure
