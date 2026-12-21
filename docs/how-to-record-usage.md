# How to record usage

Moved verbatim from `CLAUDE.md` on 2026-12-20; `CLAUDE.md` keeps the hard rules and points here.

Every costed upstream call (Agent, Search, Embeddings, Decisions, Orchestrator) stores one `usage_events` row
through `usage.record_usage` (contract: `openspec/changes/archive/2026-10-09-py-usage-log/design.md`
D6 to D8). SQLite has one writer and a write `unit_of_work` holds its lock until it commits, so the
order matters:

1. `validate_project_name(project or DEFAULT_PROJECT)` (pure, no database).
2. Resolve the project with `get_or_create_project` in a short write unit that **commits before
   the call**. A project created here survives a later failure of the call (an empty project).
3. Make the upstream call holding **no write unit**. A write unit open across an LLM call blocks
   every other writer for its length.
4. `await record_usage(engine, tool=..., api=..., status=..., usage=body.get("usage"), model=...,
   preset=..., request_id=body.get("id"), project=name, latency_ms=..., secrets=(api_key,))`
   while holding no write unit on that engine. Inside the caller's open one it waits the busy
   timeout for its own caller's lock, fails and returns `False`, and the event is lost.
5. Run the tool's own write unit **last**, so its rollback on failure cannot remove the event.

For a failed call (a `PerplexityError`), record with `status=exc.category` and no usage, then
re-raise. The production implementation of the whole pattern is `costed.costed_call`.
`tests/usage_support.py::costed_call` is a test-only copy of the order, so the shared name does not
mislead; it is a pure example of the whole pattern.

**Production callers.** `record_usage` is called from exactly two functions in `src/`, found with
`rg "record_usage\(" src/` (the definition in `usage.py` aside), and a new costed tool must not add
a third by inlining the sequence above:

- **`costed.costed_call`** (two `record_usage(` lines, the failure and the response). It does steps
  1 to 4 in that order and has six callers, found with `rg "costed_call\(" src/`:
  `agent.run_costed`, `search.run_search`, `decisions.run_decide`, `embeddings.run_embed`, `orchestrator.run_complete` (no MCP tool: the caller supplies the tool name, the cost is computed from tokens at the served model) and `matrix_refresh.probe_request` (the probe uses `unscoped=True`, so its events carry tool `model_matrix` and no project). **A new costed
  tool calls `costed_call` with its own `record` interpreter instead of inlining the sequence.**
  The interpreter runs after the upstream call returned, so it must never raise (`costed_call`
  records `unexpected_response` with no usage if it does). Search cost is **computed**: the response
  carries no usage, so `search_usage` books one unit at the documented price, and a 200 the tool
  cannot read is recorded `unexpected_response` with an unknown cost (the usage totals stay a lower
  bound). Decisions cost is **computed from input tokens**: the response carries token counts and
  no cost, so `decisions_usage` books `input_tokens` at the documented 20 nano-USD each (output is
  free), and an unreadable count is an unknown cost, never zero. `cost_fields` (in `costed.py`)
  turns the recorded usage into the result's cost and is shared by the search and decide tools.
  Embeddings cost is **reported**: the response carries `usage.cost.total_cost` in USD, so the
  parser registered in `_PARSERS` for `embeddings` (`usage_from_embeddings_response`) reads it
  (source `reported`, only when the currency is `USD`), and `embeddings_usage` falls back to
  `computed_usage` from `prompt_tokens` at the documented 4 or 30 nano-USD per token, else unknown
  (`none`), and never replaces a reported cost. The response has no id, so the event's request id is
  null and each request records (no dedupe). `run_embed` makes one request per batch or search, and
  `index` records each batch before writing its chunks: that chunk write follows a billed call, so it
  is wrapped in `agent.shielded_write`, and it runs under the per-project `embed_locks` that `index`
  and `delete` hold (`search` and `status` take no lock). A search over a combination with nothing
  stored makes no request and records no event.
- **`agent.run_costed`** wraps `costed_call` with the Agent rules. It supplies steps 1
  to 4 through it: validate the project name, commit the project in a short write unit
  (`resolve_project=False` for a chat send that already found its project), the timed call with no
  write unit open, then record. `perplexity_ask`, `perplexity_chat` send and the
  `perplexity_research` submit call it, and each does its own write (a chat row, a job row) after it
  returns, which is step 5. **A new costed Agent tool calls `run_costed` instead of inlining the
  sequence.** A background submit records only a terminal body; a queued run is recorded later.
- **The observation core, `agent.observe_job_locked`** (called under the job's lock by
  `observe_job` and by `perplexity_jobs cancel`). It records a background run at its first terminal
  observation: under the job lock it re-reads the row, fetches, and if the run is terminal and no
  event for its response id exists yet (`_event_exists`: the unique index only covers `ok` events),
  calls `record_usage` with no write unit open, then updates the row in its own shielded unit. One
  observation is two units of work and no two jobs share one. A run nobody observes is never
  recorded; a project deleted with running jobs loses their spend (`running_jobs`).

- **Status.** For an Agent response call `agent_response_status(body)`: `"ok"` records it,
  `"unexpected_response"` records it with that status and whatever usage it reports, and `None`
  (queued or in progress, no usage yet) means **do not record**: an `ok` row for a pending response
  would take the dedupe key of the real terminal one. Never re-derive that rule.
- **Pass the raw mapping.** `usage` accepts a parsed `Usage`, the raw usage mapping or `None`; the
  recorder parses a mapping itself, inside its guarded block, with the parser registered in
  `_PARSERS` for `api`. A new API adds its parser there after probing the live response; an API
  with none stores the mapping with cost source `none`. Pass `body.get("usage")`, never
  `body["usage"]`. If the response carries no cost, build the usage with `computed_usage(cost,
  **facts)` from `pricing.py`, which stamps `PRICES_AS_OF`.
- **It never raises an error** (a cancellation is re-raised after the shielded write lands; it catches `Exception`, logs with secrets removed, returns `False`). `True`
  means stored. `False` also covers an unknown `api` or `status`, and a duplicate: one `ok` row per
  `(api, request_id)`, enforced by a partial unique index, so a retry of the same response is not
  counted twice. Errors have no such key and always store.
- **Cancellation.** The write is shielded, so a cancel arriving after the upstream call returns
  still lets the event land. A call cancelled before the response is not recorded and may still
  have been billed.
- **Redaction.** Pass the API key in `secrets`. Every text field and `usage_json` is redacted
  before storage (`redaction.redact_text`); the documented `pplx-embed-*` and `pplx-decider-*`
  model ids are exempt so they are stored as written. A project name is validated, never redacted.
- **Money** is integer nano-USD (10^-9 USD), never a float; a cost is `reported`, `computed` or
  `none` (unknown, stored as 0). `perplexity_usage` states the sum as a lower bound.

The `google/gemini-3.7-flash` and `google/gemini-3.8-flash` rows of `ORCHESTRATOR_PRICES` carry
promotional rates that expire 2026-12-31; re-capture the price table (`tests/capture_orchestrator.py`)
on or after 2027-01-01.
