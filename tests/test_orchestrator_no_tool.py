"""Task 4.5 (orchestrator-api): the tool surface is unchanged (orchestrator-client "No MCP tool",
orchestrator-pricing-tiers "No tool exposes the report")."""

import json

import httpx2
import pytest
import test_tools_list_budget as budget
from fastmcp import Client

from mcp_perplexity_pro.server import build_server
from mcp_perplexity_pro.storage.engine import create_engine_for
from mcp_perplexity_pro.storage.migrate import migrate

# The eleven tools of the release the change started from. A twelfth tool is a later epic's
# deliberate decision (orchestrator-api design Non-Goals), never a side effect of this one.
ELEVEN = {
    "perplexity_help",
    "perplexity_ask",
    "perplexity_chat",
    "perplexity_research",
    "perplexity_jobs",
    "perplexity_search",
    "perplexity_decide",
    "perplexity_embed",
    "perplexity_models",
    "perplexity_projects",
    "perplexity_usage",
}


@pytest.fixture
async def listed(make_settings):
    settings = make_settings()
    migrate(settings)
    engine = create_engine_for(settings)
    http = httpx2.AsyncClient()
    try:
        async with Client(build_server(settings, http, engine)) as client:
            yield await client.list_tools()
    finally:
        await http.aclose()
        await engine.dispose()


async def test_the_registered_tool_names_are_the_same_eleven(listed):
    assert {t.name for t in listed} == ELEVEN and len(listed) == 11


async def test_no_tool_names_or_describes_the_orchestrator_api(listed):
    for tool in listed:
        text = json.dumps(
            {
                "name": tool.name,
                "description": tool.description,
                "input": tool.input_schema,
                "output": tool.output_schema,
            }
        ).lower()
        assert "orchestrator" not in text, tool.name


def test_the_tools_list_ceilings_are_the_ones_the_change_started_from():
    assert budget.BUDGET == 59779
    assert budget.CEILING == {"default": 58250, "dynamic": 58550, "dynamic-decisions": 58800}
