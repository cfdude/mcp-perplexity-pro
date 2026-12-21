"""Task 3.2 (orchestrator-api): ``PerplexityClient.orchestrator_complete`` over MockTransport and
the recorded fixtures (orchestrator-client "Chat completion call", "Chat completion timeout",
"Orchestrator error mapping", "A billed POST is not replayed")."""

import json

import httpx2
import pytest
from fixture_support import FIXTURE_DIR

from mcp_perplexity_pro.client import PerplexityClient
from mcp_perplexity_pro.errors import PerplexityError
from mcp_perplexity_pro.models import OrchestratorResponse

PATH = "/orchestrator/v1/chat/completions"
BODY = {
    "model": "openai/gpt-6-luna",
    "max_tokens": 64,
    "messages": [{"role": "user", "content": "x"}],
}


def fixture(name):
    return json.loads((FIXTURE_DIR / f"{name}.json").read_text())


def meta(name):
    return json.loads((FIXTURE_DIR / f"{name}.meta.json").read_text())


def recorded(name, status=None, extra_headers=None):
    """The recorded response with the recorded headers, as the API sent it."""
    headers = {**meta(name)["response_headers"], **(extra_headers or {})}
    return httpx2.Response(status or meta(name)["http_status"], json=fixture(name), headers=headers)


class Script:
    def __init__(self, *steps):
        self.steps = list(steps)
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        step = self.steps[min(len(self.requests), len(self.steps)) - 1]
        if isinstance(step, type) and issubclass(step, Exception):
            raise step("boom", request=request)
        return step


@pytest.fixture
def build(make_settings):
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)

    def factory(script, **settings):
        client = PerplexityClient(
            make_settings(**settings), transport=httpx2.MockTransport(script), sleep=sleep
        )
        client.sleeps = sleeps
        return client

    return factory


async def test_direct_call_returns_the_recorded_response_and_headers(build):
    script = Script(recorded("orchestrator_chat_direct"))
    call = await build(script).orchestrator_complete(BODY)
    raw = fixture("orchestrator_chat_direct")
    assert isinstance(call.response, OrchestratorResponse)
    assert (call.response.model, call.response.id) == ("openai/gpt-6-luna", raw["id"])
    assert call.response.choices[0]["message"]["content"] == "ok"
    assert (call.response.usage["prompt_tokens"], call.response.usage["completion_tokens"]) == (
        12,
        5,
    )
    assert (
        call.headers["x-request-id"]
        == meta("orchestrator_chat_direct")["response_headers"]["x-request-id"]
    )
    assert not any(k.startswith("x-perplexity-autoroute-") for k in call.headers)


async def test_the_autoroute_headers_come_back_with_the_response(build):
    call = await build(Script(recorded("orchestrator_chat_auto_routed"))).orchestrator_complete(
        BODY
    )
    assert call.headers["x-perplexity-autoroute-outcome"] == "routed"
    assert call.headers["x-perplexity-autoroute-confidence"] == "0.992"
    assert call.headers["x-perplexity-autoroute-effort"] == "low"
    assert call.headers["x-ratelimit-limit-requests"] == "3"


async def test_only_diagnostic_headers_are_kept(build):
    extra = {"set-cookie": "__cf_bm=secret", "x-other": "1"}
    script = Script(recorded("orchestrator_chat_direct", extra_headers=extra))
    call = await build(script).orchestrator_complete(BODY)
    assert "set-cookie" not in call.headers and "x-other" not in call.headers


async def test_path_method_and_body_and_base_address(build):
    script = Script(recorded("orchestrator_chat_direct"))
    await build(script, base_url="http://localhost:9999").orchestrator_complete(BODY)
    (request,) = script.requests
    assert request.method == "POST"
    assert (request.url.host, request.url.port, request.url.path) == ("localhost", 9999, PATH)
    assert json.loads(request.content) == BODY
    assert "stream" not in json.loads(request.content)


async def test_default_base_address(build):
    script = Script(recorded("orchestrator_chat_direct"))
    await build(script).orchestrator_complete(BODY)
    assert str(script.requests[0].url) == "https://api.perplexity.ai" + PATH


