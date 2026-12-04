# AI Data Analyst (Agentic Text-to-SQL)

An LLM investigates a business database and answers questions with evidence, not
templates. Every number in an answer traces back to a SQL statement the model
wrote, which a code-enforced guard validated, which a real database engine
executed.

**The central principle:** the LLM is the analyst, the database is its evidence,
the SQL tools are its interface. There are no `get_monthly_revenue()` helpers.

![Workbench — dark theme](docs/screenshots/workbench-dark.png)

---

## Status

All eight implementation phases are complete and the full test suite passes.

| Check | Result |
| --- | --- |
| Test suite | **491 passed, 2 skipped** |
| The 2 skips | live PostgreSQL integration tests (need a running server) |
| Pipeline | plan → investigate → answer runs end-to-end |
| Interfaces | CLI, HTTP API, and a built-in web UI |

What the project contains: the full three-step pipeline, a deterministic mock
warehouse, a two-layer SQL safety boundary, an OpenAI-compatible LLM client with
typed failures and bounded retries, a structured-JSON fallback for models
without native tool calling, a PostgreSQL adapter, a FastAPI server, and a
self-contained web UI with dark and light themes.

---

## How it works

Three steps, fixed order, one agent each. Autonomy lives only inside
`investigate`, as a bounded tool loop; everything else is an ordered, testable
pipeline.

```text
plan         planner       question + schema        -> InvestigationPlan
investigate  investigator  + plan                   -> InvestigationReport (queries + findings)
answer       reporter      + report                 -> FinalAnswer (prose + evidence ids)
```

- **Planner** — turns the question into a validated investigation plan: metric
  definition, timeframe, checks, assumptions. The JSON is validated in code; a
  rejected payload gets exactly one repair turn.
- **Investigator** — a bounded tool loop over `execute_sql`,
  `inspect_schema`, and `get_query_error_details`. Findings must cite a query
  that actually returned rows.
- **Reporter** — writes the business answer, and every cited id and every number
  is checked against the evidence before the answer is accepted.

---

## Screenshots

| Workbench (dark) | Workbench (light) |
| --- | --- |
| ![Workbench dark](docs/screenshots/workbench-dark.png) | ![Workbench light](docs/screenshots/workbench-light.png) |

![Traces view](docs/screenshots/traces-dark.png)

The UI is plain ES modules + CSS — no framework, no build step.

- **Workbench** — a question composer with preset prompts, a live three-step
  progress stepper driven by real per-step events (status, duration and tokens
  as each step finishes), a prose answer with confidence, finding cards that
  cite SQL, and collapsible assumptions/limitations.
- **Evidence** — Plan, SQL Queries, and Checks tabs. SQL cards show the guarded
  statement, a bounded sample table, and an inline-SVG chart drawn from the real
  result columns when the shape is unambiguous.
- **Traces** — browse every run, search by task id, and inspect each step's
  model, tokens, duration, tools, and raw JSON.
- **Details** — self-hosted Inter, dark/light themes with persistence and OS
  preference, toast errors, loading skeletons, visible focus rings, and
  arrow-key navigation. Responsive down to 320 px.

---

## The mock dataset

Built deterministically from `MOCK_SEED`, `MOCK_MONTHS`, and `REFERENCE_DATE`.
Six related tables (`customers`, `products`, `orders`, `order_items`,
`payments`, `returns`), ~6,000 orders over 24 months, ending yesterday.

The data contains a story worth investigating, planted by construction:

- revenue falls in the most recent *complete* month, driven by an Electronics
  shortfall;
- Electronics revenue in the **North** region is exactly zero for that month;
- Fashion return rates spike in the same month;
- the current month is **partial**, so comparing it with a full month shows a
  fake collapse. The schema digest says so explicitly.

Because the shortfall is applied positionally (every Nth item) rather than
probabilistically, the story holds for every seed — a fixture that only works on
one seed is a fixture that breaks silently.

```powershell
python -m app.main --show-schema            # what the planner will receive
python -m app.main --inspect-table orders   # what the model can ask for
```

