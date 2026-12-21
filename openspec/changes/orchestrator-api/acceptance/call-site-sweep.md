# 6.1 Call-site completeness sweep (2026-12-20)

Every list below was produced by `rg -n "<pattern>" src/` on the tree at the commit that adds
this file; nothing is typed from memory. Tests are named where a rule is pinned.

## Mechanical output (src/ only)

| Pattern | Hits |
|---|---|
| `API_FAMILIES\|_PARSERS` | `usage.py:525` (definition), `:533` (`_PARSERS`), `:641` (reader: `_PARSERS.get(api)`), `:692` (reader: `api not in API_FAMILIES` in `record_usage`) |
| `computed_usage\(` | `usage.py:181` (def), `search.py:304`, `orchestrator.py:274`, `embeddings.py:117`, `decisions.py:327` |
| `request_json\(` | `client.py` only: `:214` (def) and nine callers (`:315 :330 :350 :359 :365 :372 :378 :385 :391 :411 :426`; 411 and 426 are the Orchestrator pair) |
| `costed_call\(` | `search.py:323`, `agent.py:717`, `orchestrator.py:424`, `embeddings.py:294`, `matrix_refresh.py:253`, `decisions.py:376` (six callers) |
| `record_usage\(` | `usage.py:761` (def), `agent.py:1016` (observation core), `costed.py:108`, `costed.py:127` |
| `category_for_status\|error_from_response` | `errors.py:82`, `:109`, `:125`; `client.py:23` (import), `:282` (the only call) |
| `price_table` | `usage.py:153 181-220 660 668`, `orchestrator.py:276`, `storage/models.py:87`, migration `0002` |
| `status_categories\|on_response` | `client.py:222-286` (`request_json`), `:416-417` (`orchestrator_complete`), `:427` (`list_orchestrator_models`) |

Doc mentions (`rg -i "four famil|five .*costed|Agent, Search, Embeddings"` over README.md, CLAUDE.md,
docs/, src/): found two stale statements, fixed in this commit (below); the rest already name
the Orchestrator or are not about families.

## Rule 1: an unknown family is refused and `orchestrator` is accepted

- Holds: `record_usage` (`usage.py:692`) is the only reader of `API_FAMILIES`, and it is the only
  writer of `usage_events.api`; `_PARSERS.get(api)` (`:641`) is the only parser lookup. Both are
  reached by every costed call because `record_usage(` is called only from `costed.py` and the
  observation core, and the observation core writes `api="agent"`.
- Not enforced elsewhere, justified: no `CHECK` constraint on `usage_events.api` (task 2.2 sweep; a
  migration for a vocabulary that grows would be the inverse problem), and `usage_report` validates
  no family (it groups whatever is stored, so old and new rows both read).
- Pinned by `test_usage_types.py`, `test_usage_parse_orchestrator.py`, `test_orchestrator_costed.py`.

## Rule 2: Orchestrator cost computed at the served model, never a default

- Holds: the one price lookup is `pricing.orchestrator_cost_nano(model, ...)`, called from the one
  place `orchestrator_usage(raw, served_model)`; `served_model` is the response body's `model`
  (digest), never the request model, never `AUTO_MODEL`. `run_complete` is the only caller of
  `orchestrator_usage` (`orchestrator.py` rg `orchestrator_usage(`).
- No default: `ORCHESTRATOR_PRICES.get(model)` returns None for an unlisted id; there is no
  fallback row. `computed_usage` is not called with a guessed number anywhere (the four
  `computed_usage(` callers each pass their own figure).
- Not applicable: `search.py`, `decisions.py`, `embeddings.py` price by their own documented tables
  and are not Orchestrator callers.
- Pinned by `test_pricing_orchestrator.py`, `test_orchestrator_usage.py`, `test_orchestrator_costed.py`.

## Rule 3: 402 is `forbidden` for this API only

- Holds: the override travels as `status_categories` and only `orchestrator_complete` and
  `list_orchestrator_models` pass it. `error_from_response` (one call, `client.py:282`) applies it
  per call; `category_for_status` is unchanged, so 402 stays `unexpected_response` everywhere else.
- GAP FOUND AND FIXED: `test_client_request_hooks.py` pinned the default-off path for the
  models, agent, search, decisions and embeddings callers but not the matrix probe callers
  (`probe_effort`, `probe_input`, which also use `request_json`). New
  `tests/test_orchestrator_call_sites.py` pins the probes to `unexpected_response` on 402 and
  asserts structurally that only the two Orchestrator methods pass `status_categories=`.
- Pinned by `test_client_orchestrator.py`, `test_client_request_hooks.py`, `test_orchestrator_call_sites.py`.

## Rule 4: long-context range priced at long rates; unpriceable cases unknown

- Holds: a single function, `pricing.orchestrator_cost_nano`, applies `LongContext.applies()`
  (`>272k` OpenAI, `>100k` haiku-5-5, `>=200k` xAI, as the page words each). No other code
  computes an Orchestrator figure (the rg of `ORCHESTRATOR_PRICES` shows `pricing.py`,
  `orchestrator.py` tier_report listing only, and tests).
- Unknown (cost 0 with source `none`): unlisted model, a cache write inside the long-context
  range, out-of-range or non-integer counts, unreadable cache field.
- Pinned by `test_pricing_orchestrator.py` (boundaries at, below and above each threshold).

## Rule 5: no MCP tool exposes the API

- Holds: `tools/__init__.py:register_tools` registers no Orchestrator module; the
  `build_request`, `run_complete` and `tier_report` hits are all outside `tools/` (the
  `tools/*.py` `build_request(` hits are the Agent, Search and Decisions builders).
  `help_text.py` has no Orchestrator entry (a registered tool without one fails the suite, and
  there is none), and the tools/list budget is unchanged.
- Pinned by `test_orchestrator_no_tool.py` and `test_tools_list_budget.py`.

## README, help and CLAUDE.md mentions

| Place | State | Action |
|---|---|---|
| `README.md` costed.py row (~line 1963) | said Agent, Search, Decisions and Embeddings tools and the matrix probe | fixed: names the Orchestrator call path |
| `CLAUDE.md` "How to record usage" (line 230) | listed four APIs | fixed: names Orchestrator |
| `CLAUDE.md` module table, `costed.py` row | six callers (task 4.4) | already correct |
| `docs/how-to-record-usage.md` | six callers and the family list | already correct (task 4.4) |
| `src/mcp_perplexity_pro/costed.py` docstring | six callers | already correct |
| `help_text.py:273`, `command.py:181` | generic "every costed call is recorded", no count | no change needed |
| `tests/test_wiring_one_event_per_call.py:233` | per-tool wiring of four tools, not the family list | not applicable; the Orchestrator caller is pinned by `test_contract_checks.py` (six callers) |

## Verdict

Rules hold at every call site. One test gap (matrix probes on 402) and two stale doc sentences
found and fixed; no production-code defect.
