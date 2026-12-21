"""Task 1.5 (orchestrator-api): re-fetch the Orchestrator models page and, with a key, the
listing, and compare both with the price table.

Deselected by default (``-m 'not live'``) and not part of CI. Run deliberately::

    PERPLEXITY_API_KEY=... uv run pytest -m live tests/test_pricing_orchestrator_live.py

The page needs no key; the listing is free but needs one. Without a key only the page is checked.
"""

import os
from decimal import Decimal

import httpx2
import pytest
from orchestrator_page import PAGE_URL, extract_model_page, parse_models
from test_pricing_orchestrator_table import DOC

from mcp_perplexity_pro.pricing import ORCHESTRATOR_PRICES

pytestmark = [pytest.mark.live, pytest.mark.allow_network]

LISTING_URL = "https://api.perplexity.ai/orchestrator/v1/models"


def per_token(value) -> int:
    return int(Decimal(str(value)) * 1000)


def table_differences(doc: dict) -> list[str]:
    out = [f"id only on one side: {m}" for m in sorted(set(doc) ^ set(ORCHESTRATOR_PRICES))]
    for model in sorted(set(doc) & set(ORCHESTRATOR_PRICES)):
        row, d = ORCHESTRATOR_PRICES[model], doc[model]
        if row.usage_tier != d["tier"]:
            out.append(f"{model}: tier {row.usage_tier} vs page {d['tier']}")
        if (row.input, row.output, row.cache_read) != tuple(
            d[k]["base"] for k in ("input", "output", "cache_read")
        ):
            out.append(f"{model}: base rates differ from the page")
        long = row.long_context
        if ("long" in d["input"]) != (long is not None):
            out.append(f"{model}: long-context row presence differs")
        elif long is not None and (
            f"{long.op}{long.threshold // 1000}k" != d["input"]["boundary"]
            or (long.input, long.output, long.cache_read)
            != tuple(d[k]["long"] for k in ("input", "output", "cache_read"))
        ):
            out.append(f"{model}: long-context rates or boundary differ from the page")
    return out


async def test_live_page_matches_the_table_and_the_recorded_page():
    async with httpx2.AsyncClient(follow_redirects=True, timeout=30) as http:
        response = await http.get(PAGE_URL)
    response.raise_for_status()
    live = parse_models(extract_model_page(response.text)["tabs"])
    assert table_differences(live) == []
    assert live == DOC  # the recorded page is still the live page


async def test_live_listing_matches_the_table_where_the_page_documents_the_model():
    key = os.environ.get("PERPLEXITY_API_KEY")
    if not key:
        pytest.skip("PERPLEXITY_API_KEY is not set; the listing needs it")
    async with httpx2.AsyncClient(timeout=30) as http:
        response = await http.get(LISTING_URL, headers={"Authorization": f"Bearer {key}"})
    response.raise_for_status()
    differences = []
    for entry in response.json()["data"]:
        row = ORCHESTRATOR_PRICES.get(entry["id"])
        if row is None:
            continue  # non-text models and ids the page lacks are not priced (see the report)
        p = entry["pricing"]
        if (row.input, row.output, row.cache_read) != tuple(
            per_token(p[k]) for k in ("input", "output", "cache_read")
        ):
            differences.append(f"{entry['id']}: base rates")
        expected = per_token(p["cache_write"]) if "cache_write" in p else None
        if row.cache_write != expected:
            differences.append(f"{entry['id']}: cache write {row.cache_write} vs {expected}")
    assert differences == []