---

## SQL safety

Two independent layers, both in code. A prompt cannot grant either of them.

**1. The guard (`db/guard.py`)** parses the statement with sqlglot and fails
closed. Refused: multiple statements, anything that is not a query (writes, DDL,
`PRAGMA`, `ATTACH`, transactions, `COPY`, `MERGE`, `GRANT`, `SET`, `EXPLAIN`),
`SELECT ... INTO`, row-locking reads, data-modifying `WITH` clauses, oversized
input, and functions that touch files, the network, or the server
(`load_extension`, `readfile`, `pg_read_file`, `dblink`, `set_config`, `nextval`,
...).

The `WITH` case is why the guard walks the syntax tree instead of trusting the
statement type: sqlglot parses
`WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x` as a plain `Select`.

**2. The engine (`db/mock_source.py`)** denies writes, DDL, `PRAGMA`, `ATTACH`,
and explicit transactions through a SQLite authorizer installed after seeding. A
statement that somehow slipped past the guard still cannot change data — there is
a test that calls the executor directly with `DELETE FROM orders` and asserts the
engine refuses it.

Two more properties worth stating plainly:

- **The guard never rewrites SQL.** The statement that executes is the statement
  the model wrote, minus a trailing semicolon. Rendering the parsed tree back to
  text is lossy — sqlglot's SQLite generator drops CTE column lists, which turned
  a valid recursive query into an invalid one during development. The row cap is
  enforced when fetching (`MAX_ROWS + 1`, so truncation is detectable), and the
  statement timeout is a progress handler.
- **Errors are values, not exceptions.** `execute_sql` returns a short message
  plus an `error_id`; `get_query_error_details(error_id)` returns the driver
  message, the failing SQL, and the columns of every table it referenced, so a
  model can repair a query instead of guessing. A query that returns zero rows is
  a success, and says so.

---

## How a model call works

`--plan` runs only the first step, which makes it the cheapest way to see the
model boundary. It is the real first step of the workflow, not a demo — the same
`Step`, the same context builder, the same orchestrator, the same trace, and the
same artifact the investigator reads in the next step.

1. **Context is assembled, not accumulated.** The `plan` step declares two reads
   (`question`, `schema`), and `core/context.py` concatenates exactly those,
   truncated to `CONTEXT_BUDGET` if needed. The static instruction lives in the
   agent, never in the assembled text (X-06).
2. **The client sends one request.** Model, messages, `max_tokens`, optional
   `response_format={"type": "json_object"}`. Temperature is not sent: some
   providers reject anything but their default, and the planner's determinism
   comes from validation, not sampling.
3. **The reply is validated in code.** The JSON is parsed against the plan
   schema: dates must be real, `start <= end`, granularity is one of three values,
   at most `MAX_QUERIES` checks, ids are unique slugs, an unanswerable plan must
   name what is missing and list no checks. Every problem is collected, not just
   the first.
4. **One repair turn.** A rejected payload goes back to the model with the list of
   problems. A second failure ends the step with `plan_invalid` — a
   plausible-looking plan that silently violates the contract is worse than none.
5. **Failures are kinds, not strings.** `auth`, `rate_limit`, `timeout`,
   `connection`, `bad_request`, `not_found`, `server`, `empty_response` — each with
   a `retryable` flag. The client owns retries (`LLM_MAX_RETRIES`, default 3) and
   disables the SDK's, so attempts are countable and traceable. Waits use
   exponential backoff with equal jitter, honour `Retry-After` when the provider
   sends it, and stop at `LLM_RETRY_MAX_S` (default 60) in total.

What the planner is *not* allowed to decide: the workflow, the schema, the SQL, or
whether the answer is supported. It proposes an investigation; later steps execute
it and check the evidence.

---

## How the investigation works

A question runs two steps of one task: `plan`, then `investigate`. The second step
is a bounded tool loop over three tools and nothing else.

