"""The Orchestrator API's request, response digest, tier report and costed helper.

``POST /orchestrator/v1/chat/completions`` is reached by no MCP tool (orchestrator-api design D9):
this module is the contract an in-process caller, such as routing-v2's harness, builds on. It is
built up task by task; each part is total or raises ``PerplexityError`` (``invalid_request`` for a
local refusal, nothing sent).
"""

from __future__ import annotations

import copy
import json
import logging
import math
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

from mcp_perplexity_pro.client import OrchestratorCall
from mcp_perplexity_pro.costed import Recording, cost_fields, costed_call
from mcp_perplexity_pro.errors import PerplexityError
from mcp_perplexity_pro.pricing import (
    ORCHESTRATOR_NON_TEXT_MODELS,
    ORCHESTRATOR_PRICES,
    ORCHESTRATOR_PRICES_AS_OF,
    orchestrator_cost_nano,
)
from mcp_perplexity_pro.usage import Usage, computed_usage, usage_from_orchestrator_response

logger = logging.getLogger(__name__)

AUTO_MODEL = "perplexity/auto"

# routing-and-reliability limits (orchestrator-client "Local request validation")
MAX_ROUTES = 5
MAX_ROUTE_NAME = 64
MAX_DESCRIPTION_BYTES = 1000
MAX_ROUTING_BYTES = 16384
RESERVED_ROUTE = "none"  # what the autoroute-route header says when no route matched
_ROUTE_NAME = re.compile(r"[A-Za-z0-9_.\-]{1,64}", re.ASCII)
_ROUTING_KEYS = frozenset({"default_model", "routes", "reasoning_effort"})
_ROUTE_KEYS = frozenset({"name", "description", "model"})


def _refuse(field: str, rule: str) -> PerplexityError:
    """The refusal names the field and the rule, never a value (a prompt may be in the request)."""
    return PerplexityError("invalid_request", f"{field}: {rule}")


