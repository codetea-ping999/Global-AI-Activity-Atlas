# Global AI Activity Atlas

**世界中のAI研究・OSS・モデル・製品・開発者活動を横断し、調査・比較・連携の機会を発見するプロジェクト。**

> Status: Phase 1. The backend searches OpenAlex, GitHub, and Hugging Face. OpenAlex research metadata can be saved with field-level provenance in PostgreSQL.

## Goals

- Discover related papers, repositories, models, products, and the people behind them.
- Compare work by goals, constraints, implementation, maturity, and license—always with source evidence.
- Distinguish **identical artifacts** from **similar goals** and **complementary efforts**.
- Enable opt-in, consent-based developer collaboration.

Initial worldwide focus: **AI agents**, **RAG / knowledge systems**, and **AI agent security**.

## Run the discovery UI

Start the API and populate the PostgreSQL index using the instructions below.
Then run the Next.js frontend with Node.js 20.9 or later.

```bash
cd frontend
npm ci
npm run dev
```

Open `http://localhost:3000` for English or switch to Japanese. Search all
indexed sources or filter by artifact type and use the topic shortcuts for
preset searches. Details use permanent source IDs and expose the original
links. Select up to three results to compare their source, purpose, maturity,
license, and dates. Values are shown as unknown when the source omits them.
The browser tab stores comparison IDs and re-reads the current records from
the index when opening the comparison.

