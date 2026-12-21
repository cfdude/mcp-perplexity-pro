"""Task 6.1 (orchestrator-api): gaps the call-site sweep found. The 402 override is the
Orchestrator's alone, so EVERY other request path must keep ``unexpected_response``, including the
matrix probes that ``test_client_request_hooks.py`` did not list."""

import httpx2
import pytest

from mcp_perplexity_pro.client import PerplexityClient
from mcp_perplexity_pro.errors import PerplexityError


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.probe_effort("openai/gpt-6-luna", "low"),
        lambda c: c.probe_effort("openai/gpt-6-luna", None),
        lambda c: c.probe_input("openai/gpt-6-luna", "image"),
        lambda c: c.probe_input("openai/gpt-6-luna", "document"),
    ],
    ids=["effort", "effort-control", "input-image", "input-document"],
)
async def test_the_matrix_probes_keep_402_as_unexpected_response(make_settings, call):
    def handler(request):
        return httpx2.Response(402, json={"error": {"message": "m", "type": "t", "code": None}})

    client = PerplexityClient(make_settings(), transport=httpx2.MockTransport(handler))
    with pytest.raises(PerplexityError) as raised:
        await call(client)
    assert (raised.value.category, raised.value.status) == ("unexpected_response", 402)


def test_only_the_orchestrator_calls_pass_a_status_override():
    import re
    from pathlib import Path

    source = (Path(__file__).parent.parent / "src/mcp_perplexity_pro/client.py").read_text()
    users = re.findall(r"async def (\w+)\(.*?(?=\n    async def |\n    def |\Z)", source, re.S)
    with_override = {
        m.group(1)
        for m in re.finditer(
            r"async def (\w+)\(.*?(?=\n    async def |\n    def |\Z)", source, re.S
        )
        if "status_categories=" in m.group(0) and m.group(1) != "request_json"
    }
    assert users and with_override == {"orchestrator_complete", "list_orchestrator_models"}
