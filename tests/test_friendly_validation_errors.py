"""Argument validation errors are plain language built from the tool's input schema: one sentence
per problem, no pydantic dump, no URLs, and never an input value."""

import httpx2
import pytest
from fastmcp import Client

from mcp_perplexity_pro.server import build_server
from mcp_perplexity_pro.storage.engine import create_engine_for
from mcp_perplexity_pro.storage.migrate import migrate

HELP_ASK = 'Call perplexity_help with action "tool" and name "perplexity_ask"'


@pytest.fixture
def call(make_settings):
    settings = make_settings()
    migrate(settings)
    server = build_server(settings, httpx2.AsyncClient(), create_engine_for(settings))

    async def run(tool, arguments):
        async with Client(server) as client:
            result = await client.call_tool(tool, arguments, raise_on_error=False)
        assert result.is_error
        return result.content[0].text, result.structured_content

    return run


def assert_plain(text):
    for banned in (
        "validation error",
        "[type=",
        "input_value",
        "errors.pydantic.dev",
        "input_type",
    ):
        assert banned not in text, banned


async def test_the_failing_call_of_a_1x_agent_is_explained(call):
    text, structured = await call(
        "perplexity_ask", {"messages": '[{"role":"user","content":"hi"}]'}
    )
    assert_plain(text)
    assert "Missing required argument `query` (The question (at most 20000 characters))." in text
    assert "Unknown argument `messages`: perplexity_ask does not take it." in text
    assert "Did you mean `query`?" in text
    assert "ONE `query` string" in text and "perplexity_chat" in text
    assert "action `send`" in text and "`message`" in text
    assert HELP_ASK in text
    assert '"role"' not in text and "hi" not in text.replace("this", "")
    assert set(structured) == {"category", "message"}
    assert structured["category"] == "invalid_request"
    assert text == f"[invalid_request] {structured['message']}"


async def test_a_missing_argument_names_it_and_its_description(call):
    text, _ = await call("perplexity_ask", {})
    assert_plain(text)
    assert text.count("Missing required argument") == 1
    assert "`query`" in text and "The question" in text


async def test_an_unknown_argument_gets_a_did_you_mean(call):
    text, _ = await call("perplexity_ask", {"query": "q", "projet": "p"})
    assert_plain(text)
    assert (
        "Unknown argument `projet`: perplexity_ask does not take it. Did you mean `project`?"
        in text
    )
    assert "Missing required" not in text


async def test_an_unknown_argument_with_no_close_match_says_only_that(call):
    text, _ = await call("perplexity_ask", {"query": "q", "zzzzzzzz": 1})
    assert "Unknown argument `zzzzzzzz`: perplexity_ask does not take it." in text
    assert "Did you mean" not in text


@pytest.mark.parametrize("wrong", ["prompt", "question", "input", "text", "q"])
async def test_the_common_wrong_names_point_at_the_main_text_argument(call, wrong):
    text, _ = await call("perplexity_ask", {wrong: "x"})
    assert f"Unknown argument `{wrong}`" in text and "Did you mean `query`?" in text
    assert "perplexity_chat" not in text  # only `messages` earns the multi-turn explanation


async def test_an_alias_is_not_suggested_when_the_target_was_given(call):
    text, _ = await call("perplexity_ask", {"query": "q", "prompt": "x"})
    assert "Unknown argument `prompt`" in text and "Did you mean" not in text


async def test_messages_on_chat_points_at_message(call):
    text, _ = await call("perplexity_chat", {"action": "send", "messages": []})
    assert "Unknown argument `messages`: perplexity_chat does not take it." in text
    assert "Did you mean `message`?" in text
    assert "perplexity_chat (action" not in text


async def test_a_wrong_type_says_what_the_argument_must_be(call):
    text, _ = await call("perplexity_ask", {"query": 12345})
    assert_plain(text)
    assert "Argument `query` must be a string." in text
    assert "12345" not in text


async def test_other_tools_get_the_same_treatment(call):
    text, _ = await call("perplexity_search", {"query": 5, "type": "web"})
    assert_plain(text)
    assert "Argument `query` must be a string or a list of strings." in text
    assert text.count("Argument `query`") == 1  # one sentence per argument, not per union branch
    assert "Unknown argument `type`: perplexity_search does not take it." in text
    assert 'name "perplexity_search"' in text


async def test_a_secret_looking_value_is_never_echoed(call):
    secret = "pplx-" + "Ab1_" * 8
    text, _ = await call("perplexity_ask", {"messages": secret, "depth": secret, "project": 7})
    assert secret not in text and "Ab1_" not in text
    assert_plain(text)


async def test_a_one_megabyte_value_is_not_echoed(call):
    big = "A" * 1_000_000
    text, _ = await call("perplexity_ask", {"query": 1, "messages": big, "note": [big]})
    assert "AAAA" not in text
    assert len(text) < 2000


async def test_a_hostile_argument_name_is_cleaned_and_cut(call):
    name = "x`\n[type=evil]" + "y" * 500
    text, _ = await call("perplexity_ask", {"query": "q", name: 1})
    assert "[type=" not in text and "\n" not in text.split("Unknown argument", 1)[1].split(". ")[0]
    assert len(text) < 1200


async def test_an_uninterpretable_error_falls_back_to_a_plain_sentence_naming_the_path():
    from types import SimpleNamespace

    from fastmcp.exceptions import ValidationError

    from mcp_perplexity_pro.server import ErrorContractMiddleware

    raw = (
        "1 validation error for call[perplexity_ask]\n"
        "attachments.0\n"
        "  Input should be a valid string [type=string_type, input_value='/Users/rob/secret.png',"
        " input_type=str]\n"
        "    For further information visit https://errors.pydantic.dev/2.x/v/string_type"
    )
    ctx = SimpleNamespace(message=SimpleNamespace(name="perplexity_ask", arguments={}))
    result = ErrorContractMiddleware()._classify(ctx, ValidationError(raw))
    shown = result.content[0].text
    assert "`attachments.0`" in shown
    assert "secret.png" not in shown
    assert_plain(shown)
    assert result.structured_content["category"] == "invalid_request"


async def test_a_float_for_a_whole_number_is_explained(call):
    text, _ = await call("perplexity_search", {"query": "q", "max_results": 1.5})
    assert "Argument `max_results` must be a whole number." in text
    assert "1.5" not in text


async def test_a_key_in_an_argument_name_is_removed_before_the_name_is_cut(call):
    key = "pplx-" + "Zy9_" * 8
    name = "a" * 30 + key  # a cut at 40 characters first would leave `pplx-` and 5 key characters
    text, _ = await call("perplexity_ask", {"query": "q", name: 1})
    assert "pplx-" not in text and "Zy9_" not in text


async def test_a_failed_schema_lookup_is_logged_without_its_text(caplog):
    from mcp_perplexity_pro.server import ErrorContractMiddleware

    class Broken:
        @property
        def fastmcp_context(self):
            raise RuntimeError("SECRET-DETAIL")

    with caplog.at_level("WARNING"):
        assert await ErrorContractMiddleware._input_schema(Broken()) is None
    assert "RuntimeError" in caplog.text and "SECRET-DETAIL" not in caplog.text