Set the frontend's server-only `ATLAS_API_BASE_URL` to override
`http://127.0.0.1:8000`. The frontend checks are `npm run typecheck`,
`npm run build`, and `npm run test:e2e` with Playwright Chromium.
Earth at night imagery is credited to [NASA Scientific Visualization Studio](https://svs.gsfc.nasa.gov/30878/).

## Related artifacts

Details pages show source-linked relationship candidates with evidence and review
status. The candidate ranker combines shared terms and, when configured,
multilingual embeddings from a local Ollama service. Set `ATLAS_EMBED_MODEL`
and optionally `ATLAS_EMBED_PORT` (default 11434) for the backend process.
When inference is unavailable, ranking falls back to keywords. Candidates never
merge catalog entries. A shared DOI can suggest identity between OpenAlex works,
and an explicit source link can suggest a complementary artifact.

Use the report link on a candidate to describe an issue for review. An operator
with database access can record a decision using `atlas review-relation` with
`--subject SOURCE ID --target SOURCE ID --relation TYPE --status confirmed|rejected
--note NOTE`. Both records must be currently searchable. Confirming identity
requires a matching DOI, and confirming a complementary relation requires a
source link.

From `backend`, run `python tests/evaluate_relations.py` for the deterministic
offline benchmark, or add `--embeddings` with a configured local model.
The fixture has 30 synthetic queries across six topics and 870 directed pairs.
Explicit relation labels take precedence, including across topics. Other pairs
within the same topic count as `similar_goal`. Overall Precision@5 averages
over queries, with missing results counted as misses. Validation on real data
requires human review. The benchmark measures reranking over the full
synthetic candidate set and reports ranking latency separately from embedding
batch time. It does not measure database retrieval or end-to-end API latency.

## Run the API locally

Requirements: Python 3.12+

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install ./backend
uvicorn app.main:app
```

On Windows, activate `.venv\Scripts\activate` instead. Endpoints:

- `GET /api/v1/health` — process health.
- `GET /api/v1/research/search?q=agent%20security&limit=5` — search publicly indexed OpenAlex research records, returning primary source links.
- `GET /api/v1/research/stored/W123` — read stored facts for an OpenAlex work, including source URL, observation time, and upstream update time. Requires configured storage.
- `GET /api/v1/artifacts/repository/search?q=rag&limit=5` — search GitHub public repository metadata.
- `GET /api/v1/artifacts/model/search?q=bert&limit=5` — search public Hugging Face metadata. Replace `model` with `dataset` or `space` to choose another Hub collection.
- `GET /api/v1/research/indexed/search?q=bert&limit=5` — search stored OpenAlex titles.
- `GET /api/v1/artifacts/repository/indexed/search?q=rag&limit=5` — search stored public metadata by name, description, or tags. Also accepts `model`, `dataset`, and `space`.
- `/docs` — FastAPI interactive API documentation.

Live research search requires network access to `https://api.openalex.org` and is subject to the provider's rate limits and terms. No API key or login is required for this initial development integration; do not use it to bulk-crawl the provider.

Artifact search uses anonymous requests and does not require PostgreSQL. Each call reads one
provider page. Throttled calls return HTTP 503 with `Retry-After`; unusable provider responses
return HTTP 502. See the [public-data source policy](docs/source-policy.md#github-and-hugging-face-artifact-search).

## Operations and release checks

Run `atlas status` for aggregate source freshness, or `atlas status-dashboard`
for a local-only browser view. Operators can remove a source record and keep
refreshes from restoring it with `atlas hold-listing SOURCE SOURCE_ID`; see the
[correction and takedown procedure](docs/operations.md#handle-a-correction-or-takedown).
The [operations guide](docs/operations.md) documents dependency and build checks,
load measurements, telemetry, scheduled maintenance, and rollback. Production
deployment remains gated on separate provider, privacy, and staging review.

## Store OpenAlex updates

Use PostgreSQL 15 or newer and set `ATLAS_DATABASE_URL` to a connection for a dedicated Atlas database.
For ingestion, set `OPENALEX_API_KEY` to a key with access to the
[OpenAlex sync filters](https://help.openalex.org/api/filtering/#sync-filters-member-and-partner).
Use local environment variables or your deployment's secret store for both values.

```bash
atlas migrate
atlas ingest-openalex --query 'agent security' --since 2026-11-01 --through 2026-11-07 --max-pages 3
atlas ingest-openalex --query 'agent security' --max-pages 3
```

An invocation processes up to the requested page budget. It returns a JSON status with its run ID,
UTC date window, last committed cursor, page count, and any failure code. On `paused` or `failed`,
run the same query again to resume the same window. If OpenAlex rejects an expired cursor, use
`--restart-window` to replay that unfinished window from the beginning. The earlier run stays
in the audit table and replay updates existing source IDs. After a completed run, an invocation
without dates overlaps the prior high-water mark by one day and advances through yesterday in UTC.

The connector requests pulled works as part of sync and removes them from normal stored lookup
when the upstream flag changes. OpenAlex's update feed does not identify all deletions or merges.
See [source policy](docs/source-policy.md) for the coverage and reconciliation limits.

## Populate the public artifact index

Run `atlas migrate` first with `ATLAS_DATABASE_URL` set. Each refresh retrieves
one anonymous page from the selected provider.

```bash
atlas ingest-public --kind repository --query rag --limit 10
atlas ingest-public --kind model --query bert --limit 10
atlas purge-public
```

Indexed results report a canonical source link, when Atlas observed the record,
and the upstream update time when available. Run `atlas purge-public` regularly
to delete expired records and their evidence even if provider refreshes fail.

### Tests

```bash
python -m unittest discover -s backend/tests -v
```

Search tests use mocked provider responses. Set `ATLAS_TEST_DATABASE_URL` to a disposable PostgreSQL
database to include the integration tests. CI supplies its own PostgreSQL 17 service.

## Project map

```text
backend/
  app/main.py                 FastAPI routes and response handling
  app/connectors/openalex.py  Provider-specific response normalization
  tests/                     Deterministic unit and API tests
docs/
  architecture.md            System evolution and entity model
  roadmap.md                 Phased delivery plan and acceptance criteria
  source-policy.md           Data provenance, safety, and privacy guardrails
.github/workflows/ci.yml     Python verification
```

## Working agreements

- **Evidence first:** source identifiers, provenance, and timestamps must be retained for indexed records.
- **No unsupported equivalence:** semantic similarity alone must never merge works or people.
- **Public data only:** do not import proprietary employer information or credentials.
- **Respect consent:** no scraping private contact details or unsolicited messaging.
- **Review before release:** new connectors need mocked failure tests, API rate-limit compliance, and a documented data-use policy.

See [roadmap](docs/roadmap.md) and [architecture](docs/architecture.md). Discussions and contributions are welcome; the project license and contribution policy have not yet been selected.
