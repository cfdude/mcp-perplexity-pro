"""Task 6.2 (orchestrator-api): the inverse of each operation the change adds. Where an inverse
is a code path (a model removed from the table, a revert of the family) it is exercised here."""

import json

import pytest
from fixture_support import FIXTURE_DIR
from sqlalchemy import text

from mcp_perplexity_pro import usage as usage_module
from mcp_perplexity_pro.orchestrator import orchestrator_usage, tier_report
from mcp_perplexity_pro.pricing import (
    ORCHESTRATOR_PRICES,
    ORCHESTRATOR_PRICES_AS_OF,
    PRICES_AS_OF,
)
from mcp_perplexity_pro.search import search_usage
from mcp_perplexity_pro.storage.session import unit_of_work
from mcp_perplexity_pro.usage import record_usage
from mcp_perplexity_pro.usage_report import usage_report

LUNA = "openai/gpt-6-luna"


def raw_usage():
    return json.loads((FIXTURE_DIR / "orchestrator_chat_direct.json").read_text())["usage"]


async def rows(engine):
    async with engine.connect() as conn:
        return [dict(r._mapping) for r in await conn.execute(text("SELECT * FROM usage_events"))]


def test_a_model_removed_from_the_table_makes_the_call_cost_unknown(monkeypatch):
    assert orchestrator_usage(raw_usage(), LUNA).cost_source == "computed"
    monkeypatch.delitem(ORCHESTRATOR_PRICES, LUNA)
    parsed = orchestrator_usage(raw_usage(), LUNA)
    assert (parsed.cost_nano_usd, parsed.cost_source) == (0, "none")
    assert parsed.input_tokens == 12  # the tokens survive the removal


def test_a_model_removed_from_the_table_is_reported_unknown_when_still_listed(monkeypatch):
    listing = {"data": [{"id": LUNA, "pricing": {"unit": "usd_per_1m_tokens"}}]}
    assert LUNA in tier_report(listing).callable
    monkeypatch.delitem(ORCHESTRATOR_PRICES, LUNA)
    assert tier_report(listing).unknown == [LUNA]


def test_the_default_stamp_is_still_the_2026_10_29_documented_prices_date():
    assert PRICES_AS_OF == "2026-10-29"
    assert search_usage("fast").price_table == "2026-10-29"
    assert orchestrator_usage(raw_usage(), LUNA).price_table == ORCHESTRATOR_PRICES_AS_OF


async def test_old_rows_keep_their_stamp_beside_an_orchestrator_row(storage_engine):
    await record_usage(
        storage_engine, tool="perplexity_search", api="search", usage=search_usage("fast")
    )
    await record_usage(
        storage_engine,
        tool="t",
        api="orchestrator",
        usage=orchestrator_usage(raw_usage(), LUNA),
        model=LUNA,
        request_id="chatcmpl-i",
    )
    stamps = {r["api"]: r["price_table"] for r in await rows(storage_engine)}
    assert stamps == {"search": "2026-10-29", "orchestrator": ORCHESTRATOR_PRICES_AS_OF}


async def test_after_a_revert_of_the_family_stored_events_are_still_reported(
    storage_engine, monkeypatch
):
    await record_usage(
        storage_engine,
        tool="t",
        api="orchestrator",
        usage=orchestrator_usage(raw_usage(), LUNA),
        model=LUNA,
        request_id="chatcmpl-r",
    )
    # simulate the revert: the recorder no longer knows the family
    monkeypatch.setattr(
        usage_module, "API_FAMILIES", ("agent", "search", "embeddings", "decisions")
    )
    assert await record_usage(storage_engine, tool="t", api="orchestrator") is False
    async with unit_of_work(storage_engine, write=False) as session:
        report = await usage_report(session, group_by="api")
    keys = {g.key: g.measures for g in report.groups}
    assert keys["orchestrator"].calls == 1 and keys["orchestrator"].cost_nano_usd == 3700
    assert len(await rows(storage_engine)) == 1  # the refused write stored nothing new


@pytest.mark.parametrize("model", [LUNA, "xai/grok-4.7"])
def test_adding_a_model_is_priced_only_with_a_row(monkeypatch, model):
    row = ORCHESTRATOR_PRICES[model]
    monkeypatch.delitem(ORCHESTRATOR_PRICES, model)
    assert orchestrator_usage(raw_usage(), model).cost_source == "none"
    monkeypatch.setitem(ORCHESTRATOR_PRICES, model, row)
    assert orchestrator_usage(raw_usage(), model).cost_source == "computed"
