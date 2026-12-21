"""Documented Perplexity prices, in integer nano-USD (10^-9 USD), for costs the API does not report.

Verified 2026-10-29 against ``PRICES_SOURCE`` (design D4). A computed cost is only ever a
fallback for a response that carries no cost of its own, and every event it prices stores
``PRICES_AS_OF`` so a later price change cannot silently reinterpret old rows. A test pins every
constant to a recorded copy of the page's tables (``tests/fixtures/pricing_page.json``), and a
``live``-marked test re-fetches the page.

Unit of each price: per request (Search), per token (Embeddings, Decisions input), per
invocation (Agent tools) or per session (Agent ``sandbox``). Agent token prices are not here:
the Agent response reports its own cost.

The Orchestrator API's per-token table is a second, separately dated table
(``ORCHESTRATOR_PRICES_AS_OF``); see "Orchestrator" below.
"""

from __future__ import annotations

from dataclasses import dataclass

PRICES_AS_OF = "2026-10-29"
PRICES_SOURCE = "https://docs.perplexity.ai/docs/getting-started/pricing.md"

# Search API: $5.00 per 1,000 requests standard, $1.00 with ``search_type: "fast"``.
SEARCH_NANO_PER_REQUEST = {"standard": 5_000_000, "fast": 1_000_000}

# Embeddings: $0.004 / $0.03 per 1M tokens standard, $0.008 / $0.05 contextualized.
EMBEDDINGS_NANO_PER_TOKEN = {
    "pplx-embed-v1-0.6b": 4,
    "pplx-embed-v1-4b": 30,
    "pplx-embed-context-v1-0.6b": 8,
    "pplx-embed-context-v1-4b": 50,
}

# Decisions: the page's two rows only (the guard compares this table with the page): $0.02 per 1M
# input tokens for ``pplx-decider-v1.2``, $0.01 for ``pplx-decider-flash-v1.2``; output is free
# and there is no per-request fee.
DECISIONS_NANO_PER_INPUT_TOKEN = {"pplx-decider-v1.2": 20, "pplx-decider-flash-v1.2": 10}

# Every other accepted Decisions name and the page row it bills as (the page's notes: the old
# names select v1.2 and bill at $0.02; an alias bills at the model it selects). A test compares
# this map with the recorded notes. A name in neither table has an unknown cost, never $0.02.
DECISIONS_PRICED_AS = {
    "pplx-decider-v1.1-27b": "pplx-decider-v1.2",
    "pplx-decider-v1-27b": "pplx-decider-v1.2",
    "pplx-decider-latest": "pplx-decider-v1.2",
    "perplexity/pplx-decider-latest": "pplx-decider-v1.2",
    "pplx-decider-flash-latest": "pplx-decider-flash-v1.2",
    "perplexity/pplx-decider-flash-latest": "pplx-decider-flash-v1.2",
}

# Agent tools, keyed by their documented name. ``web_search`` here is the standard price; the
# Fast Search price is ``AGENT_WEB_SEARCH_FAST_NANO``. ``sandbox`` is per session (a 20-minute
# billing window); searches made from inside it cost ``AGENT_SANDBOX_SEARCH_NANO`` each.
AGENT_TOOL_NANO = {
    "web_search": 2_500_000,
    "image_search": 2_500_000,
    "fetch_url": 500_000,
    "people_search": 5_000_000,
    "finance_search": 5_000_000,
    "sandbox": 30_000_000,
}
AGENT_WEB_SEARCH_FAST_NANO = 1_000_000
AGENT_SANDBOX_SEARCH_NANO = 2_500_000

# The key under which ``usage.tool_calls_details`` reports an upstream tool can differ from the
# documented name. Only ``search_web`` has been observed (for ``web_search``, Fast Search
# preset); any other alias is for ``py-agent-api`` to confirm against a live run.
AGENT_TOOL_ALIASES = {"search_web": "web_search"}


# --- Cost helpers ---------------------------------------------------------------------------
# Each returns exact integer nano-USD, or ``None`` for an unknown model, tool or search type and
# for a count that is not a non-negative int, so a caller can fall back to "cost unknown".
# They never raise. The per-cost cap (``usage.MAX_COST_NANO``) is applied by ``computed_usage``.


def _count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _lookup(table: dict[str, int], key: object) -> int | None:
    return table.get(key) if isinstance(key, str) else None  # an unhashable key must not raise


def _times(price: int | None, count: object) -> int | None:
    n = _count(count)
    return None if price is None or n is None else price * n