| Tool | What the model gets | Costs |
| --- | --- | --- |
| `execute_sql` | the guarded statement's rows, its `query_id`, typed failures | one query |
| `inspect_schema` | one table's columns, value domains, sample rows | nothing |
| `get_query_error_details` | driver message, failing SQL, columns of referenced tables | nothing |

The investigator is told which SQL dialect it is writing: the schema digest header
names it (`dialect: sqlite` or `dialect: postgres`) with one line of that dialect's
syntax, the `execute_sql` tool description names it, and the instruction says to use
only that engine's functions and casts. A model that would reach for another
engine's date function is corrected before its first statement, not after a failed
one.

The loop ends in one of three ways and the report says which (`stop_reason`): the
model stops calling tools (`model_finished`), it spends `MAX_TOOL_TURNS` turns
(`turn_budget`), or it exhausts a query budget (`query_budget`). The last two still
get one final turn *without* tools, so a cut-short investigation reports what it
has instead of nothing.

Budgets are enforced where the counter is, in `tools/registry.py`, not in a prompt:

- `MAX_QUERIES` (8) bounds statements that reached the database. A guard refusal
  never reaches it, so it is charged to the failure allowance instead.
- `MAX_QUERY_RETRIES` (2) bounds failures: one attempt plus that many retries.
  Without it a model can spend the whole query budget resending one broken
  statement, and the trace shows eight failures instead of a finding.

**Findings are checked, not trusted.** The model ends by returning one JSON object
of claims, each with `evidence_query_ids`. The parser accepts an id only if a query
with that id actually returned rows: a failed query, a refused query, and a query
that never ran are all rejected, and the rejection goes back once with every
problem listed. "No claim without evidence" is therefore a property of the code
path, not a sentence in a prompt.

The reporter applies the same discipline one level up: every number in the final
answer must appear in the evidence its cited queries support, so the answer cannot
invent a figure the investigation did not establish.

Every executed statement becomes a `QueryRecord` and stays in the result,
including failures and budget refusals. That record set is what the reporter
cites, what `--json` exposes, and what the CLI prints as the SQL trail. The JSONL
trace keeps one event per step (with the tool names called and the token counts);
the SQL itself lives in the artifact, because agents do not write traces by design.

---

## Governed metrics

`metrics/catalog.json` defines the metrics the analyst must reuse. Each entry has
an `id`, a `label`, the canonical `definition` (formula and filters), the `tables`
and `table.column` references it reads, aliases, an owner, and a version.

The planner receives a compact digest as the `metrics` context artifact and is
told to copy the matching definition verbatim into `metric_definition`, starting
with its id (e.g. `gross_revenue: SUM(order_items.line_total)...`), instead of
inventing a competing definition. That is what makes “revenue” mean the same thing
on every run. The investigator implements the definition in SQL; the guard still
vets every statement.

```powershell
python -m app.main --metrics                  # print + validate against the schema
python -m app.main --metrics --metrics-path other.json
```

A malformed catalog fails the run with `metrics_invalid:` rather than planning
without governance. The catalog is part of the answer-cache key, so editing a
metric invalidates cached answers. `METRICS_PATH` points at another catalog.

---

## Schema retrieval

A small schema is sent whole. Above `SCHEMA_TOP_K` tables (default 12), the
planner receives only the tables a question can plausibly touch; every other
table is still named in the digest, so `inspect_schema(table)` can reach it.

Selection is deterministic and auditable:

1. score each table by token overlap between the question and its table and
   column names (plural-tolerant);
2. always include the tables the governed metrics read, even past the limit;
3. add one foreign-key hop so the selected tables stay joinable;
4. fill the remaining slots by score, then name the omissions in the digest.

`SCHEMA_TOP_K=0` disables retrieval and sends every table. `--show-schema`
without a question prints the full schema; with a question it prints exactly what
the planner would receive:

```powershell
python -m app.main --show-schema "Which product category has the highest return rate?"
```

Retrieval changes the prompt size, not the set of reachable data: the investigator
can inspect any named table, and governed-metric tables are never dropped.

---

## Clarification loop