def _encodable(value: str) -> bool:
    """False for a ``str`` UTF-8 cannot encode (a lone surrogate such as ``"\\ud800"``)."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _is_text(value: object) -> bool:
    return isinstance(value, str) and value != "" and value.strip() != "" and _encodable(value)


def _check_messages(messages: object) -> None:
    if not isinstance(messages, list) or not messages:
        raise _refuse("messages", "must be a non-empty list of messages")
    for index, message in enumerate(messages):
        where = f"messages[{index}]"
        if not isinstance(message, Mapping):
            raise _refuse(where, "must be an object with a role and content")
        if not _is_text(message.get("role")):
            raise _refuse(f"{where}.role", "must be non-empty text")
        if message.get("content") is None:
            raise _refuse(f"{where}.content", "is required")


def _check_route(route: object, index: int, seen: set[str]) -> None:
    where = f"routing.routes[{index}]"
    if not isinstance(route, Mapping):
        raise _refuse(where, "must be an object with a name, description and model")
    if set(route) - _ROUTE_KEYS:
        raise _refuse(where, "has an unknown key (allowed: name, description, model)")
    name = route.get("name")
    if not isinstance(name, str) or not _ROUTE_NAME.fullmatch(name):
        raise _refuse(
            f"{where}.name", "must be 1 to 64 characters of letters, digits, '_', '-' or '.'"
        )
    if name == RESERVED_ROUTE:
        raise _refuse(f"{where}.name", f"must not be {RESERVED_ROUTE!r}")
    if name in seen:
        raise _refuse(f"{where}.name", "repeats an earlier route")
    seen.add(name)
    description = route.get("description")
    if not isinstance(description, str) or description == "":
        raise _refuse(f"{where}.description", "must be non-empty text")
    if not _encodable(description):
        raise _refuse(f"{where}.description", "must be valid UTF-8 text")
    if len(description.encode("utf-8")) > MAX_DESCRIPTION_BYTES:
        raise _refuse(
            f"{where}.description", f"must be at most {MAX_DESCRIPTION_BYTES} UTF-8 bytes"
        )
    model = route.get("model")
    if not _is_text(model) or model == AUTO_MODEL:
        raise _refuse(f"{where}.model", f"must be a model id other than {AUTO_MODEL}")


def _check_routing(routing: object, model: object, reasoning_effort: object) -> None:
    if model != AUTO_MODEL:
        raise _refuse("routing", f"needs model {AUTO_MODEL}")
    if not isinstance(routing, Mapping):
        raise _refuse("routing", "must be an object")
    if set(routing) - _ROUTING_KEYS:
        raise _refuse(
            "routing", "has an unknown key (allowed: default_model, routes, reasoning_effort)"
        )
    default = routing.get("default_model")
    if not _is_text(default) or default == AUTO_MODEL:
        raise _refuse("routing.default_model", f"must be a model id other than {AUTO_MODEL}")
    routes = routing.get("routes")
    if not isinstance(routes, list) or not 1 <= len(routes) <= MAX_ROUTES:
        raise _refuse("routing.routes", f"must be a list of 1 to {MAX_ROUTES} routes")
    seen: set[str] = set()
    for index, route in enumerate(routes):
        _check_route(route, index, seen)
    if "reasoning_effort" in routing:
        if routing["reasoning_effort"] != "auto":
            raise _refuse("routing.reasoning_effort", "must be 'auto' when present")
        if reasoning_effort is not None:
            raise _refuse(
                "reasoning_effort", "cannot be set beside routing.reasoning_effort 'auto'"
            )
    # compact and unescaped is the smallest form: only a surely too large request is refused
    try:
        size = len(json.dumps(routing, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    except (UnicodeEncodeError, TypeError, ValueError):
        raise _refuse("routing", "must be valid UTF-8 text throughout") from None
    if size > MAX_ROUTING_BYTES:
        raise _refuse("routing", f"must serialize to at most {MAX_ROUTING_BYTES} bytes")


def build_request(
    *,
    model: str,
    messages: list[dict[str, Any]],
    max_tokens: int | None = None,
    reasoning_effort: str | None = None,
    routing: Mapping[str, Any] | None = None,
    prompt_cache_key: str | None = None,
) -> dict[str, Any]:
    """The JSON body of one chat completion, validated locally (nothing is sent for a bad one).

    Only these six fields exist (no ``stream``, no ``service_tier``). Whether ``model`` or a route
    model exists, or is callable at the account's tier, is never checked here: the API decides, and
    its 400 or 402 is the answer. The body holds copies, never the caller's objects.
    """
    if not _is_text(model):
        raise _refuse("model", "must be non-empty text")
    _check_messages(messages)
    if max_tokens is not None and (
        isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens < 1
    ):
        raise _refuse("max_tokens", "must be a positive integer")
    for field, value in (
        ("reasoning_effort", reasoning_effort),
        ("prompt_cache_key", prompt_cache_key),
    ):
        if value is not None and not _is_text(value):
            raise _refuse(field, "must be non-empty text")
    if routing is not None:
        _check_routing(routing, model, reasoning_effort)
    body: dict[str, Any] = {"model": model, "messages": copy.deepcopy(messages)}
    for field, value in (
        ("max_tokens", max_tokens),
        ("reasoning_effort", reasoning_effort),
        ("routing", copy.deepcopy(routing) if routing is not None else None),
        ("prompt_cache_key", prompt_cache_key),
    ):
        if value is not None:
            body[field] = value
    return body


# --- the response digest ----------------------------------------------------------------------

_AUTOROUTE = "x-perplexity-autoroute-"


@dataclass(frozen=True)
class Digest:
    """What a caller reads from one completion: the SERVED model, the text, the usage mapping as
    received and the four ``x-perplexity-autoroute-*`` facts. ``None`` is "not readable or not
    sent", never an empty string."""

    model: str | None = None
    id: str | None = None
    finish_reason: Any = None
    content: Any = None
    usage: Mapping[str, Any] | None = None
    outcome: str | None = None
    route: str | None = None
    confidence: float | None = None
    effort: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _text_or_none(value: object) -> str | None:
    return value if isinstance(value, str) and value != "" else None


def _header_facts(headers: object) -> dict[str, Any]:
    """The autoroute headers, matched case-insensitively. An unrecognized value is kept."""
    if not isinstance(headers, Mapping):
        return {}
    seen = {str(k).lower(): v for k, v in headers.items()}

    def get(name: str) -> str | None:
        return _text_or_none(seen.get(_AUTOROUTE + name))

    confidence = None
    raw = get("confidence")
    if raw is not None:
        try:
            number = float(raw)
        except ValueError:
            number = math.nan
        confidence = number if math.isfinite(number) else None
    return {
        "outcome": get("outcome"),
        "route": get("route"),
        "confidence": confidence,
        "effort": get("effort"),
    }


