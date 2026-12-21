"""Task 4.1 (orchestrator-api): ``orchestrator.build_request`` and every rule of
orchestrator-client "Local request validation"."""

import copy
import json

import httpx2
import pytest
from fixture_support import FIXTURE_DIR

from mcp_perplexity_pro.client import PerplexityClient
from mcp_perplexity_pro.errors import PerplexityError
from mcp_perplexity_pro.orchestrator import build_request

AUTO = "perplexity/auto"
LUNA = "openai/gpt-6-luna"
MESSAGES = [{"role": "user", "content": "hi"}]
ROUTE = {"name": "code_review", "description": "Review code.", "model": "a/b"}


def routing(**over):
    value = {"default_model": LUNA, "routes": [dict(ROUTE)]}
    value.update(over)
    return value


def build(**over):
    fields = {"model": AUTO, "messages": copy.deepcopy(MESSAGES), "routing": routing()}
    fields.update(over)
    fields = {k: v for k, v in fields.items() if v is not _DROP}
    return build_request(**fields)


_DROP = object()


def recorded_request(name):
    return json.loads((FIXTURE_DIR / f"{name}.meta.json").read_text())["request"]


def refused(match, **over):
    with pytest.raises(PerplexityError) as raised:
        build(**over)
    assert raised.value.category == "invalid_request"
    assert match in str(raised.value)
    return raised.value


# --- the valid shapes ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    ["orchestrator_chat_auto_routed", "orchestrator_chat_direct", "orchestrator_chat_haiku"],
)
def test_a_recorded_request_is_built_equal_to_the_recorded_body(name):
    request = recorded_request(name)
    assert build_request(**request) == request


def test_the_recorded_custom_routing_request_builds_to_its_body():
    request = recorded_request("orchestrator_chat_auto_routed")
    assert request["routing"]["routes"][0]["name"] == "code_review"
    assert request["routing"]["default_model"] == LUNA
    assert build_request(**request) == request


def test_optional_fields_are_omitted_when_not_given():
    assert build_request(model=LUNA, messages=MESSAGES) == {"model": LUNA, "messages": MESSAGES}


def test_every_accepted_field_lands_in_the_body():
    body = build_request(
        model=LUNA,
        messages=MESSAGES,
        max_tokens=10,
        reasoning_effort="low",
        prompt_cache_key="k",
    )
    assert body == {
        "model": LUNA,
        "messages": MESSAGES,
        "max_tokens": 10,
        "reasoning_effort": "low",
        "prompt_cache_key": "k",
    }
    assert "stream" not in body


def test_the_body_does_not_alias_the_callers_objects():
    messages, route = copy.deepcopy(MESSAGES), routing()
    body = build_request(model=AUTO, messages=messages, routing=route)
    messages[0]["content"] = "changed"
    route["routes"][0]["name"] = "changed"
    assert body["messages"][0]["content"] == "hi"
    assert body["routing"]["routes"][0]["name"] == "code_review"


def test_only_the_six_fields_are_accepted():
    with pytest.raises(TypeError):
        build_request(model=LUNA, messages=MESSAGES, stream=True)


# --- basic fields ----------------------------------------------------------------------------


@pytest.mark.parametrize("model", ["", "  ", None, 5, ["a"]])
def test_model_must_be_non_empty_text(model):
    refused("model", model=model, routing=_DROP)


@pytest.mark.parametrize(
    "messages",
    [
        None,
        [],
        "hi",
        {"role": "user", "content": "hi"},
        ["hi"],
        [{"content": "hi"}],
        [{"role": "user"}],
        [{"role": "", "content": "hi"}],
        [{"role": 3, "content": "hi"}],
        [{"role": "user", "content": None}],
        [{"role": "user", "content": "ok"}, "second"],
    ],
)
def test_messages_must_be_a_non_empty_list_of_mappings_with_role_and_content(messages):
    refused("messages", messages=messages, model=LUNA, routing=_DROP)


@pytest.mark.parametrize("max_tokens", [0, -1, 1.5, "5", True, False, [3]])
def test_max_tokens_must_be_a_positive_integer(max_tokens):
    refused("max_tokens", max_tokens=max_tokens, model=LUNA, routing=_DROP)


@pytest.mark.parametrize("field", ["reasoning_effort", "prompt_cache_key"])
@pytest.mark.parametrize("value", ["", 3, True, ["low"]])
def test_effort_and_cache_key_must_be_non_empty_text_when_given(field, value):
    refused(field, model=LUNA, routing=_DROP, **{field: value})


