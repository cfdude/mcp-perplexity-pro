"""Task 1.2 (orchestrator-api): the Orchestrator price table equals the recorded documentation
page and the recorded listing (orchestrator-pricing-tiers "Dated Orchestrator price table",
"Price table scope", "Minimum usage tier per model"). The live re-check is task 1.5."""

import json
from decimal import Decimal

import pytest
from fixture_support import FIXTURE_DIR
from orchestrator_page import PAGE_URL, parse_models

from mcp_perplexity_pro import pricing

PAGE = json.loads((FIXTURE_DIR / "orchestrator_models_page.json").read_text())
PAGE_META = json.loads((FIXTURE_DIR / "orchestrator_models_page.meta.json").read_text())
LISTING = json.loads((FIXTURE_DIR / "orchestrator_models_200.json").read_text())["data"]
LISTING_META = json.loads((FIXTURE_DIR / "orchestrator_models_200.meta.json").read_text())
DOC = parse_models(PAGE["tabs"])
TABLE = pricing.ORCHESTRATOR_PRICES
LISTED = {e["id"]: e["pricing"] for e in LISTING}


def per_token(dollars_per_million) -> int:
    value = Decimal(str(dollars_per_million)) * 1000
    assert value == value.to_integral_value()
    return int(value)


def test_the_table_is_dated_by_the_capture_day_of_both_sources():
    assert pricing.ORCHESTRATOR_PRICES_AS_OF == PAGE_META["capture_date"]
    assert pricing.ORCHESTRATOR_PRICES_AS_OF == LISTING_META["capture_date"]
    assert pricing.ORCHESTRATOR_PRICES_SOURCE == PAGE_URL == PAGE["source"]
    assert pricing.ORCHESTRATOR_PRICES_AS_OF != pricing.PRICES_AS_OF  # a second, separate date


def test_the_id_sets_equal_the_pages_text_model_ids():
    assert set(TABLE) == set(DOC)


def test_usage_tiers_equal_the_pages_tier_column():
    assert {m: p.usage_tier for m, p in TABLE.items()} == {m: d["tier"] for m, d in DOC.items()}


def test_base_rates_equal_the_page():
    for model, doc in DOC.items():
        row = TABLE[model]
        assert (row.input, row.output, row.cache_read) == (
            doc["input"]["base"],
            doc["output"]["base"],
            doc["cache_read"]["base"],
        ), model


def test_long_context_rows_equal_the_page_threshold_boundary_and_rates():
    for model, doc in DOC.items():
        row = TABLE[model].long_context
        if "long" not in doc["input"]:
            assert row is None, model
            continue
        boundary = doc["input"]["boundary"]  # ">272k", ">=200k", ">100k"
        assert row is not None, model
        assert f"{row.op}{row.threshold // 1000}k" == boundary, model
        assert (row.input, row.output, row.cache_read) == (
            doc["input"]["long"],
            doc["output"]["long"],
            doc["cache_read"]["long"],
        ), model


@pytest.mark.parametrize(
    ("model", "op", "threshold"),
    [
        ("openai/gpt-6.1-sol", ">", 272_000),
        ("openai/gpt-6-luna", ">", 272_000),
        ("xai/grok-4.7", ">=", 200_000),
        ("anthropic/claude-haiku-5-5", ">", 100_000),
    ],
)
def test_the_boundary_wording_of_each_vendor(model, op, threshold):
    row = TABLE[model].long_context
    assert (row.op, row.threshold) == (op, threshold)


def test_models_without_a_long_context_range_have_none():
    assert TABLE["openai/gpt-5.4-mini"].long_context is None
    assert TABLE["google/gemini-3.5-flash"].long_context is None


def test_the_listing_agrees_on_every_listed_model_that_the_page_documents():
    checked = 0
    for model, pricing_ in LISTED.items():
        if model not in DOC:
            continue
        assert pricing_["unit"] == "usd_per_1m_tokens"
        row = TABLE[model]
        assert (row.input, row.output, row.cache_read) == (
            per_token(pricing_["input"]),
            per_token(pricing_["output"]),
            per_token(pricing_["cache_read"]),
        ), model
        expected = per_token(pricing_["cache_write"]) if "cache_write" in pricing_ else None
        assert row.cache_write == expected, model
        checked += 1
    assert checked > 0


def test_cache_write_comes_from_the_listing_only():
    for model, row in TABLE.items():
        if model not in LISTED:  # a model above the account's tier
            assert row.cache_write is None, model
        elif "cache_write" not in LISTED[model]:
            assert row.cache_write is None, model
    hidden = set(TABLE) - set(LISTED)
    assert hidden and all(TABLE[m].cache_write is None for m in hidden)


def test_the_listing_states_xai_cache_write_at_one_times_input_not_the_pages_rule():
    row = TABLE["xai/grok-4.7"]
    assert row.cache_write == row.input


def test_auto_is_not_priced():
    assert "perplexity/auto" not in TABLE


def test_image_and_video_models_are_not_priced_even_when_the_listing_holds_them():
    excluded = PAGE["excluded_non_text_models"]
    assert excluded, "the recorded page has Image Models and Video Models tables"
    assert not set(excluded) & set(TABLE)
    assert set(excluded) & set(LISTED), "the recorded listing also holds some of those ids"


def test_every_rate_is_a_non_negative_integer_and_a_priced_model_is_never_free():
    for model, row in TABLE.items():
        for value in (row.input, row.output, row.cache_read):
            assert isinstance(value, int) and not isinstance(value, bool) and value > 0, model
        if row.cache_write is not None:
            assert isinstance(row.cache_write, int) and row.cache_write > 0, model


def test_the_two_expiring_gemini_rows_carry_a_comment_about_2026_12_31():
    text = open(pricing.__file__).read()
    head, _, rest = text.partition('"google/gemini-3.8-flash"')
    assert "2026-12-31" in head.rsplit("\n\n", 1)[-1] or "2026-12-31" in head[-400:]
    assert any("2026-12-31" in note for note in PAGE["tabs"]["Google"]["notes"]) or any(
        "December 31, 2026" in note for note in PAGE["tabs"]["Google"]["notes"]
    )
