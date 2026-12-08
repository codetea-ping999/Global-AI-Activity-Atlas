# Global AI Activity Atlas

**世界中のAI研究・OSS・モデル・製品・開発者活動を横断し、調査・比較・連携の機会を発見するプロジェクト。**

> Status: Phase 1 bootstrap. The current backend provides a read-only OpenAlex research search API. It is **not** yet a full cross-source activity atlas.

## Goals

- Discover related papers, repositories, models, products, and the people behind them.
- Compare work by goals, constraints, implementation, maturity, and license—always with source evidence.
- Distinguish **identical artifacts** from **similar goals** and **complementary efforts**.
- Enable opt-in, consent-based developer collaboration.

Initial worldwide focus: **AI agents**, **RAG / knowledge systems**, and **AI agent security**. Japanese/English UI and cross-source indexing are planned, not implemented.

## Run the API locally

Requirements: Python 3.12+

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ./backend
uvicorn app.main:app --app-dir backend --reload
```

On Windows, activate `.venv\Scripts\activate` instead. Endpoints:

- `GET /api/v1/health` — process health.
- `GET /api/v1/research/search?q=agent%20security&limit=5` — search publicly indexed OpenAlex research records, returning primary source links.
- `/docs` — FastAPI interactive API documentation.

Live research search requires network access to `https://api.openalex.org` and is subject to the provider's rate limits and terms. No API key or login is required for this initial development integration; do not use it to bulk-crawl the provider.

### Tests

```bash
cd backend
python -m unittest discover -s tests -v
```

All tests use mocked upstream responses and require no external API access.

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
