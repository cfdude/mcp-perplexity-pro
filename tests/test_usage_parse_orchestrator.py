"""Task 2.1 (orchestrator-api): ``usage_from_orchestrator_response``, its registration and the
``orchestrator`` family (usage-recording "Orchestrator usage parsing" and its rules)."""

import json
import logging

import pytest
from fixture_support import FIXTURE_DIR
from sqlalchemy import text

from mcp_perplexity_pro.usage import (
    _PARSERS,
    API_FAMILIES,
    record_usage,
    usage_from_orchestrator_response,
)


def recorded(name):
    return json.loads((FIXTURE_DIR / f"{name}.json").read_text())["usage"]


async def rows(engine):
    async with engine.connect() as conn:
        result = await conn.execute(text("SELECT * FROM usage_events ORDER BY id"))
        return [dict(r._mapping) for r in result]


def test_recorded_cache_write_response():
    usage = usage_from_orchestrator_response(recorded("orchestrator_chat_cache_write"))
    assert (usage.input_tokens, usage.output_tokens, usage.total_tokens) == (2869, 5, 2874)
    assert (usage.cache_creation_tokens, usage.cache_read_tokens, usage.reasoning_tokens) == (
        2866,
        0,
        0,
    )
    assert (usage.cost_nano_usd, usage.cost_source) == (0, "none")
    assert usage.raw == recorded("orchestrator_chat_cache_write")


def test_recorded_cache_read_response_leaves_the_agent_family_field_unknown():
    usage = usage_from_orchestrator_response(recorded("orchestrator_chat_cache_read"))
    assert usage.input_tokens == 2869
    assert (usage.cache_read_tokens, usage.cache_creation_tokens) == (2866, 0)
    assert usage.cached_tokens is None
    assert usage.cost_source == "none"


def test_recorded_direct_response_is_plain():
    usage = usage_from_orchestrator_response(recorded("orchestrator_chat_direct"))
    assert (usage.input_tokens, usage.output_tokens) == (12, 5)
    assert (usage.cache_read_tokens, usage.cache_creation_tokens) == (0, 0)


@pytest.mark.parametrize(
    "usage",
    [
        {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11},
        {"prompt_tokens": 9, "completion_tokens": 2, "prompt_tokens_details": {}},
        {"prompt_tokens": 9, "completion_tokens": 2, "prompt_tokens_details": {"audio_tokens": 0}},
    ],
)
def test_an_omitted_cache_figure_is_zero_never_unknown(usage):
    parsed = usage_from_orchestrator_response(usage)
    assert (parsed.cache_read_tokens, parsed.cache_creation_tokens) == (0, 0)


def test_an_omitted_reasoning_figure_is_unknown_not_zero():
    parsed = usage_from_orchestrator_response({"prompt_tokens": 9, "completion_tokens": 2})
    assert parsed.reasoning_tokens is None


def test_reasoning_tokens_are_kept_and_not_netted_from_the_output():
    parsed = usage_from_orchestrator_response(
        {
            "prompt_tokens": 9,
            "completion_tokens": 100,
            "completion_tokens_details": {"reasoning_tokens": 80},
        }
    )
    assert (parsed.output_tokens, parsed.reasoning_tokens) == (100, 80)


def test_overlapping_figures_are_never_netted():
    parsed = usage_from_orchestrator_response(
        {
            "prompt_tokens": 2869,
            "completion_tokens": 5,
            "total_tokens": 2874,
            "prompt_tokens_details": {"cached_tokens": 2866, "cache_write_tokens": 0},
        }
    )
    assert parsed.input_tokens == 2869 and parsed.cache_read_tokens == 2866


def test_malformed_details_are_unknown_alone_and_each_problem_is_logged(caplog):
    with caplog.at_level(logging.WARNING):
        parsed = usage_from_orchestrator_response(
            {
                "prompt_tokens": 2869,
                "completion_tokens": "5",
                "total_tokens": 2874,
                "prompt_tokens_details": [1, 2],
            }
        )
    assert (parsed.cache_read_tokens, parsed.cache_creation_tokens) == (None, None)
    assert parsed.output_tokens is None
    assert (parsed.input_tokens, parsed.total_tokens) == (2869, 2874)
    assert parsed.cost_source == "none"
    assert "prompt_tokens_details" in caplog.text and "completion_tokens" in caplog.text
    assert "2869" not in caplog.text  # names, never values


@pytest.mark.parametrize("bad", ["3", True, -1, 1.5, None, 10**13])
def test_one_unreadable_cache_figure_is_unknown_and_its_sibling_survives(bad):
    parsed = usage_from_orchestrator_response(
        {
            "prompt_tokens": 10,
            "completion_tokens": 1,
            "prompt_tokens_details": {"cached_tokens": bad, "cache_write_tokens": 4},
        }
    )
    assert parsed.cache_read_tokens is None and parsed.cache_creation_tokens == 4


@pytest.mark.parametrize("raw", [None, "x", 5, [1]])
def test_a_missing_or_non_mapping_usage_is_empty(raw):
    usage = usage_from_orchestrator_response(raw)
    assert usage.cost_source == "none" and usage.input_tokens is None


def test_the_parser_never_raises_on_hostile_input():
    class Hostile(dict):
        def get(self, *args):
            raise RuntimeError("boom")

    assert usage_from_orchestrator_response(Hostile(prompt_tokens=1)).input_tokens is None


def test_the_family_and_its_parser_are_registered():
    assert "orchestrator" in API_FAMILIES
    assert set(_PARSERS) == {"agent", "embeddings", "orchestrator"}


async def test_record_usage_accepts_the_family_and_parses_a_raw_mapping(storage_engine):
    stored = await record_usage(
        storage_engine,
        tool="routing_arm",
        api="orchestrator",
        usage=recorded("orchestrator_chat_cache_write"),
        model="openai/gpt-6-luna",
        preset="perplexity/auto",
        request_id="chatcmpl-x",
    )
    assert stored is True
    (row,) = await rows(storage_engine)
    assert (row["api"], row["tool"], row["model"], row["preset"]) == (
        "orchestrator",
        "routing_arm",
        "openai/gpt-6-luna",
        "perplexity/auto",
    )
    assert (row["input_tokens"], row["cache_creation_tokens"], row["cache_read_tokens"]) == (
        2869,
        2866,
        0,
    )
    assert row["cached_tokens"] is None and (row["cost_nano_usd"], row["cost_source"]) == (
        0,
        "none",
    )
    assert json.loads(row["usage_json"]) == recorded("orchestrator_chat_cache_write")


@pytest.mark.parametrize("api", ["Orchestrator", "orchestrator ", "orchestrate", "chat"])
async def test_a_family_outside_the_five_is_still_refused(storage_engine, caplog, api):
    with caplog.at_level(logging.WARNING):
        assert await record_usage(storage_engine, tool="t", api=api) is False
    assert await rows(storage_engine) == []
