# 6.2 Inverse sweep (2026-12-20)

For each operation this change adds: the inverse, whether it ships, and where it is exercised.
Code-path inverses are pinned in `tests/test_orchestrator_inverses.py`.

| Operation added | Inverse | Ships? | Evidence or justification |
|---|---|---|---|
| A model added to `ORCHESTRATOR_PRICES` | Remove it when Perplexity retires it | Ships as an edit of the table, no verb. The CALL side is the inverse that matters: a served model with no row records cost 0 with source `none` (unknown), tokens kept | `test_a_model_removed_from_the_table_makes_the_call_cost_unknown`; `test_adding_a_model_is_priced_only_with_a_row` (add, remove, re-add both directions). The listing check (`tier_report`) reports a still-listed model with no row as `unknown`: `test_a_model_removed_from_the_table_is_reported_unknown_when_still_listed`. `tests/test_pricing_orchestrator_live.py` (live) is the tripwire that tells the maintainer a row must go |
| The 402 override (`status_categories`) | Its absence on every other API | Ships | `test_client_request_hooks.py` (models, agent, search, decisions, embeddings, get_run, cancel_run) plus `test_orchestrator_call_sites.py` (matrix probes) keep 402 as `unexpected_response`; the override is per call, with no process state to unset |
| `request_json(on_response=..., status_categories=...)` | The default-off path | Ships: both default to `None`; a call that passes neither behaves as before | `test_client_request_hooks.py` asserts each pre-existing caller gets the old category and never invokes a hook; `on_response` raising is logged and ignored (`cc44cb3`) |
| `computed_usage(price_table=...)` | The default stamp | Ships: `price_table=None` stamps `PRICES_AS_OF` (2026-10-29), so Search, Decisions and Embeddings rows are unchanged; an empty or non-text date gives source `none`, never a guessed stamp | `test_the_default_stamp_is_still_the_2026_10_29_documented_prices_date`; `test_old_rows_keep_their_stamp_beside_an_orchestrator_row` (one table, two stamps). No migration, no rewrite of old rows: stamps are write-once |
| `orchestrator` added to `API_FAMILIES` / `_PARSERS` | Removing it (a revert) | Ships as a plain code revert, no migration: nothing in the schema names the family (no CHECK, task 2.2). After the revert, stored `orchestrator` events must still be reportable and new writes refused | `test_after_a_revert_of_the_family_stored_events_are_still_reported`: the recorder refuses the family (returns False, stores nothing) while `usage_report` still groups the stored row (1 call, 3700 nano-USD). Not shipped: purging orchestrator rows on revert; deleting spend history is the wrong default (see the README "Downgrading drops spend history" rule), so the rows stay |
| `Client.list_orchestrator_models` / `orchestrator_complete` | None needed: read and one costed POST with no stored state of their own | n/a | The only state is the `usage_events` row, covered above |
| `tier_report` | None needed: pure function over a listing | n/a | |
| Spec amendment `b4b08ac` (text-model table plus a non-text list) | Moving an id between the table and `ORCHESTRATOR_NON_TEXT_MODELS` | Ships as an edit; `test_pricing_orchestrator_table.py` asserts the two sets are disjoint and the listing's ids are covered | |

No operation was found whose inverse is missing and unjustified.