def search_cost_nano(requests: int, search_type: str) -> int | None:
    """Search API: one billing unit per successful request; ``search_type`` is ``"standard"``
    or ``"fast"``."""
    return _times(_lookup(SEARCH_NANO_PER_REQUEST, search_type), requests)


def embeddings_cost_nano(model: str, tokens: int) -> int | None:
    return _times(_lookup(EMBEDDINGS_NANO_PER_TOKEN, model), tokens)


def decisions_cost_nano(model: object, input_tokens: int) -> int | None:
    """Decisions: input tokens only (output is free, there is no per-request fee), at the rate of
    ``model``, the name the REQUEST used: a page row, or a name that ``DECISIONS_PRICED_AS`` maps
    to one. Any other name, or one that is not text, is unknown (``None``), never a default."""
    if not isinstance(model, str):
        return None
    row = DECISIONS_PRICED_AS.get(model, model)
    return _times(_lookup(DECISIONS_NANO_PER_INPUT_TOKEN, row), input_tokens)


def agent_tool_cost_nano(
    tool: str, invocations: int, *, search_type: str | None = None
) -> int | None:
    """An Agent upstream tool: ``invocations`` calls (``sandbox``: sessions) of ``tool``.

    ``tool`` may be the documented name or an observed alias (``search_web``). The response key
    does not say whether a web search was standard or Fast Search, so ``search_type="fast"``
    selects the Fast Search price; any other value but ``None``/``"standard"`` is unknown.
    """
    name = _lookup(AGENT_TOOL_ALIASES, tool) or tool
    price = _lookup(AGENT_TOOL_NANO, name)
    if name == "web_search" and search_type not in (None, "standard"):
        price = AGENT_WEB_SEARCH_FAST_NANO if search_type == "fast" else None
    return _times(price, invocations)


# --- Orchestrator (orchestrator-api, specs/orchestrator-pricing-tiers) -------------------------
# Per-token prices of the text models of ``POST /orchestrator/v1/chat/completions``, in integer
# nano-USD per token (a page rate of $X per 1M tokens is X * 1000). Two recorded sources pin it:
# the page (tier, base and long-context rates) and the listing (base rates and the cache-write
# rate, which only the listing states). A model the tier-1 listing hides has no cache-write rate
# and stays without one. Image and video models and ``perplexity/auto`` are NOT in the table.
# ``usage_tier`` is the model's minimum usage tier, kept apart from the routing tiers.

ORCHESTRATOR_PRICES_AS_OF = "2026-12-20"
ORCHESTRATOR_PRICES_SOURCE = "https://docs.perplexity.ai/docs/orchestrator/models.md"


@dataclass(frozen=True)
class LongContext:
    """Rates for a call whose ``prompt_tokens`` is above ``threshold`` (``op`` ``">"``) or at or
    above it (``op`` ``">="``), exactly as the page writes the boundary (``>272k``, ``>=200k``)."""

    op: str
    threshold: int
    input: int
    output: int
    cache_read: int

    def applies(self, prompt_tokens: int) -> bool:
        if self.op == ">=":
            return prompt_tokens >= self.threshold
        return prompt_tokens > self.threshold


@dataclass(frozen=True)
class OrchestratorPrice:
    usage_tier: int
    input: int
    output: int
    cache_read: int
    cache_write: int | None  # None: unstated, so a positive cache-write count prices as unknown
    long_context: LongContext | None


