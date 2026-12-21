"""Task 3.1 (orchestrator-api): ``request_json`` gains ``on_response`` and ``status_categories``,
both default off. Every existing call is unchanged; the other APIs' 402 stays
``unexpected_response`` (orchestrator-client "Other APIs unchanged")."""

import httpx2
import pytest

from mcp_perplexity_pro.client import PerplexityClient
from mcp_perplexity_pro.errors import PerplexityError, error_from_response


class Script:
    def __init__(self, *steps):
        self.steps = list(steps)
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        return self.steps[min(len(self.requests), len(self.steps)) - 1]


def error(code, message="nope"):
    return httpx2.Response(code, json={"error": {"message": message, "type": "t", "code": None}})


@pytest.fixture
def build(make_settings):
    async def no_sleep(seconds):
        pass

    def factory(script, **settings):
        return PerplexityClient(
            make_settings(**settings), transport=httpx2.MockTransport(script), sleep=no_sleep
        )

    return factory


async def test_on_response_receives_the_2xx_response_before_the_body_is_returned(build):
    seen = []
    script = Script(
        httpx2.Response(200, json={"ok": 1}, headers={"x-perplexity-autoroute-route": "r"})
    )
    body = await build(script).request_json("POST", "/p", json={}, on_response=seen.append)
    assert body == {"ok": 1}
    assert len(seen) == 1 and seen[0].status_code == 200
    assert seen[0].headers["x-perplexity-autoroute-route"] == "r"


async def test_on_response_is_not_called_for_an_error_or_for_a_retried_429(build):
    seen = []
    script = Script(error(429), httpx2.Response(200, json={"ok": 1}))
    await build(script).request_json("POST", "/p", json={}, on_response=seen.append)
    assert len(script.requests) == 2 and len(seen) == 1 and seen[0].status_code == 200

    seen.clear()
    with pytest.raises(PerplexityError):
        await build(Script(error(400))).request_json("POST", "/p", json={}, on_response=seen.append)
    assert seen == []


async def test_without_the_hooks_a_call_is_what_it_was(build):
    script = Script(httpx2.Response(200, json={"ok": 1}))
    assert await build(script).request_json("GET", "/p") == {"ok": 1}


async def test_a_402_is_forbidden_only_where_the_caller_says_so(build):
    with pytest.raises(PerplexityError) as raised:
        await build(Script(error(402, "tier"))).request_json(
            "POST", "/p", json={}, status_categories={402: "forbidden"}
        )
    assert (raised.value.category, raised.value.status) == ("forbidden", 402)
    assert raised.value.api_message == "tier"


async def test_the_override_changes_only_the_statuses_it_names(build):
    for code, expected in ((404, "not_found"), (400, "invalid_request"), (503, "upstream_failure")):
        with pytest.raises(PerplexityError) as raised:
            await build(Script(error(code))).request_json(
                "POST", "/p", json={}, status_categories={402: "forbidden"}
            )
        assert raised.value.category == expected


async def test_the_override_does_not_change_the_retry_rule(build):
    script = Script(error(503))
    with pytest.raises(PerplexityError):
        await build(script).request_json(
            "POST", "/p", json={}, status_categories={503: "forbidden"}
        )
    assert len(script.requests) == 1  # a billed POST is still never replayed on a 5xx


async def test_an_unknown_override_category_is_refused_at_construction_of_the_error():
    with pytest.raises(ValueError):
        error_from_response(402, "{}", categories={402: "not_a_category"})


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.list_models(),
        lambda c: c.create_run({"input": "q"}, background=False),
        lambda c: c.search({"query": "q"}),
        lambda c: c.decide({"questions": []}),
        lambda c: c.embed({"input": ["x"]}),
        lambda c: c.get_run("resp_abc"),
        lambda c: c.cancel_run("resp_abc"),
    ],
    ids=["models", "agent", "search", "decisions", "embeddings", "get_run", "cancel_run"],
)
async def test_every_other_api_keeps_402_as_unexpected_response(build, call):
    with pytest.raises(PerplexityError) as raised:
        await call(build(Script(error(402))))
    assert raised.value.category == "unexpected_response" and raised.value.status == 402


def test_error_from_response_without_an_override_is_unchanged():
    assert error_from_response(402, "{}").category == "unexpected_response"
    assert error_from_response(402, "{}", categories=None).category == "unexpected_response"
    assert error_from_response(402, "{}", categories={402: "forbidden"}).category == "forbidden"


async def test_a_raising_on_response_hook_does_not_lose_the_response(build, caplog):
    def boom(response):
        raise RuntimeError("hook bug")

    script = Script(httpx2.Response(200, json={"ok": 1}))
    body = await build(script).request_json("POST", "/p", json={}, on_response=boom)
    assert body == {"ok": 1} and len(script.requests) == 1
    assert "on_response hook" in caplog.text
