# orchestrator-pricing-tiers Specification

## Purpose

TBD - created by archiving change orchestrator-api. Update Purpose after archive.

## Requirements

### Requirement: Dated Orchestrator price table
The server SHALL hold a dated table of the Orchestrator models: minimum usage tier, base per-token rates in integer nano-USD (input, output, cache read), the cache-write rate when known, and any long-context rates with threshold and boundary. The table SHALL carry its own date and source and leave an unstated rate absent.

#### Scenario: Table equals the recorded documentation page
- **WHEN** the table is compared with the recorded copy of the documentation page's model tables
- **THEN** the id sets are equal and every minimum tier, base rate, long-context threshold and long-context rate equals the page's

#### Scenario: Table equals the recorded listing
- **WHEN** the table is compared with the recorded `GET /orchestrator/v1/models` response captured the same day
- **THEN** every listed model whose id is in the page's text-model tables is in the table, and its base rates and its cache-write rate (or the absence of one) equal the response's `pricing` converted to nano-USD per token

#### Scenario: Cache write comes from the listing only
- **WHEN** a model is absent from the recorded listing (a model above the account's tier)
- **THEN** its cache-write rate is absent from the table

### Requirement: Price table scope
The table SHALL cover the models in the text-model tables of the documentation page, those served on `/chat/completions`, captured on the table's date and the same day as the recorded listing. The Image Models and Video Models tables (priced per image or per second) SHALL be excluded, and the table SHALL NOT contain `perplexity/auto`.

#### Scenario: Auto is not priced
- **WHEN** the table is searched for `perplexity/auto`
- **THEN** it is not there

#### Scenario: Image and video excluded
- **WHEN** the recorded page has Image Models and Video Models tables, and the recorded listing also holds those ids (with a `usd_per_1m_tokens` unit and possibly zero rates)
- **THEN** none of their ids is in the table, and the report names them as non-text models, never as callable text models and never as unknown

### Requirement: Cost from tokens
The server SHALL compute one call's cost as exact integer nano-USD from the served model's row: fresh input (`prompt_tokens` minus cache reads minus cache writes) at the input rate, cache reads and writes at their rates, and all `completion_tokens` (reasoning included) at the output rate.

#### Scenario: Plain call
- **WHEN** `openai/gpt-6-luna` serves 12 prompt and 5 completion tokens with no cache figures
- **THEN** the cost is 3700 nano-USD

#### Scenario: Cache write
- **WHEN** the recorded first call (2869 prompt, 5 completion, 2866 cache-write tokens) is priced for `openai/gpt-6-luna`
- **THEN** the cost is 3 tokens at 100, 2866 at 125 and 5 at 500, that is 361,050 nano-USD

#### Scenario: Cache read
- **WHEN** the recorded repeat call (2869 prompt, 5 completion, 2866 cached tokens) is priced for `openai/gpt-6-luna`
- **THEN** the cost is 3 tokens at 100, 2866 at 10 and 5 at 500, that is 31,460 nano-USD

#### Scenario: Reasoning tokens are not charged twice
- **WHEN** a call reports 100 completion tokens of which 80 are reasoning tokens
- **THEN** the output charge is for 100 tokens, not 180

### Requirement: Cache counts
A cache count the response omits SHALL be 0; a cache figure that is present but unreadable SHALL make the cost unknown.

#### Scenario: Omitted cache count
- **WHEN** a response has no cache figures
- **THEN** the cost is computed with cache counts of 0

#### Scenario: Unreadable cache figure
- **WHEN** `prompt_tokens_details` is a list on a response with 2869 prompt tokens
- **THEN** the cost is unknown and the token counts are still recorded

### Requirement: Long-context rates
A call whose `prompt_tokens` falls in a row's long-context range, as the page writes its boundary (`>272k`, `>100k` or `>=200k`), SHALL use that row's long-context rates throughout.

#### Scenario: Above the long-context threshold
- **WHEN** `openai/gpt-6.1-sol` serves 300,000 prompt and 1,000 completion tokens with no cache figures
- **THEN** the cost is 300,000 × 4000 + 1,000 × 15000 = 1,215,000,000 nano-USD (the documented rates above 272k), not the base rates

#### Scenario: Boundary
- **WHEN** a call has exactly 272,000 prompt tokens on an OpenAI model and exactly 200,000 on `xai/grok-4.7`
- **THEN** the first is charged at the base rates and the second at the long-context rates, because the page writes `<=272k`/`>272k` for OpenAI and `<200k`/`>=200k` for xAI

#### Scenario: Haiku boundary
- **WHEN** `anthropic/claude-haiku-5-5` serves exactly 100,000 and then 100,001 prompt tokens
- **THEN** the first is charged at the base rates and the second at the long-context rates (`<=100k`/`>100k`)

### Requirement: Unpriceable calls are unknown
The cost SHALL be unknown (never guessed, never a default rate) when the model has no row, `prompt_tokens` or `completion_tokens` is missing or not a valid count, a cache figure is present but unreadable, a positive cache count has no rate, the cache counts exceed `prompt_tokens`, or a call in the long-context range has a positive cache-write count (the page gives no such rate). The helper SHALL never raise.

#### Scenario: Unpriceable long-context cache write
- **WHEN** a call in the long-context range has a positive cache-write count
- **THEN** the cost is unknown and the token counts are still recorded

#### Scenario: Boundary token count with a cache write
- **WHEN** `xai/grok-4.7` serves exactly 200,000 prompt tokens with a positive cache-write count
- **THEN** the cost is unknown (the base cache-write rate is never mixed into a long-context call)

#### Scenario: Missing rate
- **WHEN** `perplexity/kimi-k3` (no cache-write rate) serves a call with a positive cache-write count
- **THEN** the cost is unknown, and with a zero cache-write count it is priced normally

#### Scenario: Unknown model
- **WHEN** the served model is not in the table
- **THEN** the cost is unknown

#### Scenario: Never raises
- **WHEN** the counts are booleans, negative, strings or above 10^12, or the model is not text
- **THEN** the helper returns unknown without raising

### Requirement: Minimum usage tier per model
The table SHALL record each model's minimum usage tier (`usage_tier`, to keep it apart from the routing tiers of `tier_light`, `tier_standard` and `tier_complex`) as the page's Usage tier column states it. No vendor-wide rule is assumed: the page's column is the only source.

#### Scenario: Tiers match the page
- **WHEN** the table is compared with the recorded documentation page
- **THEN** every model's minimum tier equals the page's tier column

### Requirement: Tier-aware listing report
A pure, network-free report over a listing (from the client's listing operation, `orchestrator-client`) and the table SHALL state the callable ids, the documented ids not callable, and the listed ids the table lacks, and SHALL include the implied tier range.

#### Scenario: New model
- **WHEN** the listing holds a text-model id that the page and the table both lack
- **THEN** it is reported as unknown to the table, and a call to it records an unknown cost

#### Scenario: Zero data retention is not implied
- **WHEN** the report names the callable ids
- **THEN** it states that the listing ignores zero data retention and organization model settings, so a listed model may still return 403

#### Scenario: Auto absent
- **WHEN** the recorded listing is read
- **THEN** `perplexity/auto` is not in it and the report does not list it as missing

### Requirement: Implied tier range
The lower bound SHALL be the highest minimum tier among listed known models. The upper bound SHALL be the lowest minimum tier above the lower bound among unlisted documented models, minus 1, and open upward when there is none. A documented model at or below the lower bound that is not listed SHALL be reported as `documented, not listed` and bound nothing.

#### Scenario: Recorded listing, tier 1 account
- **WHEN** the report is built from the recorded listing
- **THEN** the callable set is the listed ids that are in the table, the documented models above the account's tier are reported as not callable, every listed id is either in the table, a named non-text model or reported unknown (an id on neither list of the page, such as `openai/gpt-5` in the 2026-12-20 capture), and the tier is exactly 1

#### Scenario: Higher tier account
- **WHEN** the listing also holds the documented tier 2 models
- **THEN** the lower bound is 2 and there is no upper bound

#### Scenario: Retired or lagging model
- **WHEN** a documented tier 0 model is absent from a listing whose known models reach tier 1
- **THEN** it is reported as `documented, not listed`, the range stays 1 to 1 and is never impossible (upper below lower)

### Requirement: No tool exposes the report
No MCP tool SHALL expose the listing or the report.

#### Scenario: Tool surface
- **WHEN** the server lists its tools
- **THEN** none returns Orchestrator listing or tier data