def test_a_boolean_is_not_a_positive_integer_even_though_it_is_an_int():
    refused("max_tokens", max_tokens=True, model=LUNA, routing=_DROP)


# --- routing ---------------------------------------------------------------------------------


@pytest.mark.parametrize("model", [LUNA, "anthropic/claude-sonnet-5"])
def test_routing_needs_the_auto_model(model):
    refused("routing", model=model)


@pytest.mark.parametrize("default", [_DROP, "", None, 5, AUTO, ["x"]])
def test_routing_default_model_must_be_text_and_not_auto(default):
    value = routing()
    if default is _DROP:
        del value["default_model"]
    else:
        value["default_model"] = default
    refused("routing.default_model", routing=value)


@pytest.mark.parametrize("routes", [_DROP, None, [], "x", {"a": 1}, [dict(ROUTE)] * 6])
def test_routes_must_be_a_list_of_one_to_five(routes):
    value = routing()
    if routes is _DROP:
        del value["routes"]
    else:
        value["routes"] = routes
    if isinstance(routes, list) and len(routes) == 6:  # repeated names would hide the count rule
        value["routes"] = [{**ROUTE, "name": f"r{i}"} for i in range(6)]
    refused("routing.routes", routing=value)


def test_five_routes_are_accepted():
    value = routing(routes=[{**ROUTE, "name": f"r{i}"} for i in range(5)])
    assert len(build(routing=value)["routing"]["routes"]) == 5


@pytest.mark.parametrize("entry", ["x", 5, None, ["name"]])
def test_a_route_must_be_a_mapping(entry):
    refused("routing.routes[0]", routing=routing(routes=[entry]))


@pytest.mark.parametrize(
    "name", [_DROP, "", None, 5, "a b", "a/b", "é", "x" * 65, "none", "a\n", "a,b"]
)
def test_a_route_name_is_one_to_64_of_letters_digits_underscore_dash_dot_and_not_none(name):
    route = dict(ROUTE)
    if name is _DROP:
        del route["name"]
    else:
        route["name"] = name
    refused("routing.routes[0].name", routing=routing(routes=[route]))


@pytest.mark.parametrize("name", ["a", "x" * 64, "A-b_c.d9", "None", "NONE", "nonex"])
def test_valid_route_names(name):
    assert build(routing=routing(routes=[{**ROUTE, "name": name}]))


def test_route_names_must_be_unique():
    routes = [dict(ROUTE), {**ROUTE, "description": "other"}]
    refused("routing.routes[1].name", routing=routing(routes=routes))


@pytest.mark.parametrize("description", [_DROP, "", None, 5, "x" * 1001, "é" * 501])
def test_a_description_is_non_empty_text_of_at_most_1000_utf8_bytes(description):
    route = dict(ROUTE)
    if description is _DROP:
        del route["description"]
    else:
        route["description"] = description
    refused("routing.routes[0].description", routing=routing(routes=[route]))


@pytest.mark.parametrize("description", ["x" * 1000, "é" * 500, "x"])
def test_descriptions_at_the_byte_limit_are_accepted(description):
    assert build(routing=routing(routes=[{**ROUTE, "description": description}]))


@pytest.mark.parametrize("model", [_DROP, "", None, 5, AUTO])
def test_a_route_model_is_text_and_not_auto(model):
    route = dict(ROUTE)
    if model is _DROP:
        del route["model"]
    else:
        route["model"] = model
    refused("routing.routes[0].model", routing=routing(routes=[route]))


def test_an_unknown_key_in_routing_or_a_route_is_refused():
    refused("routing", routing=routing(fallback="x"))
    refused("routing.routes[0]", routing=routing(routes=[{**ROUTE, "weight": 1}]))


def test_routing_must_be_a_mapping():
    refused("routing", routing=["x"])
    refused("routing", routing="x")


def test_the_serialized_routing_object_is_limited_to_16384_bytes():
    def sized(pad):
        routes = [
            {
                "name": f"r{i}",
                "description": "d" * 1000,
                "model": "m" + "m" * (pad if i == 0 else 0),
            }
            for i in range(5)
        ]
        return routing(routes=routes)

    def size(value):
        return len(json.dumps(value, separators=(",", ":")).encode())

    pad = 16384 - size(sized(0))
    assert pad > 0
    assert size(sized(pad)) == 16384
    assert build(routing=sized(pad))
    assert size(sized(pad + 1)) == 16385
    refused("routing", routing=sized(pad + 1))


