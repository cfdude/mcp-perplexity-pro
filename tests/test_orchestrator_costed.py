"""Task 4.4 (orchestrator-api): ``orchestrator.run_complete`` through ``costed_call``
(orchestrator-client "Costed call helper", "Unreadable responses are still recorded" and "Chat
completion timeout")."""

import json
from types import SimpleNamespace

import httpx2
import pytest
from fixture_support import FIXTURE_DIR
from sqlalchemy import text

from mcp_perplexity_pro.client import PerplexityClient
from mcp_perplexity_pro.errors import PerplexityError
from mcp_perplexity_pro.orchestrator import run_complete
from mcp_perplexity_pro.pricing import ORCHESTRATOR_PRICES_AS_OF
from mcp_perplexity_pro.storage.engine import create_engine_for
from mcp_perplexity_pro.storage.migrate import migrate

TOOL = "routing_arm"
AUTO_BODY = {
    "model": "perplexity/auto",
    "max_tokens": 64,
    "messages": [{"role": "user", "content": "x"}],
}
DIRECT_BODY = {**AUTO_BODY, "model": "openai/gpt-6-luna"}


def fixture(name):
    return json.loads((FIXTURE_DIR / f"{name}.json").read_text())


def recorded(name):
    meta = json.loads((FIXTURE_DIR / f"{name}.meta.json").read_text())
    return httpx2.Response(
        meta["http_status"], json=fixture(name), headers=meta["response_headers"]
    )


@pytest.fixture
async def world(make_settings):
    made = []

    async def build(*steps):
        cfg = make_settings(max_attempts=1)
        migrate(cfg)
        engine = create_engine_for(cfg)
        queue = list(steps)
        calls = []

        def handler(request):
            calls.append(request)
            step = queue.pop(0) if len(queue) > 1 else queue[0]
            if isinstance(step, type) and issubclass(step, Exception):
                raise step("boom", request=request)
            return step

        http = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
        made.append((http, engine))
        app = SimpleNamespace(settings=cfg, client=PerplexityClient(cfg, http=http), engine=engine)
        return app, calls

    yield build
    for http, engine in made:
        await http.aclose()
        await engine.dispose()


async def events(app):
    async with app.engine.connect() as conn:
        result = await conn.execute(text("SELECT * FROM usage_events ORDER BY id"))
        return [dict(r._mapping) for r in result]


async def test_an_auto_call_is_recorded_at_the_served_model_with_the_requested_preset(world):
    app, _ = await world(recorded("orchestrator_chat_auto_routed"))
    result = await run_complete(app, tool=TOOL, project=None, body=AUTO_BODY)
    (event,) = await events(app)
    raw = fixture("orchestrator_chat_auto_routed")
    assert (event["tool"], event["api"], event["model"], event["preset"]) == (
        TOOL,
        "orchestrator",
        "openai/gpt-6-luna",
        "perplexity/auto",
    )
    assert (event["request_id"], event["status"], event["cost_source"]) == (
        raw["id"],
        "ok",
        "computed",
    )
    assert event["cost_nano_usd"] == 3700 and event["price_table"] == ORCHESTRATOR_PRICES_AS_OF
    assert (result.digest.outcome, result.digest.route, result.digest.effort) == (
        "routed",
        "none",
        "low",
    )
    assert (result.status, result.cost_usd, result.cost_source) == ("ok", "0.0000037", "computed")
    assert result.digest.content == "ok"


async def test_a_direct_call_has_the_requested_model_as_preset_and_model(world):
    app, _ = await world(recorded("orchestrator_chat_direct"))
    await run_complete(app, tool=TOOL, project=None, body=DIRECT_BODY)
    (event,) = await events(app)
    assert (event["preset"], event["model"]) == ("openai/gpt-6-luna", "openai/gpt-6-luna")


async def test_the_project_is_resolved_like_any_costed_call(world):
    app, _ = await world(
        recorded("orchestrator_chat_direct"), recorded("orchestrator_chat_cache_read")
    )
    named = await run_complete(app, tool=TOOL, project="arm-test", body=DIRECT_BODY)
    default = await run_complete(app, tool=TOOL, project=None, body=DIRECT_BODY)
    assert (named.project, default.project) == ("arm-test", "default")
    assert [e["project_name"] for e in await events(app)] == ["arm-test", "default"]


async def test_an_unscoped_call_is_not_offered(world):
    app, _ = await world(recorded("orchestrator_chat_direct"))
    with pytest.raises(TypeError):
        await run_complete(app, tool=TOOL, project=None, body=DIRECT_BODY, unscoped=True)