def _body_facts(body: object) -> dict[str, Any]:
    if not isinstance(body, Mapping):
        return {}
    facts: dict[str, Any] = {
        "model": _text_or_none(body.get("model")),
        "id": _text_or_none(body.get("id")),
    }
    usage = body.get("usage")
    facts["usage"] = usage if isinstance(usage, Mapping) else None
    choices = body.get("choices")
    first = choices[0] if isinstance(choices, list) and choices else None
    if isinstance(first, Mapping):
        facts["finish_reason"] = first.get("finish_reason")
        message = first.get("message")
        if isinstance(message, Mapping):
            facts["content"] = message.get("content")
    return facts


def digest(body: object, headers: object = None) -> Digest:
    """The digest of one response body and its headers. Total: whatever cannot be read is
    ``None`` and nothing raises (a billed response must never be lost to an odd shape)."""
    facts: dict[str, Any] = {}
    for read, source in ((_body_facts, body), (_header_facts, headers)):
        try:
            facts.update(read(source))
        except Exception:  # total by contract
            logger.warning("orchestrator digest: part of a response could not be read")
    return Digest(**facts)


# --- the usage of one call --------------------------------------------------------------------


def orchestrator_usage(raw: object, served_model: object) -> Usage:
    """The usage of one completion: the parsed token counts, priced at the model that SERVED the
    call (the response ``model``, never the requested ``perplexity/auto``). The cost is source
    ``computed`` and stamped ``ORCHESTRATOR_PRICES_AS_OF``; whenever it cannot be priced (unknown
    model, unreadable or missing counts, an unpriceable long-context cache write) it is the parsed
    usage itself, source ``none`` with cost 0 and every readable count kept. Never raises."""
    try:
        parsed = usage_from_orchestrator_response(raw)
        nano = orchestrator_cost_nano(
            served_model,
            parsed.input_tokens,
            parsed.output_tokens,
            parsed.cache_read_tokens,
            parsed.cache_creation_tokens,
        )
        if nano is None:
            return parsed
        return computed_usage(
            nano,
            price_table=ORCHESTRATOR_PRICES_AS_OF,
            input_tokens=parsed.input_tokens,
            output_tokens=parsed.output_tokens,
            total_tokens=parsed.total_tokens,
            cache_read_tokens=parsed.cache_read_tokens,
            cache_creation_tokens=parsed.cache_creation_tokens,
            reasoning_tokens=parsed.reasoning_tokens,
            raw=parsed.raw,
        )
    except Exception:  # total by contract
        logger.warning("orchestrator usage: cost could not be computed", exc_info=True)
        return Usage()


# --- the tier-aware listing report -------------------------------------------------------------

TOKEN_UNIT = "usd_per_1m_tokens"
ZDR_CAVEAT = (
    "The listing ignores zero data retention and organization model settings, so a listed model "
    "may still return 403 (forbidden). Callable here means the usage tier allows it."
)


@dataclass(frozen=True)
class TierReport:
    """Which documented models the account's usage tier can call, from one listing.

    ``callable``: listed and in the price table. ``not_callable``: documented, unlisted and above
    the account's tier. ``documented_not_listed``: documented, unlisted, at or below the tier (a
    retired or lagging model; it bounds nothing). ``non_text``: listed image and video models.
    ``unknown``: listed ids on neither list of the page (a call to one records an unknown cost).
    ``tier_min``/``tier_max``: the usage tier the listing implies (``tier_max`` ``None`` is open
    upward). Every list is sorted."""

    callable: list[str]
    not_callable: list[str]
    documented_not_listed: list[str]
    non_text: list[str]
    unknown: list[str]
    tier_min: int
    tier_max: int | None
    caveat: str = ZDR_CAVEAT

    def as_text(self) -> str:
        top = "and above" if self.tier_max is None else f"to {self.tier_max}"
        lines = [
            f"Implied usage tier: {self.tier_min} {top}.",
            f"{len(self.callable)} callable text models: {', '.join(self.callable) or 'none'}.",
            f"Documented, not callable at this tier: {', '.join(self.not_callable) or 'none'}.",
            "Documented, not listed: " + (", ".join(self.documented_not_listed) or "none") + ".",
            f"Listed non-text (image or video) models: {', '.join(self.non_text) or 'none'}.",
            f"Listed, unknown to the table: {', '.join(self.unknown) or 'none'}.",
            self.caveat,
        ]
        return "\n".join(lines)


