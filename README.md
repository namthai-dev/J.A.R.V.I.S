# J.A.R.V.I.S

A personal AI assistant that gathers data from the web and turns it into
usable knowledge — using fast, configured API crawlers when a source has an
API, and an autonomous browser agent when it does not.

## Goal

J.A.R.V.I.S should be able to:

1. **Collect data on a schedule or on demand** from sources declared in YAML.
2. **Use the cheapest reliable path per source**:
   - **API mode** — hitting a documented HTTP API with declarative
     request/response mapping.
   - **Browser agent mode** — when a site has no usable API, an LLM-driven
     browser bot opens a real browser, navigates the site, and extracts
     structured records according to a goal and output schema.
   - **Auto mode** — try the API path first, fall back to the browser agent
     when the API is unavailable or fails.
3. **Normalize and store** extracted records consistently (deduplication,
   timestamps, source provenance).
4. **Surface results** to the user through a conversational assistant
   (starting as a CLI, voice/chat later).
5. **Improve itself in a loop** — an LLM "brain" checks the whole system
   every 15 minutes and whenever a worker finishes a crawl, and can
   analyze logs/results, trigger or update workers, add/remove sources and
   API/data URLs to keep everything working.

### Success looks like

- Adding a new data source requires editing one YAML file — no new Python
  code for well-behaved APIs.
- A source with no API can still be crawled by describing the goal in YAML
  and letting the browser agent figure out the navigation.
- Workers run reliably on schedule, retry transient failures, and log what
  they did in a way that is easy to debug.
- Every stored record can be traced back to its source config and run.

### Non-goals (for now)

- Circumventing authentication, paywalls, CAPTCHAs, or sites' terms of
  service. Browser agents respect `robots.txt`, rate limits, and
  configured domain allowlists.
- Rebuilding a full general-purpose agent platform; scope is data
  acquisition and assistant access to that data.
- A polished end-user UI in the initial milestones.

## Architecture

```
              config/sources/*.yml  (YAML, validated by Pydantic)
                         │  read / write (brain edits + snapshots)
        ┌────────────────┴─────────────────────┐
        ▼                                      ▼
┌──────────────────┐   control IPC   ┌─────────────────────────┐
│ Brain process    │◄───────────────►│ Supervisor process      │
│ `jarvis brain`   │ (Unix socket)   │ `jarvis supervisor`     │
│ OpenAI SDK →     │◄── run events ──│ spawn / restart / stop  │
│ opencode.ai      │                 │ scale worker processes  │
│ free models (auto)                └───────────┬─────────────┘
│ every 15 min OR  │                             │ independent OS
│ on worker done   │                             │ processes
└──────────────────┘               ┌─────────────┼─────────────┐
                                   ▼             ▼             ▼
                            ┌───────────┐ ┌───────────┐ ┌───────────┐
                            │ Worker    │ │ Worker    │ │ Worker    │
                            │ process   │ │ process   │ │ process   │
                            │ source A  │ │ source A  │ │ source B  │
                            │ (api)     │ │ (replica) │ │ (browser) │
                            └─────┬─────┘ └─────┬─────┘ └─────┬─────┘
                                  └─────────────┼─────────────┘
                                                ▼
                              Normalize → dedupe → filesystem store
                                                │
                                                ▼
                              Assistant interface (CLI → chat/voice)
```

Each configured source is a single YAML document describing *what* to
collect and *how* to reach it. The **brain** and **workers** run as
independent OS processes:

- **Brain process** (`jarvis brain`) runs the autonomous LLM loop, edits
  source YAML, and controls processes through the supervisor.
- **Supervisor process** (`jarvis supervisor`) owns worker process
  lifecycle — spawn, restart, stop, and scale — and exposes a local Unix
  socket for the brain. Workers survive brain restarts.
- **Worker processes** (`jarvis worker --source <id> --instance <n>`) each
  run one independent crawl worker: their own memory, scheduler, and
  crawler (API via httpx, or browser agent via Playwright). A crash or
  browser hang only takes down that one process.

The LLM "brain" also acts as the browser agent, driven through the same
OpenAI-compatible client.

