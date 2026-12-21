# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed

- `request_json` takes two optional hooks, `on_response` and `status_categories`, both off by default, so every other call behaves as before; `computed_usage` takes an optional `price_table` date (default unchanged).
- Agent requests (`perplexity_ask`, `perplexity_chat`, `perplexity_research`) name the preset in the `effort` body field instead of the deprecated `preset`. Depth names and the `depth` argument are unchanged, and a response whose `effort` and `preset` are versioned (`fast@2026-10-16.0`) is read, stored and recorded as before. The documented preset table (`perplexity_models` `presets`) follows the documentation of 2026-10-29.
- `perplexity_decide` accepts eight model names: `pplx-decider-v1.1-27b` (still the default), `pplx-decider-v1-27b`, `pplx-decider-v1.2`, `pplx-decider-flash-v1.2`, the `latest` and flash `latest` aliases and their `perplexity/` forms. The flash models cost $0.01 per million input tokens against $0.02 for the others, and the price follows the name the request used. `PRICES_AS_OF` is 2026-10-29.
- The pricing guard parses a page that gained a second table under a heading (it reads the first table under each heading) and checks the Decisions notes against the price map of aliases.

### Added

- Dynamic routing: `PERPLEXITY_ROUTING=dynamic` now starts. A call to `perplexity_ask` or `perplexity_chat` send that names no `depth`, `tier` or `model` is classified by fixed offline rules (analysis vocabulary, length, question and numbered-item counts, lookup openings) and runs the `light` tier (preset `fast`), `standard` (`perplexity/sonar`, or `PERPLEXITY_MODEL`) or `complex` (preset `medium`); `PERPLEXITY_TIER_*` replace a tier's default; `high` and `xhigh` are never selected. An explicit selector wins, a chat follow-up never runs below its chat's last tier, and `search` false uses the standard tier's model. The `routing` result gains `reason`, `classifier` (`rules`) and `selected_by` `classifier`; `tier` is valid in `custom` and `dynamic` mode; `perplexity_models` reports the tiers (`ConfiguredModel` gains `preset` and its `id` and `known` can be null). No savings figure is claimed.

- `PERPLEXITY_CLASSIFIER=decisions` (dynamic mode only; default `rules`): the tier is picked by one Decisions API request per nameless call (the first 4000 characters of the prompt as a `choice` question), with one attempt inside a 3-second bound, a fallback to the rules on any failure or weak answer, and each request recorded as its own usage event under the calling tool. The `routing` result's `classifier` can now be `decisions`; `perplexity_models` names the classifier and the decider model. In testing the decider leaned toward `complex` on ordinary questions, which is why `rules` stays the default.

- A model matrix: `model_matrix.json` in the data directory holds every model's provider, prices, availability and the `reasoning.effort` levels the Agent API accepts for it, seeded from a packaged baseline of all 54 models (2026-10-17) so it is never empty, refreshed at start and every `PERPLEXITY_MATRIX_REFRESH` seconds (default 86400, 0 = at start only) by a background task of a serving process that never blocks or fails startup, and written atomically under a lock so several servers can share the directory. Models neither the file nor the baseline knows are probed once for their effort levels (`PERPLEXITY_MATRIX_PROBE`, `new` or `off`; one control request and six levels, at most 10 models and $0.25 per refresh, every request a usage event with tool `model_matrix` and no project). `perplexity_models` reports each model's `efforts` and a `matrix` object (origin, fetched_at, unprobed count). The `tools/list` response grew by about 1 KB (still under the 59779-byte test cap) and a full 54-model `perplexity_models` result by about 6.5 KB. Nothing routes by the matrix yet.

