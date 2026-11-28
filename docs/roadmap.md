# Delivery plan

Target worldwide scope with **AI agents**, **RAG / knowledge systems**, and **agent security** as the first topic families.

## Phase 1 — Data foundation and discovery (MVP)

| Priority | Work | Definition of done |
|---|---|---|
| P0 | OpenAlex adapter/API | Live read-only search normalizes IDs, links and dates; mocked success/error tests |
| P0 | GitHub + Hugging Face adapters | Deterministic unit tests, source policy, rate-limit handling |
| P0 | PostgreSQL schema and scheduled ingestion | Idempotent upsert, provenance, retries and source freshness tracked |
| P0 | Search UI (Next.js) | Query, filter, details and citations work for at least three sources |
| P0 | Similarity/compare | Related candidates have typed relationship, explanation and supporting evidence |
| P0 | GitHub sign-in and opt-in profiles | Owners control discoverability and collaboration intent |
| P0 | Observability/security | Authorization, malicious metadata, input bounds, error handling and performance checks |

The first PR implements only the first row plus repository/CI scaffolding. It introduces no production deployment and no database or user accounts.

## Phase 2 — Tracking and collaboration

- Topic watchlists, change alerts, product directories, public opt-in collaboration requests, report/review workflow.
- Do not enable unsolicited outreach or scraping of private identifiers.

## Phase 3 — Intelligence and ecosystem

- Evidence-backed topic graphs, gaps/unknowns, community feedback, organizational analysis and optional paid team capabilities.

## Example MVP acceptance criteria

- Search displays source URL and query data without inventing cross-source matches.
- Repeated ingestion does not create duplicate source records.
- A comparison distinguishes `same_artifact`, `similar_goal`, and `complementary` links.
- Private profiles cannot be read or updated by another user.
- A malformed upstream response or provider throttling produces a bounded, safe error.
- The relevance test set reaches a measured Precision@5 target, subject to validation on representative queries.

Avoid promising complete coverage of all global AI activity; explicitly state data-source and topic coverage.