## Tech stack

| Layer | Choice | Why |
|---|---|---|
| Language / runtime | **Python 3.15**, project-local `.venv` | Requested baseline; modern asyncio and typing. |
| Config / validation | **YAML** + **Pydantic v2** (`pydantic-settings`) | Human-editable source configs with strict schema validation and clear errors. |
| LLM brain | **openai** Python SDK against the OpenAI-compatible endpoint `https://opencode.ai/inference/go/openai/v1`; by default discovers free models (chat-completions and Responses API) from the endpoint's `/models` catalog, ranks them (tool support, non-training, stability, availability, capabilities, recency, context), and falls back across the ranked free models (`OPENCODE_API_KEY`) | One brain powers browser navigation and autonomous system control; standard SDK with no vendor lock-in. |
| HTTP client | **httpx** (async) + **tenacity** | Fast async requests, connection pooling, declarative retries/backoff. |
| Browser automation | **Playwright** (async) | Reliable cross-browser automation with good async support. |
| Browser agent | Playwright action tools driven by the brain's tool-calling loop | Turns a YAML goal into navigation/extraction actions. |
| Process isolation | Independent OS processes for brain, supervisor, and each worker; **asyncio subprocess** + **Unix domain socket** IPC; per-worker **APScheduler** | Fault isolation, live restart/reload, and scaling by spawning more worker processes; no shared memory or distributed queue needed yet. |
| Storage | **Filesystem** — normalized records as JSONL under `data/records/<source_id>/`, raw captures under `data/raw/`, run logs under `data/runs/` | No database to operate yet; easy to inspect, diff, and back up. Accessed through a small store interface so SQL can be added later. |
| Structured extraction | JSON Schema for browser output, JSONPath for API responses | Declarative schemas validate agent output and map responses without bespoke code. |
| Logging / config | **structlog** | Structured, queryable worker logs with run and source context. |
| Testing / tooling | **pytest**, **pytest-asyncio**, **respx**, **ruff**, **mypy** | Standard, fast Python quality tooling. |

## The brain

All LLM calls go through the OpenAI-compatible Python SDK configured from
environment variables (`config/jarvis.yml` holds the base URL; by default
`model: auto` discovers and ranks free models from the OpenCode Go `/models`
endpoint, falling back to the next free model when one fails):

```python
import os
from openai import OpenAI

client = OpenAI(
    base_url="https://opencode.ai/inference/go/openai/v1",
    api_key=os.environ["OPENCODE_API_KEY"],  # oc_sk_…
)

response = client.chat.completions.create(
    model="auto",  # or an explicit model ID override
    messages=[{"role": "user", "content": "Say hi"}],
)
```

```yaml
# config/jarvis.yml
brain:
  base_url: https://opencode.ai/inference/go/openai/v1
  model: auto                  # auto-select best free model / or explicit ID
  api_key_env: OPENCODE_API_KEY
  check_interval_minutes: 15   # periodic full status check
  on_worker_complete: true     # wake brain when any crawl finishes
  max_chain_depth: 5           # guard against runaway trigger loops
  cooldown_seconds: 30

workers:
  default_instances: 1         # processes per source at startup
  max_instances_per_source: 4  # cap for brain-requested scaling
  autostart: true
```

### Control loop

The brain is an autonomous loop with two triggers:

1. **Timer** — every 15 minutes it wakes up and checks the whole system:
   running worker processes, enabled sources, last run status, failures,
   data freshness, and recent logs.
2. **Worker completion event** — whenever any worker process finishes a
   crawl run (success or failure), it reports the run ID, result summary,
   and log location to the brain.

Every wake-up runs the same cycle:

1. **Observe** — list processes/sources, read run status, logs, and output
   records.
2. **Analyze** — detect failures, empty results, schema drift, stale
   config, broken selectors, or missing data sources.
3. **Act** — use control tools to repair or extend the system.
4. **Record** — log the reasoning and every action taken under
   `data/runs/`.

Because triggering a worker produces a completion event that wakes the
brain again, the loop is self-driving. The chain depth limit and cooldown
prevent runaway trigger loops.