A question that is genuinely ambiguous — no measure, no period, or several
readings that change the answer — stops after `plan` instead of guessing. The
planner sets `clarification` to one short question, lists the competing readings
in `ambiguities`, and leaves `checks` empty. The run ends with
`status="needs_clarification"`; no SQL runs.

The user's answer is appended to the original question and the workflow re-runs:

```text
question:      "Show me the numbers."
clarification: "Gross revenue, last 12 months"
planner sees:  "Show me the numbers.\n\nClarification: Gross revenue, last 12 months"
```

```powershell
python -m app.main "Show me the numbers."                     # prints the question
python -m app.main --clarify "Gross revenue, last 12 months" "Show me the numbers."
```

A clarification is not a failure: the CLI prints the plan and the question and
exits `0`; the HTTP API returns `status: "needs_clarification"` with a `plan` and
no `answer`. In the UI the question replaces the empty state, the stepper shows
Plan done with Execute/Answer waiting, and **Continue** resubmits with the answer.
When one reading is clearly dominant the planner proceeds and records an
assumption rather than interrupting the user.

---

## Follow-up conversation

A run answers one question; a conversation is a thread of runs. The server returns
a `conversation_id`; the client sends it back with the next question. The planner
then receives a compact `history` artifact: the prior question, the metric and
timeframe it resolved to, the answer headline, its confidence, and the top finding
claims — never the full prior evidence.

```text
Turn 1: "How many orders were placed in November 2026?"
Turn 2: "And in October?"        -> same metric, October 2026
```

Ids are validated before they become file names, and a thread lives under
`traces/conversations/<id>.json`. The most recent six turns (bounded to 1,800
characters) reach the planner; a first turn has no history artifact. The answer
cache key includes the history, so the same question in two different threads is
not one cache entry. Only the planner reads the history: the reporter still checks
every number against the current investigation, so a prior turn's figure cannot
leak into the new answer.

```powershell
python -m app.main --conversation demo "How many orders in November 2026?"
python -m app.main --conversation demo "And in October?"
```

The UI shows the thread under the composer after the first answer. Only the latest
answer is on screen; click any earlier question in the thread to bring that turn's
answer back into the panel. The answer, the SQL tab, **View trace**, and the
Markdown/PDF exports all follow the turn that is shown. **New conversation** starts
a fresh thread.

Threads are stored server-side: `GET /conversations` lists them and
`GET /conversations/{id}` returns the turns, which is how the UI restores the most
recent conversation on reload. A stored turn keeps the question, metric, timeframe,
headline, prose, confidence, and finding claims; the full investigation stays in
the trace, reachable from the turn with **View trace**.

---

## Calibrated confidence

Confidence is not a field the model fills in; it is computed from the run after
the investigation, in `core/confidence.py`. The reporter is told to omit it, and
any value the model still supplies is ignored. The same evidence always yields the
same score, and every point is explained.

The score starts at 45 and moves with signals a reader can audit:

| Signal | Effect |
| --- | --- |
| each finding, up to three | +8 |
| each successful query, up to three | +3 |
| investigator stopped with `model_finished` | +15 |
| findings cover every planned check | +5 |
| each failed query attempt | −5 (max −15) |
| each truncated result | −3 (max −6) |
| stop reason `turn_budget` / `query_budget` / `token_budget` | −10 / −12 / −14 |

The score is clamped to 0–100, then bucketed: `high` ≥ 80, `medium` ≥ 45, `low`
otherwise. Hard ceilings keep three conditions out of `high`: an unanswerable plan
and a run with no findings are capped at 20, a run that hit a budget (or stopped
for another reason) at 79, and a run with no successful query at 25.

The answer carries `confidence`, `confidence_score`, and `confidence_reasons`. The
UI badge shows the level and the score (`High · 98`) and its tooltip lists the
reasons; the trace artifact shows the score too. The live eval groups cases by
computed level and prints the pass rate and mean score per level, so a level that
stops predicting correctness is visible.

---

## Answer cache