ORCHESTRATOR_PRICES: dict[str, OrchestratorPrice] = {
    "anthropic/claude-fable-5-2": OrchestratorPrice(2, 8_000, 40_000, 200, None, None),
    "anthropic/claude-fable-5-1": OrchestratorPrice(2, 10_000, 50_000, 250, None, None),
    "anthropic/claude-fable-5": OrchestratorPrice(2, 10_000, 50_000, 1_000, None, None),
    "anthropic/claude-opus-5-5": OrchestratorPrice(2, 4_000, 20_000, 200, None, None),
    "anthropic/claude-opus-5": OrchestratorPrice(2, 5_000, 25_000, 500, None, None),
    "anthropic/claude-sonnet-5-5": OrchestratorPrice(1, 2_000, 10_000, 100, 2_500, None),
    "anthropic/claude-sonnet-5": OrchestratorPrice(1, 2_000, 10_000, 200, 2_500, None),
    "anthropic/claude-haiku-5-5": OrchestratorPrice(
        1, 100, 500, 10, 125, LongContext(">", 100_000, 500, 2_500, 50)
    ),
    "anthropic/claude-opus-4-8": OrchestratorPrice(1, 5_000, 25_000, 500, 6_250, None),
    "anthropic/claude-opus-4-7": OrchestratorPrice(1, 5_000, 25_000, 500, 6_250, None),
    "anthropic/claude-opus-4-6": OrchestratorPrice(1, 5_000, 25_000, 500, 6_250, None),
    "anthropic/claude-opus-4-5": OrchestratorPrice(1, 5_000, 25_000, 500, 6_250, None),
    "anthropic/claude-sonnet-4-6": OrchestratorPrice(1, 3_000, 15_000, 300, 3_750, None),
    "anthropic/claude-sonnet-4-5": OrchestratorPrice(1, 3_000, 15_000, 300, 3_750, None),
    "anthropic/claude-haiku-4-5": OrchestratorPrice(1, 1_000, 5_000, 100, 1_250, None),
    "openai/gpt-6.3-astra": OrchestratorPrice(
        1, 8_000, 40_000, 400, 10_000, LongContext(">", 272_000, 16_000, 60_000, 800)
    ),
    "openai/gpt-6.2-astra": OrchestratorPrice(
        1, 8_000, 40_000, 400, 10_000, LongContext(">", 272_000, 16_000, 60_000, 800)
    ),
    "openai/gpt-6.2-sol": OrchestratorPrice(
        1, 2_000, 10_000, 100, 2_500, LongContext(">", 272_000, 4_000, 15_000, 200)
    ),
    "openai/gpt-6.1-sol": OrchestratorPrice(
        1, 2_000, 10_000, 100, 2_500, LongContext(">", 272_000, 4_000, 15_000, 200)
    ),
    "openai/gpt-6.1-terra": OrchestratorPrice(
        1, 1_000, 5_000, 50, 1_250, LongContext(">", 272_000, 2_000, 7_500, 100)
    ),
    "openai/gpt-6-astra": OrchestratorPrice(
        1, 10_000, 50_000, 1_000, 12_500, LongContext(">", 272_000, 20_000, 75_000, 2_000)
    ),
    "openai/gpt-6-sol": OrchestratorPrice(
        1, 2_000, 10_000, 200, 2_500, LongContext(">", 272_000, 4_000, 15_000, 400)
    ),
    "openai/gpt-6-luna": OrchestratorPrice(
        1, 100, 500, 10, 125, LongContext(">", 272_000, 200, 750, 20)
    ),
    "openai/gpt-5.6-sol": OrchestratorPrice(
        1, 5_000, 30_000, 500, 6_250, LongContext(">", 272_000, 10_000, 45_000, 1_000)
    ),
    "openai/gpt-5.6-terra": OrchestratorPrice(
        1, 2_000, 12_000, 200, 2_500, LongContext(">", 272_000, 4_000, 18_000, 400)
    ),
    "openai/gpt-5.6-luna": OrchestratorPrice(
        1, 200, 1_200, 20, 250, LongContext(">", 272_000, 400, 1_800, 40)
    ),
    "openai/gpt-5.5": OrchestratorPrice(
        1, 5_000, 30_000, 500, None, LongContext(">", 272_000, 10_000, 45_000, 1_000)
    ),
    "openai/gpt-5.4": OrchestratorPrice(
        1, 2_500, 15_000, 250, None, LongContext(">", 272_000, 5_000, 22_500, 500)
    ),
    "openai/gpt-5.4-mini": OrchestratorPrice(1, 750, 4_500, 75, None, None),
    "openai/gpt-5.4-nano": OrchestratorPrice(1, 200, 1_250, 20, None, None),
    "openai/gpt-5.3-codex": OrchestratorPrice(1, 3_500, 28_000, 350, None, None),
    "openai/gpt-5.2": OrchestratorPrice(1, 1_750, 14_000, 175, None, None),
    "openai/gpt-5.1": OrchestratorPrice(1, 1_250, 10_000, 125, None, None),
    "google/gemini-4-carbon": OrchestratorPrice(1, 4_000, 20_000, 200, None, None),
    "google/gemini-4-neon": OrchestratorPrice(1, 3_000, 15_000, 150, None, None),
    "google/gemini-helium": OrchestratorPrice(1, 1_500, 7_500, 75, None, None),
    "google/gemini-4-hydrogen": OrchestratorPrice(1, 1_500, 7_500, 75, None, None),
    # The 3.7 and 3.8 flash rates below apply only through 2026-12-31 (the page says so): refresh
    # these two rows (and their pinning fixture) in January 2027.
    "google/gemini-3.8-flash": OrchestratorPrice(0, 750, 3_750, 75, None, None),
    "google/gemini-3.7-flash": OrchestratorPrice(0, 750, 3_750, 75, None, None),
    "google/gemini-3.6-flash": OrchestratorPrice(0, 1_500, 7_500, 150, None, None),
    "google/gemini-3.5-flash": OrchestratorPrice(0, 1_500, 9_000, 150, None, None),
    "google/gemini-3.5-flash-lite": OrchestratorPrice(0, 300, 2_500, 30, None, None),
    "xai/grok-4.7": OrchestratorPrice(
        0, 2_000, 6_000, 500, 2_000, LongContext(">=", 200_000, 4_000, 12_000, 1_000)
    ),
    "xai/grok-4.6": OrchestratorPrice(
        0, 2_000, 6_000, 500, None, LongContext(">=", 200_000, 4_000, 12_000, 1_000)
    ),
    "xai/grok-4.5": OrchestratorPrice(
        0, 2_000, 6_000, 300, None, LongContext(">=", 200_000, 4_000, 12_000, 600)
    ),
    "perplexity/glm-5.3": OrchestratorPrice(0, 1_400, 4_400, 260, None, None),
    "perplexity/glm-5.3-flash": OrchestratorPrice(0, 150, 500, 30, None, None),
    "perplexity/deepseek-v4.1-flash": OrchestratorPrice(0, 300, 1_200, 6, None, None),
    "perplexity/deepseek-v4.1-flash-1214": OrchestratorPrice(0, 300, 1_200, 6, None, None),
    "perplexity/deepseek-v4-pro-0813": OrchestratorPrice(0, 1_320, 3_960, 44, None, None),
    "perplexity/kimi-k3": OrchestratorPrice(0, 3_000, 15_000, 300, None, None),
    "amazon/ergo-1.0": OrchestratorPrice(0, 1_000, 3_000, 30, 1_250, None),
    "perplexity/hydra-1-flash": OrchestratorPrice(0, 150, 500, 30, None, None),
}


