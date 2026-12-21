# Live acceptance, task 5.1 (2026-12-20)

Script: `scripts/live_5_1.py`; raw output: `live-5-1.json` (own temp data dir, key read in-process, redacted).
Real spend about $0.045 (five small calls under $0.001 plus one 300k-token call); cap was $0.10.

| Step | Result |
|---|---|
| a direct `openai/gpt-6-luna` | event: api `orchestrator`, model and preset `openai/gpt-6-luna`, 13 in / 5 out, 3800 nano-USD, `computed`, table 2026-12-20 |
| b `perplexity/auto` + custom routing | event: model `openai/gpt-6-luna`, preset `perplexity/auto`, 3700 nano-USD (matches the spec's figure) |
| c1 first call | prompt 7038, cache write 7035, 5 output, 882,175 nano-USD = 3x100 + 7035x125 + 5x500 |
| c2 repeat | prompt 7038, cache read 7035, 20 output (13 reasoning), 80,650 nano-USD = 3x100 + 7035x10 + 20x500 |
| d `anthropic/claude-opus-5-5` | 402 -> `forbidden`, event status `forbidden`, cost 0, source `none` |
| e 300,040-token call on luna | accepted by the API (long context works); the API wrote 300,037 tokens to cache automatically, so the cost is UNKNOWN (source `none`) by design: the page gives no cache-write rate above the threshold (spec "Unpriceable long-context cache write") |
| tier report on the live listing | tier 1 to 1, 48 callable, one unknown id (`openai/gpt-5`, on the listing but not on the page) |

Findings:
- Every call over the long-context threshold on a cache-writing model is recorded with unknown cost, because the API caches automatically. Token counts are kept. Kept as specified (never guess); worth knowing for routing-v2.
- Console Billing reconciliation is not done here (needs the owner's console login): compare the Console total for 2026-12-20 with the six computed events (sum of the first five calls, the 402 costing 0, = 970,325 nano-USD (`sum_cost_nano` in `live-5-1.json`), about $0.00097) plus the unpriced 300k call (~$0.04 at the base rate).
- `perplexity_usage` grouping under `orchestrator` is covered offline by `tests/test_usage_report.py`.