Identical questions against an unchanged database and model reuse a finished run.
The key hashes the normalised question, the schema digest, the model, the
selected steps, and a data anchor (the mock seed/months/reference date, or a hash
of the DSN for Postgres). Entries live under `traces/cache/` and expire after
`ANSWER_CACHE_TTL_S` (default 3600); set `ANSWER_CACHE=0` to disable the cache.
Prompts are code, so bump `_CACHE_VERSION` in `core/cache.py` when they change.

A hit replays the stored step events and returns the original artifacts without
calling the model; the API marks the response `"cached": true` and the UI shows a
**Cached** badge next to the run. Failed runs are never cached, and a Postgres
answer is only as fresh as the TTL allows.

---

## HTTP API and web UI

A FastAPI server exposes the pipeline over HTTP (default `127.0.0.1:8000`,
Swagger UI at `/docs`):

| Method | Path | Body | Returns |
| --- | --- | --- | --- |
| `GET` | `/health` | — | `{"status": "ok", "version": "0.1.0"}` |
| `POST` | `/answer` | `{"question": "...", "run_id": "...", "clarification": "...", "conversation_id": "..."}` | plan + investigation + prose answer, or `status: "needs_clarification"` |
| `POST` | `/plan` | `{"question": "...", "clarification": "...", "conversation_id": "..."}` | validated `InvestigationPlan` only |
| `POST` | `/investigate` | `{"question": "...", "clarification": "...", "conversation_id": "..."}` | `InvestigationReport` (queries + findings) |
| `POST` | `/answer/stream` | `{"question": "...", "run_id": "...", "clarification": "...", "conversation_id": "..."}` | SSE: one `progress` event per finished step, then the answer |
| `POST` | `/runs/{run_id}/cancel` | — | ask an in-flight run to stop at its next safe boundary |
| `GET` | `/traces` | — | list of stored runs (newest first) |
| `GET` | `/traces/{task_id}` | — | the step events for one run |
| `GET` | `/conversations` | — | stored conversations (newest first) |
| `GET` | `/conversations/{conversation_id}` | — | the turns of one conversation |
| `GET` | `/ui/` | — | the web application |
| `GET` | `/` | — | redirect to `/ui/` |

```powershell
python -m app.main --serve --host 127.0.0.1 --port 8000
# then open http://127.0.0.1:8000/ui/
```

Blocking LLM calls run via `asyncio.to_thread`, so the event loop stays
responsive. The UI talks to the same endpoints; the server sends `Cache-Control:
no-cache` for UI assets so a changed module is always re-fetched.

Cancellation is cooperative. A client may send a `run_id` with a question; the
**Stop** button in the UI calls `/runs/{run_id}/cancel`, and a dropped SSE
connection cancels the same token. The worker checks it before and after each
model call, so it stops without leaving a blocking call orphaned. Independently,
`WALL_CLOCK_S` (default 600) bounds every run — CLI included — between steps and
around each model call, returning a `wall_clock:` error instead of running on.

---

## Export

The UI exports what is on screen, with no third-party libraries:

| From | Format |
| --- | --- |
| Answer footer | **Markdown** (`.md`): headline, prose, confidence and its reasons, findings with numbers and sources, plan, SQL, assumptions, limitations |
| Answer footer | **PDF**: opens a print-styled page; save it with **Print / Save as PDF** |
| SQL query card | **CSV**: that query's sampled result rows |
| Evidence chart | **Bar / Line**: switch the chart type (the data's implied type is the default) |
| Evidence chart | **PNG**: the inline SVG rasterized on a canvas at 2× |

Exports are built from the same payload the panels render, so what is exported is
what was shown. The PDF is a print view rather than a generated file, which keeps
the build free of a PDF library while still producing a real PDF through the
browser.

A chart is drawn only when both hold, so the SQL tab never shows a chart that does
not mean what it looks like:

- the query is **cited by the answer** (an intermediate query can be chartable and
  still unrelated to the question), and
- the shape is unambiguous: exactly one numeric column, one varying label column
  whose values are unique, and at least two rows. A `period | region | value`
  result varies in two places and stays a table.

Bars scale to the largest value on the chart, so small-magnitude series (rates,
shares) stay readable, and values use adaptive precision (`0.0645`, not `0.06`).
Bars sort by value; a temporal series keeps its order and sorts ascending.

---

## Live evaluation

The golden tests use a scripted model; they prove the pipeline is consistent, not
that a real model answers correctly. The live harness runs `evals/dataset.json`
against the configured model:

```powershell
python -m app.main --eval                 # full dataset
python -m app.main --eval --eval-limit 2  # the first two cases
python -m app.main --eval --eval-repeat 2 # each case twice, to spot flakiness
python -m app.main --eval --json > eval.json
```

Each case pins a mock fixture (seed, months, reference date) so the data does not
move with the calendar, and the answer cache is disabled so every case is a real
run. Checks are deterministic — expected numbers within a tolerance, required
entities, findings, and answerability — never an LLM judge. The report gives pass
rate, tokens, and latency, plus a calibration table (pass rate and mean score per
computed confidence level), and the process exits `9` when a case fails, so it can
gate CI.

---

## Setup

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev,server]"
Copy-Item .env.example .env    # then fill LLM_API_KEY / LLM_MODEL
```

Requires Python 3.12+. PostgreSQL is optional: the default `DATABASE_BACKEND=mock`
needs no server.

---

## Commands

```powershell
# Validate configuration and print the plan. No model call, no credentials needed.
python -m app.main --dry-run "Why did our revenue drop this month?"

# Same, machine-readable.
python -m app.main --dry-run --json "Why did our revenue drop this month?"

# One real model call: question + schema in, validated plan out.
python -m app.main --plan "Why did our revenue drop this month?"
python -m app.main --plan --json "Why did our revenue drop this month?"

# The real thing: plan, then investigate the warehouse with SQL.
python -m app.main "Why did our revenue drop this month?"
python -m app.main --json "Why did our revenue drop this month?"

# Answer a clarifying question from a previous run, then continue.
python -m app.main --clarify "Gross revenue, last 12 months" "Show me the numbers."

# Plan + investigate, without the final answer prose.
python -m app.main --investigate "Which region is underperforming?"

# Live evaluation: real model, deterministic checks (exit 9 on failure).
python -m app.main --eval
python -m app.main --eval --eval-limit 2 --eval-repeat 2

# Inspect the governed metrics catalog (validated against the schema).
python -m app.main --metrics

# Inspect the mock warehouse.
python -m app.main --show-schema
python -m app.main --inspect-table orders

# Preview the schema retrieval a question would get (honours SCHEMA_TOP_K).
python -m app.main --show-schema "Which product category has the highest return rate?"

# Run one statement exactly as the agent will: guarded, capped, timed.
python -m app.main --query "SELECT COUNT(*) AS n FROM orders"
# On failure, also print get_query_error_details output.
python -m app.main --query "SELECT revenu FROM orders" --explain

# Serve the API and UI.
python -m app.main --serve --host 127.0.0.1 --port 8000

# Override the trace directory for one run.
python -m app.main --dry-run --trace-dir .\traces\demo "Question here"

# Tests.
python -m pytest
```

Exit codes: `0` ok, `2` usage, `3` configuration, `4` plan invalid,
`5` backend requested but not available in this build, `6` SQL refused by the
guard, `7` SQL failed in the database, `8` an agent or model call failed. On `8`
the CLI still prints the SQL that ran before the failure.

---

## Layout

```text
app/main.py             CLI: argv, .env loading, Settings, dispatch, exit codes
app/render.py           terminal rendering (plain text, no markup dialects)
app/web.py              FastAPI transport: /answer, /plan, /investigate, /traces, /ui
app/trace_utils.py      trace listing and reading for the API
app/ui/                 the web app (ES modules + CSS, no build step)
  index.html            shell, icon sprite, theme boot
  index.js              page wiring, run flow, theme, toasts
  api/client.js         fetch wrapper for the API
  components/           atoms, molecules, organisms, pages
  hooks/                view / query / progress / theme state
  styles/               tokens, layout, shell, component CSS
  utils/                dom, toast, inline-SVG charts
