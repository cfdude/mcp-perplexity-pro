"""Task 3.4 (orchestrator-api): "Call diagnostics". Each Orchestrator call logs method, path,
status, request id, attempt and elapsed time, and never the messages, the content or the routing
object. The record is ``PerplexityClient._log_call``'s; this pins it for the new calls."""

import json
import logging

import httpx2
import pytest
from fixture_support import FIXTURE_DIR

from mcp_perplexity_pro.client import PerplexityClient
from mcp_perplexity_pro.errors import PerplexityError

MESSAGE = "SECRET-PROMPT-TEXT please summarise the merger"
ROUTING = {
    "default_model": "openai/gpt-6-luna",
    "routes": [{"name": "SECRET-ROUTE", "description": "SECRET-ROUTE-DESCRIPTION", "model": "a/b"}],
}
BODY = {
    "model": "perplexity/auto",
    "max_tokens": 64,
    "routing": ROUTING,
    "messages": [{"role": "user", "content": MESSAGE}],
}


def recorded(name):
    meta = json.loads((FIXTURE_DIR / f"{name}.meta.json").read_text())
    body = json.loads((FIXTURE_DIR / f"{name}.json").read_text())
    return (
        httpx2.Response(meta["http_status"], json=body, headers=meta["response_headers"]),
        meta,
        body,
    )


def build(make_settings, *responses):
    steps = list(responses)

    def handler(request):
        return steps.pop(0)

    async def no_sleep(seconds):
        pass

    return PerplexityClient(
        make_settings(), transport=httpx2.MockTransport(handler), sleep=no_sleep
    )


def calls(caplog):
    return [r for r in caplog.records if getattr(r, "http_path", None)]


async def test_a_completion_logs_the_call_facts_and_no_content(make_settings, caplog):
    response, meta, body = recorded("orchestrator_chat_auto_routed")
    with caplog.at_level(logging.DEBUG):
        await build(make_settings, response).orchestrator_complete(BODY)
    (record,) = calls(caplog)
    assert record.http_method == "POST"
    assert record.http_path == "/orchestrator/v1/chat/completions"
    assert record.http_status == 200
    assert record.request_id == meta["response_headers"]["x-request-id"]
    assert record.attempt == 1 and record.elapsed_ms >= 0
    text = caplog.text
    content = body["choices"][0]["message"]["content"]
    assert meta["response_headers"]["x-request-id"] in record.getMessage()
    for secret in (MESSAGE, "SECRET-ROUTE", "SECRET-ROUTE-DESCRIPTION", "gpt-6-luna", content):
        assert secret not in text


async def test_every_attempt_of_a_retried_call_is_logged_with_its_number(make_settings, caplog):
    limited = httpx2.Response(
        429,
        json={"error": {"message": "slow"}},
        headers={"retry-after": "1", "x-request-id": "rid-1"},
    )
    served, _meta, _body = recorded("orchestrator_chat_direct")
    with caplog.at_level(logging.DEBUG):
        await build(make_settings, limited, served).orchestrator_complete(BODY)
    first, second = calls(caplog)
    assert (first.attempt, first.http_status, first.request_id) == (1, 429, "rid-1")
    assert (second.attempt, second.http_status) == (2, 200)


async def test_a_failed_call_logs_its_status_and_not_the_api_message_or_prompt(
    make_settings, caplog
):
    response, meta, body = recorded("orchestrator_tier_402")
    with caplog.at_level(logging.DEBUG), pytest.raises(PerplexityError):
        await build(make_settings, response).orchestrator_complete(BODY)
    (record,) = calls(caplog)
    assert (record.http_status, record.request_id) == (
        402,
        meta["response_headers"]["x-request-id"],
    )
    assert MESSAGE not in caplog.text and "SECRET-ROUTE" not in caplog.text


async def test_the_listing_call_is_logged_too(make_settings, caplog):
    response, meta, _body = recorded("orchestrator_models_200")
    with caplog.at_level(logging.DEBUG):
        await build(make_settings, response).list_orchestrator_models()
    (record,) = calls(caplog)
    assert (record.http_method, record.http_path) == ("GET", "/orchestrator/v1/models")
    assert record.request_id == meta["response_headers"]["x-request-id"]