### Control tools

The brain has full permission to manage the system through tools:

- **Inspect** — `list_workers()`, `list_processes()`,
  `get_run_status(run_id)`, `read_run_logs(run_id)`,
  `read_records(source_id)`, `read_source_config(source_id)`,
  `read_settings()`.
- **Run** — `trigger_worker(source_id)`, `trigger_run(source_id, instance)`.
- **Process lifecycle** — `spawn_worker(source_id, instances=1)`,
  `restart_worker(source_id)`, `scale_workers(source_id, count)`,
  `stop_worker(source_id)` — all executed by the supervisor process.
- **Manage workers & sources** — `add_worker(yaml)`,
  `update_worker(source_id, patch)`, `remove_worker(source_id)`. Brain
  edits the YAML file (validated + snapshotted), then tells the supervisor
  to restart affected workers or spawn more. This covers adding API
  endpoints and data URLs, changing schedules, extraction mappings, output
  schemas, browser goals, modes, and desired instance counts.
- **Configure** — `update_settings(patch)` for global settings such as the
  check interval.

Operational safeguards (not permission gates — the brain is autonomous):

- Every config mutation is validated against the Pydantic schemas before
  writing; an invalid config is rejected and the errors are returned to
  the brain.
- Previous config versions are snapshotted under `config/.history/` for
  rollback.
- Secrets remain env-var references (`*_env` fields) and are never written
  into YAML.
- Every brain action is audit-logged with its reasoning and run lineage.
- Browser guardrails from the source config (`allowed_domains`,
  `max_steps`, `respect_robots_txt`) are always enforced by the runtime.

## Data source configuration (planned)

Source configs live in `config/sources/*.yml`. Secrets are referenced from
environment variables, never stored in YAML.

### API mode

```yaml
id: example_news
name: Example News API
enabled: true
schedule: "0 */6 * * *"        # cron expression
mode: api

api:
  base_url: https://api.example.com/v1
  endpoints:
    - name: articles
      method: GET
      path: /articles
      params:
        limit: 50
      auth:
        type: bearer
        token_env: EXAMPLE_API_TOKEN
      extract:
        records_path: "$.data.items"
        fields:
          title: "$.title"
          url: "$.url"
          published_at: "$.publishedAt"
```

### Browser agent mode

```yaml
id: legacy_portal
name: Legacy Portal (no API)
enabled: true
schedule: "0 8 * * *"
mode: browser

browser:
  start_url: https://portal.example.com/reports
  goal: >
    Open the latest monthly report and extract every row of the table
    (date, title, status, url).
  # Optional: enables the browser_search(query) tool for a site's own search page.
  # search_url: https://portal.example.com/search?q={query}
  credentials_env:
    username: PORTAL_USERNAME
    password: PORTAL_PASSWORD
  output_schema:
    type: array
    items:
      type: object
      properties:
        date: { type: string }
        title: { type: string }
        status: { type: string }
        url: { type: string }
      required: [date, title, url]
  guardrails:
    allowed_domains: [portal.example.com]
    max_steps: 30
    respect_robots_txt: true
```

When `search_url` is set, the agent can call `browser_search(query)` to open the
configured search page (URL-encoded `{query}`), read the ranked result links and
snapshot, and follow relevant links. The search page host is added to the allowed
domains automatically; use `allowed_domains: ["*"]` to let the agent follow search
results on any public http(s) domain. `robots.txt`, `max_steps`, and rate limits
are still enforced. Public search engines that disallow `/search` in robots.txt
should not be used; configure the source's own search page instead.

### Auto mode

Set `mode: auto` with both `api:` and `browser:` sections. The worker
attempts the API path first and falls back to the browser agent if the API
is unreachable, returns errors, or produces zero records — so the fallback
is observable in run logs.

## Proposed project layout