- Attachments: `perplexity_ask` and `perplexity_chat` `send` (and `perplexity-pro ask` and `chat` as `--attachments`, repeatable) take up to 10 images (PNG, JPEG, WEBP, GIF) or documents (PDF, DOC, DOCX, TXT, RTF), each a local path, an HTTPS URL or a `data:` URI with an optional `<media type>::` prefix. Limits: 20 MiB per file, 32 MiB per call, 1 MiB inline, 64 MiB of decoded bytes in flight in the process (a call that waits more than 30 seconds fails `rate_limited`), and per chat 30 documents and 50 MiB of documents. Audio and video are refused locally. A local path is opened without following a final symbolic link, must be a regular file, and is checked on its real path against `PERPLEXITY_ATTACH_ROOTS` (new; over HTTP local paths are refused unless it is set) and a built-in deny list (`~/.ssh`, `~/.aws`, `~/.gnupg`, `~/.config`, `~/.claude`, `~/.kube`, `~/.docker`, the data directory, `ecosystem*.cjs`, `.env` files, `.netrc`, `.npmrc`, `.pypirc`). A URL is passed to the API untouched; this server never fetches it. File bytes are never stored or logged; text that is stored or logged shows a URL as scheme and host only, and error text loses `data:` bodies and base64 runs. A chat stores one note line per turn (name, type, size, short digest); a chained follow-up keeps earlier files through the provider, and `replay` cannot resend them and says so. `perplexity_models` has an `inputs` string per model, the model matrix records and probes which input kinds each model accepts (counted against the same 10 models and $0.25 per refresh; a refusal is asked again after 24 hours, and the local gate reads an older refusal as unknown), a known refusing model is refused before any request, and an upstream 400 on an attachment carries a hint. `perplexity_help` gains the `attachments` topic. The `tools/list` response grew by 510 bytes (default server 58245, cap 59779). An older server sharing the data directory drops `inputs` from `model_matrix.json` on its next write. `perplexity_research` takes no attachments.

- The Orchestrator API (`/orchestrator/v1/chat/completions` and `/orchestrator/v1/models`), client side only: no MCP tool exposes it and `tools/list` is unchanged. `orchestrator.py` validates a request locally (`routing` needs `perplexity/auto`, 1 to 5 routes, names of 1 to 64 letters, digits, `_`, `-` or `.` other than `none`, descriptions up to 1000 bytes, 16384 bytes of routing), digests a response with its `x-perplexity-autoroute-*` headers, reports which listed models a usage tier can call, and `run_complete` makes one recorded call. A fifth usage family, `orchestrator`, is accepted by the recorder and read by `perplexity_usage`. The cost is computed from tokens at the SERVED model's rate from `ORCHESTRATOR_PRICES` (53 text models, dated 2026-12-20; the earlier documented prices keep 2026-10-29), is unknown (source `none`, token counts kept) whenever it cannot be priced, and a 402 is `forbidden` for this API only. In the live acceptance of 2026-12-20 a 300,040-token call on a model with a long-context range recorded an unknown cost because the API wrote the prompt to its cache automatically and the page gives no cache-write rate above the threshold. The `google/gemini-3.7-flash` and `google/gemini-3.8-flash` promotional rates expire 2026-12-31. Refresh the table with `tests/capture_orchestrator.py`.

## [2.0.0] - 2026-10-14

### Changed

- 2.0.0 is a Python package published to PyPI as `mcp-perplexity-pro` (`uvx mcp-perplexity-pro`, `uv tool install mcp-perplexity-pro`, `pipx install mcp-perplexity-pro`), with an MIT `LICENSE`, complete package metadata and a release workflow that publishes through Trusted Publishing. It provides two commands, `mcp-perplexity-pro` and `perplexity-pro`. The 1.x npm package is not updated.
- A call to `perplexity_ask` or `perplexity_chat` that names no `depth`, `tier` or `model` now uses `perplexity/sonar` with web search instead of the `fast` preset. In one pair of acceptance calls it cost $0.00336 against $0.00124 for `fast`; pass `depth: "fast"` or set `PERPLEXITY_MODEL` to change it. `search` false is now accepted on any model route and is refused only with a `depth`.
- **BREAKING** Rewrote the server in Python (FastMCP, SQLAlchemy 2.0 async with SQLite and Alembic, httpx2, pytest, ruff). Perplexity retired its Sonar endpoints (they return `403 chat_completions_not_available`), so the 1.x tools could no longer answer any query. The TypeScript source, npm packaging, Smithery and Docker files are removed.
- Eleven tools are available in this release (the tenth and eleventh, `perplexity_embed` and `perplexity_help`, are described below): the four Agent API tools below, `perplexity_search` (ranked web search results), `perplexity_decide` (calibrated answers to typed questions), `perplexity_embed` (a local vector store searched by meaning), plus `perplexity_models` (live model list with prices), `perplexity_projects` (list and confirmed delete) and `perplexity_usage` (spend report).
- Data is kept in one SQLite file under `~/.perplexity-pro/`. Nothing is imported from the old `.perplexity/` folders.
- Tool failures carry a stable `category` (eleven values) in structured content.
- The HTTP endpoint is still `http://localhost:8102/mcp`; it listens on 127.0.0.1 only and is stateless.
- `perplexity_projects` `delete` now keeps spend history: usage events are detached from the deleted project and stay reportable by its name, and the result reports them as `rows_retained` next to `rows_removed`. The confirmation message says so.