async def test_the_agent_read_timeout_is_used(build):
    script = Script(recorded("orchestrator_chat_direct"))
    client = build(script, agent_read_timeout=240, read_timeout=33)
    await client.orchestrator_complete(BODY)
    assert script.requests[0].extensions["timeout"]["read"] == 240


@pytest.mark.parametrize(
    ("name", "category", "status", "text"),
    [
        ("orchestrator_tier_402", "forbidden", 402, "requires usage tier 2 or higher"),
        ("orchestrator_unknown_model_404", "not_found", 404, "Invalid model"),
        ("orchestrator_routing_without_auto_400", "invalid_request", 400, "routing"),
        ("orchestrator_routing_model_unavailable_400", "invalid_request", 400, "not available"),
    ],
)
async def test_recorded_errors_map_by_status_and_keep_the_api_message(
    build, name, category, status, text
):
    api_message = fixture(name)["error"]["message"]
    with pytest.raises(PerplexityError) as raised:
        await build(Script(recorded(name))).orchestrator_complete(BODY)
    error = raised.value
    assert (error.category, error.status) == (category, status)
    assert text in str(error) and error.api_message == api_message


@pytest.mark.parametrize(
    ("code", "category"),
    [
        (401, "authentication"),
        (403, "forbidden"),
        (429, "rate_limited"),
        (503, "upstream_failure"),
    ],
)
async def test_other_statuses_keep_their_categories(build, code, category):
    reply = httpx2.Response(code, json={"error": {"message": "m", "type": "t", "code": None}})
    # a 429 with no Retry-After and one attempt left to try: use a single attempt
    with pytest.raises(PerplexityError) as raised:
        await build(Script(reply), max_attempts=1).orchestrator_complete(BODY)
    assert raised.value.category == category and raised.value.status == code


async def test_a_503_is_not_replayed(build):
    script = Script(httpx2.Response(503, json={"error": {"message": "m"}}))
    with pytest.raises(PerplexityError) as raised:
        await build(script).orchestrator_complete(BODY)
    assert raised.value.category == "upstream_failure" and len(script.requests) == 1


async def test_a_read_timeout_after_send_is_not_replayed(build):
    script = Script(httpx2.ReadTimeout)
    with pytest.raises(PerplexityError) as raised:
        await build(script).orchestrator_complete(BODY)
    assert raised.value.category == "network_timeout" and len(script.requests) == 1


async def test_a_connect_failure_is_retried(build):
    script = Script(httpx2.ConnectError, recorded("orchestrator_chat_direct"))
    call = await build(script).orchestrator_complete(BODY)
    assert len(script.requests) == 2 and call.response.model == "openai/gpt-6-luna"


async def test_a_429_waits_for_retry_after_then_serves(build):
    limited = httpx2.Response(
        429, json={"error": {"message": "slow"}}, headers={"retry-after": "1"}
    )
    script = Script(limited, recorded("orchestrator_chat_direct"))
    client = build(script)
    call = await client.orchestrator_complete(BODY)
    assert len(script.requests) == 2 and call.response.id
    assert len(client.sleeps) == 1 and client.sleeps[0] >= 1


@pytest.mark.parametrize("body", [[1, 2], "text", 5, None])
async def test_a_200_that_is_not_a_mapping_is_unexpected_response(build, body):
    with pytest.raises(PerplexityError) as raised:
        await build(Script(httpx2.Response(200, json=body))).orchestrator_complete(BODY)
    assert raised.value.category == "unexpected_response"


async def test_a_sparse_mapping_is_tolerated(build):
    call = await build(
        Script(httpx2.Response(200, json={"usage": {"prompt_tokens": 1}}))
    ).orchestrator_complete(BODY)
    assert call.response.id is None and call.response.choices is None
    assert call.response.usage == {"prompt_tokens": 1}


async def test_other_apis_402_is_unchanged_next_to_it(build):
    reply = httpx2.Response(402, json={"error": {"message": "m"}})
    with pytest.raises(PerplexityError) as raised:
        await build(Script(reply)).search({"query": "q"})
    assert raised.value.category == "unexpected_response"