def _listed_ids(listing: object) -> list[str]:
    """The text ids of a listing (the client's ``OrchestratorListing`` or its raw mapping),
    ignoring any entry whose pricing unit is not per million tokens."""
    entries = (
        listing.get("data") if isinstance(listing, Mapping) else getattr(listing, "data", None)
    )
    ids: list[str] = []
    for item in entries if isinstance(entries, list) else []:
        if isinstance(item, Mapping):
            model_id, pricing = item.get("id"), item.get("pricing")
        else:
            model_id, pricing = getattr(item, "id", None), getattr(item, "pricing", None)
        unit = pricing.get("unit") if isinstance(pricing, Mapping) else None
        if isinstance(model_id, str) and unit in (None, TOKEN_UNIT) and model_id not in ids:
            ids.append(model_id)
    return ids


def tier_report(listing: object) -> TierReport:
    """The tier-aware report of a listing. Pure and network-free; never raises.

    Lower bound: the highest minimum tier among listed known models. Upper bound: the lowest
    minimum tier above the lower bound among unlisted documented models, minus 1, open upward when
    there is none (so it is never below the lower bound)."""
    try:
        ids = _listed_ids(listing)
    except Exception:  # total by contract
        logger.warning("orchestrator tier report: listing could not be read", exc_info=True)
        ids = []
    listed = set(ids)
    known = sorted(listed & ORCHESTRATOR_PRICES.keys())
    non_text = sorted(listed & set(ORCHESTRATOR_NON_TEXT_MODELS))
    unknown = sorted(listed - ORCHESTRATOR_PRICES.keys() - set(ORCHESTRATOR_NON_TEXT_MODELS))
    lower = max((ORCHESTRATOR_PRICES[m].usage_tier for m in known), default=0)
    unlisted = {m: p.usage_tier for m, p in ORCHESTRATOR_PRICES.items() if m not in listed}
    above = [tier for tier in unlisted.values() if tier > lower]
    return TierReport(
        callable=known,
        not_callable=sorted(m for m, tier in unlisted.items() if tier > lower),
        documented_not_listed=sorted(m for m, tier in unlisted.items() if tier <= lower),
        non_text=non_text,
        unknown=unknown,
        tier_min=lower,
        tier_max=min(above) - 1 if above else None,
    )


# --- the costed helper -------------------------------------------------------------------------


@dataclass(frozen=True)
class CompleteResult:
    """What ``run_complete`` returns: the digest, the cost as a tool would report it
    (``cost_usd`` is an exact decimal string, ``None`` when unknown) and what was recorded."""

    digest: Digest
    cost_usd: str | None
    cost_source: str
    status: str
    project: str | None
    latency_ms: int


def _interpret(call: OrchestratorCall, requested: str | None) -> Recording:
    """The event for a 200. Total. A usage without a valid ``prompt_tokens`` and
    ``completion_tokens`` is ``unexpected_response`` (cost unknown); a billed call with valid
    counts is ``ok`` even when it has no readable choices."""
    body = call.response.model_dump()
    raw = body.get("usage")
    served = _text_or_none(body.get("model"))
    parsed = usage_from_orchestrator_response(raw)
    readable = parsed.input_tokens is not None and parsed.output_tokens is not None
    return Recording(
        status="ok" if readable else "unexpected_response",
        usage=orchestrator_usage(raw, served) if readable else parsed,
        model=served,
        preset=requested,
        request_id=_text_or_none(body.get("id")),
    )


async def run_complete(
    app: Any, *, tool: str, project: str | None, body: dict[str, Any]
) -> CompleteResult:
    """Send one chat completion and record it (``costed.costed_call``, its sixth caller: no new
    ``record_usage`` site) under the caller's ``tool`` name, API family ``orchestrator``. The
    event's model is the SERVED model, its preset the requested one (``perplexity/auto`` for a
    routed call). Failures are recorded with their category and re-raised; a 200 whose usage
    cannot be read is recorded ``unexpected_response`` and raises it. ``body`` comes from
    ``build_request``. No MCP tool calls this: it is for in-process callers."""
    requested = _text_or_none(body.get("model")) if isinstance(body, Mapping) else None
    costed = await costed_call(
        app,
        tool=tool,
        api="orchestrator",
        project=project,
        preset=requested,
        call=lambda: app.client.orchestrator_complete(body),
        record=lambda call: _interpret(call, requested),
    )
    if costed.status == "unexpected_response":
        raise PerplexityError(
            "unexpected_response",
            "The Orchestrator response has no readable prompt_tokens and completion_tokens.",
        )
    cost_usd, cost_source = cost_fields(costed.recording.usage if costed.recording else None)
    return CompleteResult(
        digest=digest(costed.result.response.model_dump(), costed.result.headers),
        cost_usd=cost_usd,
        cost_source=cost_source,
        status=costed.status or "ok",
        project=costed.project,
        latency_ms=costed.latency_ms,
    )