def test_multibyte_text_counts_as_bytes_toward_the_routing_cap():
    routes = [{"name": f"r{i}", "description": "é" * 500, "model": "é" * 2000} for i in range(5)]
    assert len(json.dumps(routes, ensure_ascii=False).encode()) > 16384
    refused("routing", routing=routing(routes=routes))


# --- effort ----------------------------------------------------------------------------------


@pytest.mark.parametrize("effort", ["low", "high", "", None, 3, "AUTO"])
def test_routing_reasoning_effort_present_must_be_auto(effort):
    refused("routing.reasoning_effort", routing=routing(reasoning_effort=effort))


def test_routing_auto_effort_is_accepted():
    assert build(routing=routing(reasoning_effort="auto"))["routing"]["reasoning_effort"] == "auto"


def test_a_request_effort_beside_routing_auto_effort_is_refused():
    refused("reasoning_effort", routing=routing(reasoning_effort="auto"), reasoning_effort="low")


def test_a_request_effort_beside_routing_without_an_effort_key_is_allowed():
    assert build(reasoning_effort="low")["reasoning_effort"] == "low"


def test_effort_key_absent_builds_and_is_sent():
    body = build()
    assert "reasoning_effort" not in body["routing"]


# --- availability and the wire ---------------------------------------------------------------


async def test_availability_is_not_checked_locally_the_apis_400_is_returned(make_settings):
    fixture = FIXTURE_DIR / "orchestrator_routing_model_unavailable_400"
    meta = json.loads(fixture.with_suffix(".meta.json").read_text())
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx2.Response(
            400, json=json.loads(fixture.with_suffix(".json").read_text()), headers={}
        )

    body = build_request(**meta["request"])
    assert body["routing"]["default_model"] == "anthropic/claude-opus-5-5"
    client = PerplexityClient(make_settings(), transport=httpx2.MockTransport(handler))
    with pytest.raises(PerplexityError) as raised:
        await client.orchestrator_complete(body)
    assert raised.value.category == "invalid_request" and seen == [meta["request"]]


async def test_nothing_is_sent_for_a_refused_request(make_settings):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx2.Response(200, json={})

    client = PerplexityClient(make_settings(), transport=httpx2.MockTransport(handler))
    bad = [
        {"model": "", "messages": MESSAGES},
        {"model": LUNA, "messages": []},
        {"model": LUNA, "messages": MESSAGES, "max_tokens": 0},
        {"model": LUNA, "messages": MESSAGES, "routing": routing()},
        {"model": AUTO, "messages": MESSAGES, "routing": routing(routes=[])},
    ]
    for fields in bad:
        with pytest.raises(PerplexityError):
            await client.orchestrator_complete(build_request(**fields))
    assert seen == []


def test_error_messages_name_the_field_and_never_echo_values():
    secret = "SECRET-PROMPT"
    error = refused(
        "routing.routes[0].description",
        routing=routing(routes=[{**ROUTE, "description": secret * 200}]),
        messages=[{"role": "user", "content": secret}],
    )
    assert secret not in str(error)


# A lone surrogate is a ``str`` that cannot be encoded as UTF-8: it must be refused as an
# invalid_request naming the field, never escape as a UnicodeEncodeError.
@pytest.mark.parametrize(
    ("changes", "field"),
    [
        (lambda r: r["routes"][0].update(description="\ud800"), "routing.routes[0].description"),
        (lambda r: r["routes"][0].update(model="a/\udfffb"), "routing.routes[0].model"),
        (lambda r: r.update(default_model="x\ud800"), "routing.default_model"),
    ],
    ids=["description", "route-model", "default-model"],
)
def test_a_lone_surrogate_is_refused_as_invalid_request_naming_the_field(changes, field):
    value = routing()
    changes(value)
    with pytest.raises(PerplexityError) as raised:
        build(routing=value)
    assert raised.value.category == "invalid_request"
    assert field in str(raised.value)
    assert "\ud800" not in str(raised.value)


@pytest.mark.parametrize("field", ["model", "prompt_cache_key"])
def test_a_lone_surrogate_in_a_top_level_text_field_is_refused(field):
    with pytest.raises(PerplexityError) as raised:
        build(routing=_DROP, **{field: "a\ud800"})
    assert (raised.value.category, field in str(raised.value)) == ("invalid_request", True)


def test_valid_multibyte_text_keeps_the_byte_limits():
    build(routing=routing(routes=[{**ROUTE, "description": "é" * 500}]))  # 1000 bytes
    with pytest.raises(PerplexityError):
        build(routing=routing(routes=[{**ROUTE, "description": "é" * 501}]))