# The image and video models of the page (priced per token, image or second, and never called on
# ``/chat/completions``). They are NOT in ``ORCHESTRATOR_PRICES``: the listing carries them, some
# with zero rates, and the tier report names them so they are neither callable text nor unknown.
# A test pins this tuple to the recorded page's Image Models and Video Models tables.
ORCHESTRATOR_NON_TEXT_MODELS: tuple[str, ...] = (
    "openai/gpt-image-2.6-sunburst",
    "openai/gpt-image-2.6-flare",
    "openai/gpt-image-2.5-sunburst",
    "openai/gpt-image-2.5-flare",
    "openai/gpt-image-2",
    "google/nano-banana-3",
    "google/nano-banana-2.1",
    "bytedance/seedream-5",
    "bytedance/seedance-2-5",
)


_MAX_COUNT = 10**12  # a trillion tokens in one call is far above any context window


def _token_count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= _MAX_COUNT:
        return None
    return value


def orchestrator_cost_nano(
    model: object,
    prompt_tokens: object,
    completion_tokens: object,
    cache_read_tokens: object = 0,
    cache_write_tokens: object = 0,
) -> int | None:
    """One Orchestrator call's cost in exact nano-USD from the SERVED model's row, or ``None``
    (unknown, never a guess and never a default rate). Never raises.

    Fresh input (``prompt_tokens`` minus the cache counts) is charged at the input rate, cache
    reads and writes at theirs, and every completion token (reasoning included) at the output
    rate. A call in the row's long-context range uses the long-context rates throughout. Cache
    counts default to 0 (a response that omits them); a ``None`` or malformed one is unreadable
    and the cost is unknown. Also unknown: no row, an invalid count, cache counts above the prompt,
    a positive cache count without a rate, and a cache write inside the long-context range (the
    page gives no such rate).
    """
    try:
        row = ORCHESTRATOR_PRICES.get(model) if isinstance(model, str) else None
        counts = [
            _token_count(v)
            for v in (prompt_tokens, completion_tokens, cache_read_tokens, cache_write_tokens)
        ]
        if row is None or None in counts:
            return None
        prompt, completion, read, write = counts
        if read + write > prompt:
            return None
        rates = (row.input, row.output, row.cache_read)
        long = row.long_context
        if long is not None and long.applies(prompt):
            if write > 0:
                return None
            rates = (long.input, long.output, long.cache_read)
        rate_in, rate_out, rate_read = rates
        if write > 0 and row.cache_write is None:
            return None
        return (
            (prompt - read - write) * rate_in
            + read * rate_read
            + (write * (row.cache_write or 0))
            + completion * rate_out
        )
    except Exception:  # total by contract
        return None