### Added

- `perplexity-pro`, a command line front end to the same tools: `ask`, `chat`, `research`, `jobs`, `search`, `decide`, `embed`, `models`, `projects`, `usage`, `help` and `serve`, with flags generated from the tool schemas, text or `--json` output, exit status 0, 1 (tool error or setup failure), 2 (usage error) or 130 (Ctrl-C), and normal `--help`; `help` prints the same help text as `perplexity_help` with command-line examples. It calls the tools in-process, so routing, validation, usage recording and errors are the MCP tool's. `mcp-perplexity-pro` is unchanged.
- `perplexity_help`: the server's own help as markdown, free and with no API call. `index` (a page under 1500 bytes that maps a need to a tool), `tool` (purpose, billed or async or destructive flags, cost, one example call, arguments read from the tool's schema, result keys and error fixes) and `topic` (`routing`, `costs`, `citations`, `errors`, `projects`). An `invalid_request` from a tool now ends with the help call that shows its arguments, and the MCP `instructions` name the help tool. The text lives in `help_text.py` so `perplexity-pro help` prints the same. `tools/list` no longer sends the `title` annotations pydantic writes on every schema node: with the eleventh tool included it measured 55512 bytes (live, 2026-10-13) against 59779 before this change.
- Routing modes for `perplexity_ask` and `perplexity_chat` send: `PERPLEXITY_ROUTING` `standard` (default: one model, `perplexity/sonar`, changeable with `PERPLEXITY_MODEL`) or `custom` (three tiers, `PERPLEXITY_TIER_LIGHT`, `PERPLEXITY_TIER_STANDARD` and `PERPLEXITY_TIER_COMPLEX`, picked with a new `tier` argument); `dynamic` is reserved and refused at startup until its classifier ships. The mode is only a default: an explicit `model` is always used as given, and a call naming two of `depth`, `tier` and `model` is refused with a message saying what to do. Every ask and chat result carries a `routing` object (`mode`, `tier`, `model`, `selected_by`), the MCP server `instructions` and the tool descriptions state the configuration, and `perplexity_models` has a `routing` section marking each configured id `known` or not. No migration.
- Result ids on sources: each `sources` entry now carries `ids`, every result id the API gave that URL (at most 64), so an answer marker `[N]` or `[web:N]` finds its source even when a long run returned the same page under several ids (the old digest kept only the first id and dropped the rest). The readable result shows them as `(ids 10, 71)`. In `answer_json`, citation markers that end a string value are removed (one warning gives the count); a value nested deeper than 100 levels is returned as null with a warning. Medium research is documented as $0.016 to $0.025 and 39 to about 90 s over four runs.
- A `usage_events` table (migration `0002`) that keeps one row per costed upstream call: tool, API, model, preset, status, latency, token counts, cost in integer nano-USD, where the cost came from (`reported`, `computed` or `none`) and the project name as written. Downgrading `0002` drops the table and its history.
- A best-effort usage recorder (`record_usage`) for the Agent, Search, Embeddings and Decisions tools to call after each upstream call. It never raises an error (a cancellation is re-raised after the write lands), stores one row per successful response, removes secrets before storing, and survives a rollback of the tool's own writes. `pricing.py` holds Perplexity's documented prices (dated 2026-10-09) for calls whose response carries no cost. The four Agent tools, `perplexity_search`, `perplexity_decide` and `perplexity_embed` record their usage.
- `perplexity_search`: ranked web search results as data (title, url, snippet, dates) from the Search API, with no model answer. Type `fast` (default, $0.001 per request) or `web` ($0.005); one query or up to five, which the API merges into one list that cannot be attributed to a query (the result says so); filters for domains, recency, publication and update dates, languages and country, validated locally because the API accepts some invalid input silently; `max_tokens` and `max_tokens_per_page` caps. The `people` type is not offered. The cost is computed from the documented prices, one unit per request, and recorded like the Agent tools' calls. No new setting and no migration.
- `perplexity_decide`: typed questions about a text, answered with calibrated probabilities from the Decisions API (`POST /v1/decisions`). The state is text or a JSON object or list (at most 200000 characters serialized, no images in this version); 1 to 32 questions per call, each `noul` (a yes probability), `choice` (the most probable option with every option's probability) or `score` (a probability-weighted position on an ordered rubric); model `pplx-decider-v1.1-27b` (default) or `pplx-decider-v1-27b`. The answers are model probabilities, not facts. The cost is computed from input tokens at the documented $0.02 per million (output is free; 20 nano-USD per input token), an unreadable token count is an unknown cost rather than zero, and each request is recorded like the Agent tools' calls (the response carries no request id, so identical calls each record an event). Everything is validated locally, so a bad call is refused before anything is sent or billed. No new setting and no migration.
- `perplexity_embed`: indexes saved chat messages, completed research reports or texts you pass as vectors in the local database and searches them by meaning, with the Embeddings API (`POST /v1/embeddings`). Four actions: `index`, `search`, `status` and `delete` (needs `confirm`). Models `pplx-embed-v1-0.6b` (default, $0.004 per million tokens) and `pplx-embed-v1-4b` ($0.03); `dimensions` a multiple of 8 (128 to 1024, or 2560 for the 4b model); `encoding` `int8` (default) or `binary`. `index` sends the chunk text to Perplexity (the configured key is replaced by `[redacted]` first), embeds only items with no stored vector for the chosen model, size and encoding, and is bounded and resumable: `limit` (default 256) and a `remaining` count to loop on, in batches of at most 64 inputs and 100000 characters, chunks of at most 4000 characters. `search` scores locally (cosine on `int8`, `1 - hamming / dimensions` on `binary`) and returns hits with the chunk text cut to 800 characters; vectors are never returned, and a search with nothing indexed makes no request. The API reports each request's cost, so the cost is recorded as `reported` (a computed fallback from the documented price applies when a response reports none) and each request is one usage event with no request id. No new setting.
- Migration `0005` creates `embedding_chunks`, a project-scoped table (a project holds at most 20000 chunks per model, size and encoding), with `ON DELETE CASCADE` to chat messages and research jobs too, so deleting a chat, a research job or a project removes its vectors. The upgrade of a `0004` database writes `backup-0004.db` first, and a downgrade drops the table and its vectors (`backup-0005.db` holds them).
- `numpy` is a new runtime dependency (floor 2.3.2), used only to score a search and imported lazily. `usage_from_embeddings_response`, the second usage parser (after the Agent one), reads the reported cost and joins the recorder's registry for the `embeddings` API.
- `costed.costed_call`: the one costed-call sequence (validate the project name, commit the project, timed call with no write unit, record), now shared by the Agent, Search, Decisions and Embeddings tools, and `costed.cost_fields`, shared by the search and decide tools.
- `perplexity_ask`: one synchronous, web-grounded question with its sources, a usage summary with an exact USD cost string and the measured latency. Depth `fast` (default), `low` or `medium`, or an explicit model; search filters (domains, recency, dates, country, result count), instructions, an output-token cap and structured output. Filters and dates are validated locally because the API accepts some invalid input silently.
- `perplexity_chat`: `send`, `list`, `read` and `delete` over a local chat history. A turn continues from the previous response id; `replay` resends the stored history when the provider cannot continue.
- `perplexity_research`: starts a background research run (`medium`, `high` or `xhigh`) and returns a job id at once. `high` and `xhigh` exist only here because they can cost dollars and take minutes. There is no spending cap.
- `perplexity_jobs`: `list` (with `refresh` to settle running jobs), `status`, `result` and `cancel` over the local job rows. A background run is recorded as spend when a call first sees it finish, once; a run nobody observes is never recorded.
- Three tables, project-scoped with `ON DELETE CASCADE`: `chats` and `chat_messages` (migration `0003`) and `research_jobs` (migration `0004`). Both migrations are reversible, and a downgrade drops the rows (the pre-migration backup, `backup-<rev>.db`, holds them). `perplexity_projects` `delete` reports `running_jobs`: deleting a project with unfinished research runs discards their rows, so their spend is never recorded while the provider keeps running them.
- Database writes run in a unit of work that survives cancellation: a unit that is cancelled mid-block (a client dropping a request) returns its database connection, because the rollback and close run as their own shielded task (FastMCP and anyio cancel with a level-triggered scope that would cut a bare cleanup short). The writes that follow a provider call that was accepted or billed are shielded too, so a client cancel cannot lose them: the usage recorder, the research submit's job row, the chat turn after a billed send, a billed embedding batch's chunk write, a job's observation update and `cancel_requested_at`.
- Setting `PERPLEXITY_AGENT_READ_TIMEOUT` (default 120 seconds): how long a synchronous Agent run (`perplexity_ask`, `perplexity_chat` send) may take.
- `perplexity_usage`: a read-only spend report with exact totals over every matching call plus one grouping (`tool`, `api`, `model`, `project` or `day`), filtered by project and UTC date range. Costs are exact decimal USD strings and a lower bound: `calls_cost_unknown` counts calls whose cost is not known.

## [1.3.1] - 2026-01-26

### Fixed

- **Async job polling**: Workaround for Perplexity API bug where GET endpoint returns stale `IN_PROGRESS` status while LIST endpoint shows correct `COMPLETED` status
- **Job list parsing**: Fixed `listAsyncJobs` to properly map `requests` → `jobs` from API response
- **API limit bug**: Changed LIST endpoint limit from 50 to 10 due to Perplexity API bug where higher limits return fewer results

## [1.3.0] - 2025-12-22

### Added

- `check_async_perplexity`: New `include_content` parameter (default: `false`) to control whether full response content is returned, saving context for large research reports
- `check_async_perplexity`: New `save_report` parameter (default: `true`) to automatically save completed research reports
- `check_async_perplexity`: New `project_name` parameter for specifying where to save reports
- `check_async_perplexity`: Returns `report_path` when job completes, showing where report was saved

### Changed

- `research_perplexity`: `save_report` now defaults to `true` (previously required explicit opt-in)
- Updated to MCP SDK 1.25.1 for improved compatibility
- Removed deprecated `sonar-reasoning` model references

### Fixed

- `research_perplexity` now properly returns results through HTTP transport (was returning empty)
- Deep research with `sonar-deep-research` model now uses async API with polling to handle long-running queries
- Storage tests no longer have race conditions when running in parallel
- Resolved all Dependabot security alerts

## [1.2.0] - 2025-09-16

### Added

- **Transport Mode Arguments**: New `--transport` argument for explicit deployment mode control
  - `--transport=stdio`: Force stdio transport mode
  - `--transport=http`: Force HTTP transport mode
  - `--transport=auto`: Auto-detect transport mode (default)
- **Unified NPX Usage**: Single `mcp-perplexity-pro` package works for all deployment modes
- **Auto-detection**: Intelligent stdio/HTTP mode detection based on environment
- **Enhanced Help**: Comprehensive help text with transport mode examples
- **Backward Compatibility**: Existing `mcp-perplexity-pro-stdio` binary still supported

### Changed

- **README.md**: Updated with new transport argument examples and usage patterns
- **Default Behavior**: Auto-detect mode is now default, choosing best transport for environment
- **Documentation**: Enhanced deployment examples showing transport mode usage

### Fixed

- **NPX Configuration**: Users can now use `npx mcp-perplexity-pro --transport=stdio` in MCP configs
- **Deployment Flexibility**: Single package name works across all transport modes

## [1.1.0] - 2025-01-29

### Added

- **stdio-npx deployment support**: New `mcp-perplexity-pro-stdio` binary for NPX-based deployments
- **stdio-docker deployment support**: Docker container with stdio transport via `Dockerfile.stdio`
- NPX deployment option with `npx mcp-perplexity-pro-stdio` command
- Docker stdio service in docker-compose.yml with profile support
- Comprehensive deployment documentation for both stdio-npx and stdio-docker
- Docker stdio entrypoint script with environment validation

### Changed

- Updated README.md with detailed deployment instructions for all transport options
- Enhanced package.json with stdio binary and Docker build scripts
- Improved Docker Compose configuration with multiple service profiles

## [1.0.0] - 2025-08-25

### Changed

- **BREAKING CHANGE**: Migrated from stdio to HTTP-only transport
- Unified launcher that works with both Claude Code and Claude Desktop
- Simplified configuration with automatic build detection

### Added

- Universal launcher (`src/launcher.ts`) with automatic build detection
- Shared server logic (`src/mcp-server.ts`) for code reuse
- NPM package structure with bin field for global installation
- HTTP transport configuration for both clients

### Removed

- stdio transport support (deprecated by Anthropic)
- Separate server implementations for different transports

### Fixed

- Alignment with Anthropic's direction away from stdio transport
- Simplified port management and configuration

## [0.1.0] - Previous Version

- Initial implementation with dual stdio/HTTP transport support