```
.
├── config/
│   ├── jarvis.yml        # global settings (brain base_url, default model)
│   ├── .history/         # snapshots of previous source config versions
│   └── sources/          # YAML data-source definitions
├── data/                 # runtime output (gitignored)
│   ├── records/          # normalized JSONL records per source
│   ├── raw/              # raw API/browser captures
│   ├── runs/             # run logs + brain action audit trail
│   └── ipc/              # Unix sockets + process state for brain/supervisor
├── src/jarvis/
│   ├── config/           # Pydantic schemas + YAML loader
│   ├── brain/            # OpenAI-compatible client + control tools
│   ├── supervisor.py     # worker process lifecycle + control socket
│   ├── worker.py         # worker process entrypoint (scheduler + runtime)
│   ├── crawlers/
│   │   ├── api.py        # declarative HTTP crawler
│   │   └── browser.py    # Playwright browser agent
│   ├── pipeline/         # normalization, dedupe, filesystem store
│   └── assistant/        # conversational interface
├── tests/
├── .venv/                # local environment (gitignored)
├── .gitignore
└── README.md
```

## Getting started

Requires **Python 3.15** (`.venv` is created with `python3.15`).

```bash
python3.15 -m venv .venv
source .venv/bin/activate
python -m pip install -U pip
pip install -e ".[dev]"
python -m playwright install chromium   # only needed for browser agent mode
export OPENCODE_API_KEY="oc_sk_…"       # LLM brain credentials
```

## Running

```bash
jarvis validate                              # validate config/jarvis.yml and config/sources/*.yml
jarvis supervisor                            # start supervisor + autostart workers
jarvis brain                                 # start autonomous brain loop (separate terminal)
jarvis trigger example_news                  # trigger an immediate crawl
jarvis status [--json]                       # processes, sources, recent runs
jarvis data sources                          # list sources and record counts
jarvis data records example_news --limit 10  # inspect stored records
jarvis data search "keyword"                 # search records across sources
jarvis brain --once                          # run a single brain cycle (debugging)
jarvis desktop run "Search VnExpress for mini PC news" \
  --url https://timkiem.vnexpress.net/ \
  --search-url 'https://timkiem.vnexpress.net/?q={query}' \
  --allowed-domain timkiem.vnexpress.net --allowed-domain vnexpress.net
make web                                     # Next.js web app at http://localhost:8501
```

## Desktop agent (Brave-only)

`jarvis desktop run "<goal>"` opens the installed **Brave Browser** app through
Playwright (dedicated profile at `data/desktop/brave-profile`, so your normal
Brave windows/profile are untouched) and runs an LLM tool loop confined to Brave.

- Tools: `brave_goto`, `brave_search` (when `--search-url` with `{query}` is
  provided), `brave_snapshot`, `brave_screenshot`, `brave_click`, `brave_fill`,
  `brave_press`, `brave_wait`, `brave_wait_for`, `brave_list_tabs`,
  `brave_new_tab`, `brave_select_tab`, `brave_copy`, `finish`.
- **Only Brave Browser is allowed right now**; other apps are rejected by the
  allowlist. Additional apps can be added later.
- Guardrails: `--allowed-domain` allowlist (default any http/https, robots.txt
  still enforced), `--max-steps`, page content treated as untrusted data, no
  other app or terminal automation. `--headless` runs Brave without a visible
  window.
- Each run logs steps and the final result under `data/desktop/runs/`; screenshots
  go to `data/desktop/screenshots/<run_id>/`.

### Deterministic capture (no LLM loop)

`jarvis desktop capture <urls...>` opens Brave through Playwright and directly
captures final URL, title, visible text, links, forms, an optional screenshot, and
a JSON log under `data/desktop/captures/<capture_id>/`. Use `--ingest` to store
successful captures as `brave_public_capture` records.

- CAPTCHA, verification and login walls are detected automatically and marked
  `blocked_captcha` / `blocked_verification` / `blocked_login`; nothing is solved
  automatically and blocked pages are not ingested.
- `--manual-verification` (visible Brave only, not with `--headless`) pauses up to
  `--manual-timeout` seconds so the owner can solve the challenge manually in the
  Brave window, then re-checks and continues. The dedicated profile under
  `data/desktop/brave-profile` persists the verified session.
- `robots.txt` and `--allowed-domain` guardrails are enforced for every URL.

## Tests and quality checks

```bash
pytest
ruff check src tests
mypy src
```

