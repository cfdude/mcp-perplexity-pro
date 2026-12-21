"""Task 2.3 (orchestrator-api): ``orchestrator.orchestrator_usage`` and the usage-recording
requirement "Orchestrator cost is computed from tokens at the served model"."""

import json

import pytest
from fixture_support import FIXTURE_DIR
from sqlalchemy import text

from mcp_perplexity_pro.orchestrator import orchestrator_usage
from mcp_perplexity_pro.pricing import ORCHESTRATOR_PRICES_AS_OF
from mcp_perplexity_pro.usage import record_usage


def usage(name):
    return json.loads((FIXTURE_DIR / f"{name}.json").read_text())["usage"]


async def rows(engine):
    async with engine.connect() as conn:
        result = await conn.execute(text("SELECT * FROM usage_events ORDER BY id"))
        return [dict(r._mapping) for r in result]


def test_a_priced_call_is_computed_at_the_served_model_with_the_orchestrator_date():
    parsed = orchestrator_usage(usage("orchestrator_chat_direct"), "openai/gpt-6-luna")
    assert (parsed.cost_nano_usd, parsed.cost_source) == (3700, "computed")
    assert parsed.price_table == ORCHESTRATOR_PRICES_AS_OF == "2026-12-20"
    assert (parsed.input_tokens, parsed.output_tokens) == (12, 5)


def test_the_recorded_cache_calls_price_to_the_worked_examples():
    write = orchestrator_usage(usage("orchestrator_chat_cache_write"), "openai/gpt-6-luna")
    read = orchestrator_usage(usage("orchestrator_chat_cache_read"), "openai/gpt-6-luna")
    assert write.cost_nano_usd == 361_050 and write.cache_creation_tokens == 2866
    assert read.cost_nano_usd == 31_460 and read.cache_read_tokens == 2866
    assert read.cached_tokens is None and read.raw == usage("orchestrator_chat_cache_read")


def test_the_requested_auto_name_is_never_priced():
    parsed = orchestrator_usage(usage("orchestrator_chat_direct"), "perplexity/auto")
    assert (parsed.cost_nano_usd, parsed.cost_source) == (0, "none")
    assert parsed.input_tokens == 12  # the tokens are still kept


@pytest.mark.parametrize("served", ["not/in-table", "", None, 5])
def test_an_unknown_served_model_is_cost_none_with_tokens_kept(served):
    parsed = orchestrator_usage(usage("orchestrator_chat_direct"), served)
    assert (parsed.cost_nano_usd, parsed.cost_source, parsed.price_table) == (0, "none", None)
    assert (parsed.input_tokens, parsed.output_tokens) == (12, 5)


def test_an_unreadable_cache_figure_is_cost_none_tokens_kept():
    raw = {"prompt_tokens": 2869, "completion_tokens": 5, "prompt_tokens_details": [1]}
    parsed = orchestrator_usage(raw, "openai/gpt-6-luna")
    assert (parsed.cost_source, parsed.input_tokens, parsed.cache_read_tokens) == (
        "none",
        2869,
        None,
    )


@pytest.mark.parametrize("raw", [None, "x", 5, [1], {}, {"prompt_tokens": 12}])
def test_missing_or_partial_usage_is_unknown_and_never_raises(raw):
    assert orchestrator_usage(raw, "openai/gpt-6-luna").cost_source == "none"


async def test_a_routed_call_is_stored_at_the_served_model_with_the_requested_preset(
    storage_engine,
):
    await record_usage(
        storage_engine,
        tool="routing_arm",
        api="orchestrator",
        usage=orchestrator_usage(usage("orchestrator_chat_direct"), "openai/gpt-6-luna"),
        model="openai/gpt-6-luna",
        preset="perplexity/auto",
        request_id="chatcmpl-1",
    )
    (row,) = await rows(storage_engine)
    assert (row["model"], row["preset"]) == ("openai/gpt-6-luna", "perplexity/auto")
    assert (row["cost_nano_usd"], row["cost_source"], row["price_table"]) == (
        3700,
        "computed",
        "2026-12-20",
    )


async def test_an_unknown_model_event_has_cost_zero_source_none_and_its_tokens(storage_engine):
    await record_usage(
        storage_engine,
        tool="t",
        api="orchestrator",
        usage=orchestrator_usage(usage("orchestrator_chat_direct"), "new/model"),
        model="new/model",
        request_id="chatcmpl-2",
    )
    (row,) = await rows(storage_engine)
    assert (row["cost_nano_usd"], row["cost_source"], row["price_table"]) == (0, "none", None)
    assert (row["input_tokens"], row["output_tokens"]) == (12, 5)


async def test_a_failed_402_call_is_one_event_forbidden_cost_zero(storage_engine):
    await record_usage(
        storage_engine, tool="t", api="orchestrator", status="forbidden", preset="a/b"
    )
    (row,) = await rows(storage_engine)
    assert (row["status"], row["cost_nano_usd"], row["cost_source"]) == ("forbidden", 0, "none")


async def test_the_same_successful_response_id_is_recorded_once(storage_engine):
    for _ in range(2):
        await record_usage(
            storage_engine,
            tool="t",
            api="orchestrator",
            usage=orchestrator_usage(usage("orchestrator_chat_direct"), "openai/gpt-6-luna"),
            model="openai/gpt-6-luna",
            request_id="chatcmpl-same",
        )
    assert len(await rows(storage_engine)) == 1
