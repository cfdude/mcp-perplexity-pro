"""Task 4.3 (orchestrator-api): ``orchestrator.tier_report`` (orchestrator-pricing-tiers
"Tier-aware listing report" and "Implied tier range")."""

import copy
import json
import socket

import pytest
from fixture_support import FIXTURE_DIR

from mcp_perplexity_pro.models import OrchestratorListing
from mcp_perplexity_pro.orchestrator import tier_report
from mcp_perplexity_pro.pricing import ORCHESTRATOR_NON_TEXT_MODELS, ORCHESTRATOR_PRICES

PAGE = json.loads((FIXTURE_DIR / "orchestrator_models_page.json").read_text())


def recorded():
    return json.loads((FIXTURE_DIR / "orchestrator_models_200.json").read_text())


def entry(model_id, unit="usd_per_1m_tokens"):
    return {
        "id": model_id,
        "object": "model",
        "pricing": {"input": 1, "output": 2, "cache_read": 0.1, "unit": unit},
    }


def tier2_ids():
    return sorted(m for m, p in ORCHESTRATOR_PRICES.items() if p.usage_tier >= 2)


def test_the_non_text_constant_is_the_pages_image_and_video_ids():
    assert set(ORCHESTRATOR_NON_TEXT_MODELS) == set(PAGE["excluded_non_text_models"])
    assert not set(ORCHESTRATOR_NON_TEXT_MODELS) & set(ORCHESTRATOR_PRICES)


def test_recorded_listing_tier_1_account():
    raw = recorded()
    listed = {e["id"] for e in raw["data"]}
    report = tier_report(raw)
    assert set(report.callable) == listed & set(ORCHESTRATOR_PRICES)
    assert set(report.not_callable) == set(tier2_ids())
    assert set(report.non_text) == listed & set(ORCHESTRATOR_NON_TEXT_MODELS)
    assert report.unknown == ["openai/gpt-5"]  # on neither list of the page
    assert report.documented_not_listed == []
    assert (report.tier_min, report.tier_max) == (1, 1)
    # every listed id is accounted for exactly once
    placed = [*report.callable, *report.non_text, *report.unknown]
    assert sorted(placed) == sorted(listed)


def test_non_text_models_are_never_callable_text_and_never_unknown():
    report = tier_report(recorded())
    assert report.non_text
    assert not set(report.non_text) & (set(report.callable) | set(report.unknown))


def test_the_listing_object_of_the_client_is_accepted_too():
    raw = recorded()
    listing = OrchestratorListing.model_validate(raw)
    assert tier_report(listing) == tier_report(raw)


def test_a_new_text_model_is_reported_unknown_to_the_table():
    raw = recorded()
    raw["data"].append(entry("vendor/brand-new-model"))
    report = tier_report(raw)
    assert "vendor/brand-new-model" in report.unknown
    assert "vendor/brand-new-model" not in report.callable
    assert (report.tier_min, report.tier_max) == (1, 1)  # an unknown model bounds nothing


def test_a_higher_tier_account_has_lower_bound_2_and_no_upper_bound():
    raw = recorded()
    raw["data"].extend(entry(m) for m in tier2_ids())
    report = tier_report(raw)
    assert (report.tier_min, report.tier_max) == (2, None)
    assert report.not_callable == []
    assert set(tier2_ids()) <= set(report.callable)


def test_a_retired_or_lagging_tier_0_model_is_documented_not_listed_and_range_stays_1_to_1():
    raw = recorded()
    tier0 = next(m for m, p in ORCHESTRATOR_PRICES.items() if p.usage_tier == 0)
    raw["data"] = [e for e in raw["data"] if e["id"] != tier0]
    report = tier_report(raw)
    assert report.documented_not_listed == [tier0]
    assert tier0 not in report.not_callable
    assert (report.tier_min, report.tier_max) == (1, 1)
    assert report.tier_max >= report.tier_min


def test_an_unlisted_tier_1_model_does_not_bound_a_tier_2_account():
    raw = recorded()
    raw["data"].extend(entry(m) for m in tier2_ids())
    tier1 = next(m for m, p in ORCHESTRATOR_PRICES.items() if p.usage_tier == 1)
    raw["data"] = [e for e in raw["data"] if e["id"] != tier1]
    report = tier_report(raw)
    assert report.documented_not_listed == [tier1]
    assert (report.tier_min, report.tier_max) == (2, None)


def test_the_range_is_never_impossible_whatever_is_listed():
    for tier in (0, 1, 2):
        raw = {"data": [entry(m) for m, p in ORCHESTRATOR_PRICES.items() if p.usage_tier <= tier]}
        report = tier_report(raw)
        assert report.tier_max is None or report.tier_max >= report.tier_min


def test_auto_is_neither_listed_nor_reported_missing():
    raw = recorded()
    assert "perplexity/auto" not in {e["id"] for e in raw["data"]}
    text = tier_report(raw).as_text()
    assert "perplexity/auto" not in text
    report = tier_report(raw)
    assert "perplexity/auto" not in [
        *report.callable,
        *report.not_callable,
        *report.documented_not_listed,
        *report.unknown,
        *report.non_text,
    ]


def test_entries_priced_in_another_unit_are_ignored():
    raw = recorded()
    raw["data"].append(entry("vendor/per-image", unit="usd_per_image"))
    raw["data"].append(entry("openai/gpt-6-luna", unit="usd_per_second"))
    base = tier_report(recorded())
    report = tier_report(raw)
    assert "vendor/per-image" not in report.unknown
    assert report.callable == base.callable  # the odd luna entry is ignored, not double counted
    assert report.unknown == base.unknown


def test_the_output_states_the_zero_data_retention_caveat():
    report = tier_report(recorded())
    assert "zero data retention" in report.caveat and "403" in report.caveat
    assert report.caveat in report.as_text()


def test_the_text_names_each_class_of_model():
    text = tier_report(recorded()).as_text()
    for needle in ("callable", "not callable", "non-text", "unknown to the table", "tier"):
        assert needle in text


@pytest.mark.parametrize("raw", [None, {}, {"data": None}, {"data": [5, None, {"x": 1}]}, "x", []])
def test_a_malformed_listing_gives_an_empty_report_and_never_raises(raw):
    report = tier_report(raw)
    assert report.callable == [] and report.unknown == []


def test_it_makes_no_network_call(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the report touched the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    assert tier_report(copy.deepcopy(recorded())).callable
