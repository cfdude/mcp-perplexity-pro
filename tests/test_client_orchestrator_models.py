"""Task 3.3 (orchestrator-api): ``PerplexityClient.list_orchestrator_models`` (orchestrator-client
"Model listing call"), over the recorded listing."""

import json
import logging

import httpx2
import pytest
from fixture_support import FIXTURE_DIR

from mcp_perplexity_pro.client import PerplexityClient
from mcp_perplexity_pro.errors import PerplexityError
from mcp_perplexity_pro.models import OrchestratorListing

PATH = "/orchestrator/v1/models"


def listing():
    return json.loads((FIXTURE_DIR / "orchestrator_models_200.json").read_text())


@pytest.fixture
def build(make_settings):
    def factory(handler, **settings):
        return PerplexityClient(make_settings(**settings), transport=httpx2.MockTransport(handler))

    return factory


def serve(body, status=200):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx2.Response(status, json=body)

    handler.seen = seen
    return handler


async def test_the_recorded_listing_returns_every_entry_with_its_pricing(build):
    handler = serve(listing())
    result = await build(handler).list_orchestrator_models()
    raw = listing()["data"]
    assert isinstance(result, OrchestratorListing)
    assert [m.id for m in result.data] == [e["id"] for e in raw]
    assert [m.pricing for m in result.data] == [e["pricing"] for e in raw]
    (request,) = handler.seen
    assert (request.method, request.url.path) == ("GET", PATH)
    assert request.headers["authorization"] == "Bearer test-dummy-api-key"


async def test_the_base_address_is_honored(build):
    handler = serve(listing())
    await build(handler, base_url="http://localhost:9999").list_orchestrator_models()
    assert (handler.seen[0].url.port, handler.seen[0].url.path) == (9999, PATH)


async def test_an_entry_without_a_text_id_is_skipped_and_logged(build, caplog):
    body = listing()
    good = body["data"][0]
    body["data"] = [{"pricing": {"input": 1}}, {"id": 7}, {"id": None}, "x", good, 3]
    with caplog.at_level(logging.WARNING):
        result = await build(serve(body)).list_orchestrator_models()
    assert [m.id for m in result.data] == [good["id"]]
    records = [r for r in caplog.records if "skipped" in r.getMessage()]
    assert len(records) == 1 and "5" in records[0].getMessage()


async def test_an_entry_without_pricing_is_kept_with_pricing_null(build):
    result = await build(serve({"data": [{"id": "a/b"}]})).list_orchestrator_models()
    assert [(m.id, m.pricing) for m in result.data] == [("a/b", None)]


@pytest.mark.parametrize("body", [{}, {"data": None}, {"data": {"id": "x"}}, [1], "x"])
async def test_data_is_required_and_must_be_a_list(build, body):
    with pytest.raises(PerplexityError) as raised:
        await build(serve(body)).list_orchestrator_models()
    assert raised.value.category == "unexpected_response" and "data" in str(raised.value)


async def test_an_empty_list_is_a_valid_empty_listing(build):
    assert (await build(serve({"data": []})).list_orchestrator_models()).data == []


async def test_a_402_on_the_listing_is_forbidden_like_the_rest_of_this_api(build):
    body = {"error": {"message": "tier", "type": "t", "code": None}}
    with pytest.raises(PerplexityError) as raised:
        await build(serve(body, 402)).list_orchestrator_models()
    assert raised.value.category == "forbidden"