async def test_a_402_is_recorded_forbidden_cost_zero_and_raised(world):
    app, _ = await world(recorded("orchestrator_tier_402"))
    with pytest.raises(PerplexityError) as raised:
        await run_complete(
            app, tool=TOOL, project=None, body={**DIRECT_BODY, "model": "anthropic/claude-opus-5-5"}
        )
    assert raised.value.category == "forbidden"
    (event,) = await events(app)
    assert (event["status"], event["cost_nano_usd"], event["cost_source"]) == (
        "forbidden",
        0,
        "none",
    )
    assert event["preset"] == "anthropic/claude-opus-5-5" and event["model"] is None


async def test_a_read_timeout_is_recorded_with_the_cost_unknown(world):
    app, _ = await world(httpx2.ReadTimeout)
    with pytest.raises(PerplexityError) as raised:
        await run_complete(app, tool=TOOL, project=None, body=DIRECT_BODY)
    assert raised.value.category == "network_timeout"
    (event,) = await events(app)
    assert (event["status"], event["cost_nano_usd"], event["cost_source"]) == (
        "network_timeout",
        0,
        "none",
    )


@pytest.mark.parametrize(
    "mutate",
    [
        lambda body: body.pop("usage"),
        lambda body: body.update(usage="x"),
        lambda body: body["usage"].pop("prompt_tokens"),
        lambda body: body["usage"].pop("completion_tokens"),
        lambda body: body["usage"].update(completion_tokens="5"),
        lambda body: body["usage"].update(prompt_tokens=True),
    ],
    ids=["no-usage", "usage-text", "no-prompt", "no-completion", "completion-text", "prompt-bool"],
)
async def test_unreadable_usage_is_recorded_unexpected_response_and_raised(world, mutate):
    body = fixture("orchestrator_chat_direct")
    mutate(body)
    app, _ = await world(httpx2.Response(200, json=body))
    with pytest.raises(PerplexityError) as raised:
        await run_complete(app, tool=TOOL, project=None, body=DIRECT_BODY)
    assert raised.value.category == "unexpected_response"
    (event,) = await events(app)
    assert (event["status"], event["cost_nano_usd"], event["cost_source"]) == (
        "unexpected_response",
        0,
        "none",
    )


async def test_one_unreadable_count_keeps_the_other_in_the_event(world):
    body = fixture("orchestrator_chat_direct")
    body["usage"]["completion_tokens"] = "5"
    app, _ = await world(httpx2.Response(200, json=body))
    with pytest.raises(PerplexityError):
        await run_complete(app, tool=TOOL, project=None, body=DIRECT_BODY)
    (event,) = await events(app)
    assert event["input_tokens"] == 12 and event["output_tokens"] is None


async def test_a_billed_call_without_choices_is_ok_with_a_computed_cost(world):
    body = fixture("orchestrator_chat_direct")
    del body["choices"]
    app, _ = await world(httpx2.Response(200, json=body))
    result = await run_complete(app, tool=TOOL, project=None, body=DIRECT_BODY)
    (event,) = await events(app)
    assert (event["status"], event["cost_source"], event["cost_nano_usd"]) == (
        "ok",
        "computed",
        3700,
    )
    assert (result.digest.content, result.digest.finish_reason) == (None, None)
    assert result.status == "ok"


async def test_an_unknown_served_model_is_ok_with_cost_unknown(world):
    body = fixture("orchestrator_chat_direct")
    body["model"] = "vendor/brand-new"
    app, _ = await world(httpx2.Response(200, json=body))
    result = await run_complete(app, tool=TOOL, project=None, body=DIRECT_BODY)
    (event,) = await events(app)
    assert (event["status"], event["cost_nano_usd"], event["cost_source"]) == ("ok", 0, "none")
    assert event["model"] == "vendor/brand-new" and event["input_tokens"] == 12
    assert (result.cost_usd, result.cost_source) == (None, "none")


async def test_a_cache_write_call_is_priced_with_its_cache_counts(world):
    app, _ = await world(recorded("orchestrator_chat_cache_write"))
    await run_complete(app, tool=TOOL, project=None, body=DIRECT_BODY)
    (event,) = await events(app)
    assert (event["cost_nano_usd"], event["cache_creation_tokens"]) == (361_050, 2866)


async def test_the_api_key_never_reaches_an_event_or_an_error(world):
    app, _ = await world(recorded("orchestrator_chat_direct"))
    await run_complete(app, tool=TOOL, project=None, body=DIRECT_BODY)
    assert "test-dummy-api-key" not in json.dumps(await events(app), default=str)