## Web app

`make web` launches the Next.js observatory at http://localhost:8501 (override with `PORT=...`) together with a small Python JSON API on port `8502` (override with `API_PORT=...`). Both bind `0.0.0.0` by default so the app is also reachable from other devices on the same LAN at `http://<your-lan-ip>:8501` (override with `WEB_HOST=127.0.0.1` to keep it local-only). Run `make web-install` once to install the Next.js dependencies, or `make web-build` to build a production bundle.

The Next.js app lives in `web/` (App Router + TypeScript, no Streamlit). It calls the Python API (`src/jarvis/web/api.py`, Starlette + uvicorn, CORS-enabled) directly, which reuses the existing JARVIS data, insight, investigation, and Q&A modules. Views: Overview (daily AI insight with on-demand regeneration, sources, latest crawls, brain pulse), Chat (investigate and add new sources), Ask data (grounded Q&A over crawled records with a trigger to crawl more when evidence is thin), Records (search, export CSV/JSON), Crawls (run logs + raw captures), Brain (cycle audit trail), and Sources (YAML, processes, settings, logs). Daily insights are cached under `data/insights/`.

The web app is also a PWA (`web/app/manifest.ts`, `web/public/icons/`, `web/public/sw.js`) with app name **J.A.R.V.I.S.** — it can be added to an iPad/iPhone home screen from Safari.

For Vercel, deploy the `web/` directory (`cd web && npx vercel --prod`). Vercel cannot run the local supervisor or read the local `data/` directory, so the static build ships a read-only snapshot (`web/public/snapshot.json`, regenerated with `make web-snapshot`). The deployed app automatically uses that snapshot for Overview, Records (recent samples), Crawls, Brain, Sources, and the latest insight; Chat/Ask/regenerate actions stay disabled unless a live backend is configured via the `NEXT_PUBLIC_API_URL` environment variable.

## Status

All roadmap milestones are implemented:

1. **Config foundation** — Pydantic schemas for source YAML, loader,
   validation CLI, and `.history/` snapshots on every config change.
2. **Process runtime** — supervisor + Unix-socket control protocol,
   independent worker processes with per-source APScheduler jobs,
   spawn/restart/scale/stop lifecycle, crash auto-restart, and
   supervisor-to-brain completion events.
3. **API crawler worker** — async `httpx` fetcher with retries, rate
   limiting, JSONPath extraction, normalization, dedupe, JSONL storage,
   raw captures, and structured run logs.
4. **Brain loop** — OpenAI-compatible client (auto-discovers and ranks free OpenCode Go models with fallback across them),
   periodic status check + worker-completion wakeups, chain-depth and
   cooldown guards, full control tool set, validation/snapshots, and
   audit logging under `data/runs/brain/`.
5. **Browser agent crawler** — Playwright tools driven by the LLM
   tool-calling loop with output-schema validation, credential env
   indirection, robots.txt checks, domain allowlists, and step limits.
6. **Reliability** — retries/backoff, rate limiting, run history and
   raw captures, structured logs, and crash-restart supervision.
7. **Assistant interface** — CLI for source/record/run status and
   keyword search across collected data.

### Coverage, dedupe, and discovery

- Source YAML supports top-level `dedupe_fields` (identity-based upsert: records with the
  same identity are updated in place instead of appended again), endpoint `pagination`
  (`param`, `start_page`, `max_pages`, `stop_on_empty`), and `incremental` time-window
  templates (`{since_unix}`, `{since_iso}`, `{since_date}`, `{base}`) with per-source
  cursors under `data/state/`.
- The brain can research coverage gaps with `discover_urls` (Hacker News + GitHub search)
  and validate candidates with `probe_endpoint` (HTTP status/content preview/JSONPath
  tests) before adding new public JSON API sources. Total configured sources are capped by
  `brain.max_sources` (default 12). Per-cycle discovery calls are bounded by
  `brain.max_discovery_calls_per_cycle` (default 8), and `brain.max_chain_depth`
  limits self-triggered worker-completion chains.
- Run in the background with `make up` and stop with `make down`; logs live under
  `data/logs/`.
