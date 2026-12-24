# Atlas verification and index operations

## Verify a candidate release

The [Atlas verification workflow](../.github/workflows/ci.yml) runs on pull
requests and pushes to `main`. The backend job uses Python 3.12, a disposable
PostgreSQL 17 service, and the Python lockfile. It checks source and imports with
Ruff, scans for high severity Python security patterns, runs the unit and
PostgreSQL tests, audits the locked production dependencies, and builds the
Python distribution with a pinned build backend.

The frontend job installs the npm lockfile on Node.js 22. It checks types, builds
Next.js, runs Chromium against a local API fixture, and audits the production
dependency tree. The browser tests cover search, an original source link,
comparison, Japanese at mobile width, malformed sources, empty and error
states, source-backed relationships, and refresh behavior when a catalog record
disappears. Both jobs use test fixtures in place of live provider credentials.
Profile authorization checks are a separate prerequisite before enabling
developer profiles.

Run the same checks locally with a disposable PostgreSQL instance. Set
`ATLAS_TEST_DATABASE_URL` only to that database. Integration tests create and
remove their own schemas.

```bash
cd backend
uv sync --locked --python 3.12
uv run --locked ruff check app tests
uv run --locked bandit --quiet --severity-level high --recursive app
uv run --locked python -m unittest discover -s tests -v
uv export --locked --no-dev --no-emit-project --format requirements.txt -o /tmp/atlas-requirements.txt
uv run --locked pip-audit --require-hashes --disable-pip -r /tmp/atlas-requirements.txt
uv build
```

```bash
cd frontend
npm ci
npm run typecheck
ATLAS_API_BASE_URL=http://127.0.0.1:4382 npm run build
npm exec playwright install chromium
npm run test:e2e
npm audit --omit=dev --audit-level=high
```

## Inspect a catalog

Run `atlas status` with `ATLAS_DATABASE_URL` pointing to the catalog to read
aggregate JSON. It reports the last observation date, searchable count and
withdrawn or expired records for each source and artifact type. The last
OpenAlex sync shows its status, update time, and processed page and record
counts. An absent timestamp means no non-withdrawn observation remains stored
for that source. Review the date alongside the searchable count, since an expired
row can still be present until the purge runs.

For a browser view of the same aggregates, run `atlas status-dashboard`
and open `http://127.0.0.1:8041/`. Use **Refresh** to read the current catalog.
Pass `--port` to choose another local port. The dashboard binds to IPv4
loopback and is separate from the public API. It needs read access to
`artifacts` and `ingestion_runs` in the migrated catalog. The page excludes
search queries, artifact titles, provider credentials, and raw cursor values.

When a provider throttles refreshes, honor its reported cooldown. Resume the
OpenAlex window with the same search query. GitHub and Hugging Face refreshes
start a new single-page lookup and leave cached observations searchable until
they expire. Use `atlas purge-public` for scheduled expired-data cleanup.
See the [source policy](source-policy.md) for retention and dataset boundaries.

## Handle a correction or takedown

Use the existing source URL to confirm the request and look up the exact
`source_id` in Atlas. Record the decision and the provider identity in the
operator's private ticket. Keep request correspondence and personal details out
of the catalog. Correct factual errors with the original provider so a later
refresh retains accurate attribution.

The following examples require operator database access and an up-to-date
schema. Use the source from the result and its exact case-sensitive ID.

```sh
atlas hold-listing openalex W123456
atlas hold-listing github 4321
atlas hold-listing huggingface model:example/project
```

Holding a listing removes the indexed metadata and its attached evidence,
catalog relations, and repository claims. Indexed lookups and provider-backed
searches on the database-configured API omit the held identity, including
after subsequent refreshes. Verify both paths after the request. The hold
retains the identity and timestamp until released. It applies to that one
provider identity, so review other listings separately if the request covers
multiple sources. Atlas rechecks saved details and comparisons when opened and
removes held entries from the browser session. If that check is unavailable,
the browser leaves the saved selection intact and hides its contents until a
successful retry. An already open page reflects the decision when reopened
or refreshed.

After a verified correction, use `atlas release-listing SOURCE SOURCE_ID` and
run that source's normal refresh if needed. Release allows new provider
observations. Related records and claims can be submitted and reviewed again.
Production deployments must configure `ATLAS_DATABASE_URL` for every public API
instance and keep the hold records in database backups. Reapply any decisions
made after a restored backup before reopening public traffic.

## Schedule catalog maintenance

Apply migrations with `atlas migrate` and prepare an operator-owned TOML plan.
Run `atlas ingest-openalex --query 'agent security' --since YYYY-MM-DD` with the
initial UTC date for each OpenAlex query before adding it to the plan. Subsequent
cycles resume its saved cursor or advance from the last completed window.

```toml
[[openalex]]
query = "agent security"
max_pages = 3

[[public]]
kind = "repository"
query = "agent security"
limit = 10

[[public]]
kind = "model"
query = "retrieval"
limit = 10
```