wire.py                 composition root: database, model client, agent map
core/types.py           all contracts + JSON serialization
core/cache.py           the answer cache: keying, TTL, atomic entries
core/confidence.py      confidence computed from the evidence, not chosen
core/conversation.py    multi-turn threads: validation, history digest, store
core/control.py         cooperative cancellation and the wall-clock deadline
core/metrics.py         governed metrics: load, validate, planner digest
core/config.py          Settings: one validated object per process
core/context.py         build_context(step, artifacts, budget) with truncation
core/orchestrator.py    the step loop: validate, dispatch, budget, trace, state
core/trace.py           append-only JSONL, one file per task, redacted
db/base.py              adapter shapes + the Database protocol + error journal
db/seed.py              deterministic dataset generation and DDL
db/mock_source.py       SQLite build, introspection, engine-level read-only lock
db/postgres_source.py   PostgreSQL adapter (opt-in via DATABASE_BACKEND=postgres)
db/guard.py             SQL validation: proof that one statement is read-only
db/factory.py           backend selection
tools/schema.py         schema digest + inspect_schema tool
tools/retrieval.py      schema retrieval: rank tables, pin metrics, expand joins
tools/sql.py            execute_sql + get_query_error_details + rendering
tools/registry.py       tool dispatch: specs, arguments, budgets, evidence records
agents/replies.py       reading a JSON reply + the wording of the one repair turn
agents/planner.py       question -> validated InvestigationPlan, one repair turn
agents/investigator.py  bounded tool loop -> InvestigationReport, claims cite queries
agents/reporter.py      report -> final answer, citations and numbers checked
llm/base.py             request/response shapes, typed failures, the client protocol
llm/openai_client.py    the only provider-specific file: chat completions + retries
llm/gated.py            cancels a run at the next model-call boundary
llm/structured_client.py  adapts tool requests for models without tool calling
metrics/catalog.json    canonical metric definitions the planner must reuse
evals/                  live evaluation: dataset, runner, deterministic checks
tests/                  unit tests, bypass corpus, story assertions, import guard
docs/screenshots/       UI screenshots used by this README
```

---

## Design rules in force

- An agent is a plain function. No base class, no registry, no framework.
- Routing is a dict lookup on `Step.agent`. The agent is never parsed from prose.
- Failures are typed values: `ToolError` for recoverable tool failures,
  `AgentResult(status="error")` for agent failures. Error text is never a
  deliverable.
- Context is built from declared reads only and truncated deterministically; the
  trace records the truncation.
- Configuration is read once, in one place, and validated with every problem
  reported in a single message.
- SQL validation is code, not a prompt instruction, with the database engine's own
  read-only mode underneath it.
- No business logic in tools. No predefined analysis methods. Ever.
- One module knows concrete implementations (`wire.py`). Everything else depends
  on contracts or protocols, and a test enforces the import graph.

See `DECISIONS.md` for the decisions behind these and the escapes from the default
methodology.

---

## Trace format

One JSON object per line, one file per task, at `traces/<task_id>.jsonl`:

```json
{"agent": "planner", "duration_ms": 4120, "error": null, "model": "...", "outcome": "ok", "step_id": "plan", "task_id": "tsk_...", "tokens_in": 0, "tokens_out": 0, "tool_calls": [], "artifact": {"metric_definition": "...", "checks": [...]}}
```

Each line also carries the step's **artifact** — the plan, the investigation
report (every query with its SQL, status, and error, plus the findings), or the
final answer. Artifacts are size-bounded per string and redacted like the rest
of the line, so a run can be audited and replayed after the fact without the
live process. The UI's Traces view summarises the artifact per step and highlights
any failed query with its error and SQL.

Secrets (API key, DSN password) are redacted before writing. The Traces view in
the UI reads these files; runtime traces are git-ignored.