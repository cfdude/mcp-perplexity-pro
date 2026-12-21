"""Task 4.2 (orchestrator-api): ``orchestrator.digest`` (orchestrator-client "Response digest" and
"Autoroute header facts")."""

import json

import pytest
from fixture_support import FIXTURE_DIR

from mcp_perplexity_pro.orchestrator import digest


def body(name):
    return json.loads((FIXTURE_DIR / f"{name}.json").read_text())


def headers(name):
    return json.loads((FIXTURE_DIR / f"{name}.meta.json").read_text())["response_headers"]


def test_direct_response():
    result = digest(body("orchestrator_chat_direct"), headers("orchestrator_chat_direct"))
    assert result.model == "openai/gpt-6-luna" and result.content == "ok"
    assert result.id == body("orchestrator_chat_direct")["id"]
    assert result.finish_reason == "stop"
    assert (result.usage["prompt_tokens"], result.usage["completion_tokens"]) == (12, 5)
    assert result.usage == body("orchestrator_chat_direct")["usage"]


def test_direct_call_has_no_routing_facts():
    result = digest(body("orchestrator_chat_direct"), headers("orchestrator_chat_direct"))
    assert (result.outcome, result.route, result.confidence, result.effort) == (None,) * 4


def test_recorded_auto_routed_response():
    result = digest(body("orchestrator_chat_auto_routed"), headers("orchestrator_chat_auto_routed"))
    assert (result.outcome, result.route, result.confidence, result.effort) == (
        "routed",
        "none",
        0.992,
        "low",
    )
    assert result.model == "openai/gpt-6-luna"


def test_length_with_null_content_is_returned_as_received():
    raw = body("orchestrator_chat_direct")
    raw["choices"][0]["finish_reason"] = "length"
    raw["choices"][0]["message"]["content"] = None
    result = digest(raw, {})
    assert (result.finish_reason, result.content) == ("length", None)


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "text",
        5,
        [1],
        {},
        {"choices": "x"},
        {"choices": []},
        {"choices": [5]},
        {"choices": [{}]},
    ],
)
def test_an_unreadable_body_gives_nulls_and_never_raises(raw):
    result = digest(raw, {})
    assert (result.finish_reason, result.content) == (None, None)
    if not (isinstance(raw, dict) and "model" in raw):
        assert result.model is None and result.id is None


def test_what_can_be_read_survives_what_cannot():
    result = digest({"model": "a/b", "id": "x", "choices": [], "usage": {"prompt_tokens": 1}}, {})
    assert (result.model, result.id, result.usage) == ("a/b", "x", {"prompt_tokens": 1})
    assert result.finish_reason is None and result.content is None


def test_usage_that_is_not_a_mapping_is_null():
    assert digest({"usage": [1]}, {}).usage is None
    assert digest({"usage": "x"}, {}).usage is None


def test_the_first_choice_only():
    raw = {
        "choices": [
            {"finish_reason": "stop", "message": {"content": "first"}},
            {"finish_reason": "length", "message": {"content": "second"}},
        ]
    }
    assert digest(raw, {}).content == "first"


def test_non_text_model_and_id_are_not_passed_through_as_text():
    result = digest({"model": 5, "id": ["x"]}, {})
    assert result.model is None and result.id is None


def test_an_absent_header_is_null_and_an_empty_one_is_never_an_empty_string():
    result = digest(
        {}, {"x-perplexity-autoroute-outcome": "routed", "x-perplexity-autoroute-route": ""}
    )
    assert result.outcome == "routed" and result.route is None
    assert (result.confidence, result.effort) == (None, None)


def test_header_names_are_case_insensitive():
    result = digest({}, {"X-Perplexity-Autoroute-Outcome": "fallback"})
    assert result.outcome == "fallback"


@pytest.mark.parametrize(
    "outcome", ["routed", "media_input", "fallback", "single_model", "brand_new"]
)
def test_the_outcome_is_kept_as_received_including_an_unrecognized_one(outcome):
    assert digest({}, {"x-perplexity-autoroute-outcome": outcome}).outcome == outcome


@pytest.mark.parametrize("effort", ["low", "medium", "high", "default", "ultra"])
def test_the_effort_is_kept_as_received(effort):
    assert digest({}, {"x-perplexity-autoroute-effort": effort}).effort == effort


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0.992", 0.992),
        ("1", 1.0),
        (" 0.5 ", 0.5),
        ("abc", None),
        ("nan", None),
        ("inf", None),
        ("", None),
    ],
)
def test_confidence_is_a_number_or_null(value, expected):
    assert digest({}, {"x-perplexity-autoroute-confidence": value}).confidence == expected


def test_headers_that_are_not_a_mapping_are_treated_as_absent():
    assert digest({"model": "a/b"}, None).outcome is None
    assert digest({"model": "a/b"}, "x").outcome is None


def test_the_digest_never_raises_on_hostile_input():
    class Hostile(dict):
        def get(self, *args):
            raise RuntimeError("boom")

        def items(self):
            raise RuntimeError("boom")

    result = digest(Hostile(model="a/b"), Hostile())
    assert result.model is None and result.outcome is None


def test_a_digest_is_serializable():
    result = digest(body("orchestrator_chat_auto_routed"), headers("orchestrator_chat_auto_routed"))
    assert json.loads(json.dumps(result.as_dict()))["outcome"] == "routed"