Run `atlas maintain-catalog --plan /etc/atlas/catalog.toml` once to verify the
plan before enabling the schedule. `public.kind` accepts `repository`, `model`,
`dataset`, or `space`. `limit` defaults to 10 and accepts 1–20. `max_pages`
defaults to 3 and accepts 1–100. An empty plan runs only the expiration purge.
The command reads `ATLAS_DATABASE_URL` and, for OpenAlex, `OPENALEX_API_KEY`
from the environment.

Each cycle purges expired public records even when a provider is unavailable.
Targets run in order within the public and OpenAlex sections, starting with
public targets. A PostgreSQL lock prevents overlapping maintenance cycles on
the same database. When a provider rate limits a request, the cycle skips that
provider's remaining targets and reports them as `cooldown`; other providers
continue. The cooldown is not stored: the next scheduled cycle tries the
provider again. Coordinate the interactive API and manual
ingestion request budgets separately when they share an egress address.

The result identifies each target by section position and reports success,
pause, cooldown, or failure without its query or raw cursor. A cycle exits 1
when any target fails or is deferred. A `paused` OpenAlex target reached its
page budget and will resume at the next cycle. A `busy` result means another
maintenance cycle holds the database lock. Use `atlas status` to confirm the
latest observation dates after a cycle.

On Linux, the [systemd units](../deploy/systemd) run the command daily at
03:17 UTC and catch up once after downtime. Install Atlas in the `atlas` system
user's `/opt/atlas/.venv`, put the TOML plan in `/etc/atlas/catalog.toml`, and put
the environment variables in a root-owned `/etc/atlas/catalog.env` with mode
`0600`. Adjust the executable and account paths if the installation differs.
Install the two units in `/etc/systemd/system`, then run `systemctl daemon-reload`
and `systemctl enable --now atlas-catalog.timer`. The service results are in
`journalctl -u atlas-catalog.service`. The same command can run on other
schedulers. [systemd timer documentation](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html).

## Collect operational metrics

Set `ATLAS_OTLP_METRICS_ENDPOINT` to the operator-managed HTTP metrics
receiver. It takes the full URL including `/v1/metrics`. With the setting
absent, the API and ingestion commands skip metric export. The API exports
every 30 seconds and on shutdown. One-shot ingestion commands export delta
points on exit, so repeated runs share bounded source-level metric series.
[OpenTelemetry Python exporters](https://opentelemetry.io/docs/languages/python/exporters/).

```sh
export ATLAS_OTLP_METRICS_ENDPOINT=http://127.0.0.1:4318/v1/metrics
uv run --locked uvicorn app.main:app --no-access-log
```

| Operational question | Signal |
| --- | --- |
| Which API routes are slow or have server errors? | `atlas.http.requests` and `atlas.http.request.duration`, grouped by method, route template and status class |
| Is an upstream dependency failing or throttling? | `atlas.provider.requests` and `atlas.provider.request.duration`, grouped by provider and HTTP attempt outcome |
| Did the latest ingestion finish? | `atlas.ingestion.runs` and `atlas.ingestion.duration`, grouped by source and outcome. Use `atlas status` to check durable sync progress and source freshness. |

Duration metrics are histograms in seconds. Use their buckets for p95 and
p99, and compare 5xx rates within the same route. A provider metric counts
each HTTP attempt, including retries. Provider transport outcomes and final
API results can differ when validation fails or a fallback succeeds.

The API generates `X-Request-ID` and includes that ID in structured 5xx
diagnostics. The diagnostic fields are limited to the event, request ID,
method, route template and status class. Ingestion diagnostics contain a
generated run ID, source and outcome. Keep query-bearing Uvicorn access
logs disabled for shared environments. Treat collector settings and
credentials as operator configuration.

## Measure the local index

From `backend`, use the disposable database already configured in
`ATLAS_TEST_DATABASE_URL` and run the in-process load check.

```sh
PYTHONPATH=. uv run --locked python tests/load_index.py --per-route 100 --concurrency 8
```

The command defaults to 64 synthetic artifacts. Use `--scale 100` to seed
6,400 in the disposable database. It exercises
indexed research, repositories and relationship suggestions, then removes
the schema. It emits request counts, failures, throughput and p50/p95/p99
per route as JSON. It exits nonzero on a failed or empty response, or when
the number of measured requests differs from the observed count. CI uses a
shorter run. Local figures describe a synthetic catalog and keyword ranking.
Record separate staging targets and measurements for production-sized data
and any enabled embedding model.

## Before public deployment

Record the passing verification jobs for the release commit. Verify current
provider terms, an operator-owned correction and takedown procedure, privacy
and authorization requirements, and load targets on a staging environment.
Public deployment needs a separate review. The verification workflow has no
deployment job.

Before applying a migration to a deployed index, make a database backup and
verify restoration in staging. For an application regression, stop scheduled
refresh jobs and roll back to the previous app build when it supports the
current schema. For a database regression, use the verified backup and
reprocess refreshes after the backup point as needed.
