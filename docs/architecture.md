# Architecture notes (Phase 1)

## Intended system boundaries

```mermaid
flowchart TD
    A[Public source APIs] --> B[Connector adapters]
    B --> C[Ingestion and provenance]
    C --> D[PostgreSQL and pgvector]
    D --> E[Hybrid search and evidence API]
    E --> F[Next.js discovery and collaboration UI]
```

**Implemented today:** a stateless FastAPI service, with read-only OpenAlex search and normalization. All other boxes are planned.

## Next data model

- **Activity**: a human-centered objective or investigation, not necessarily a single artifact.
- **Artifact**: research work, repository, model, dataset, demo, or product, each with source-native ID and canonical URL.
- **Actor**: organization or contributor; external records must not silently become verified site profiles.
- **Relation**: typed edges such as `implements`, `uses_model`, `similar_goal`, `same_artifact`, `complementary`, with evidence and review state.
- **Evidence**: URL, source field, observed timestamp, extraction method, and review status.

Prefer explicit DOI, OpenAlex IDs, GitHub repo IDs, and Hugging Face repo IDs for deterministic matching. Embedding similarity creates **candidates**, never an automatic claim that two projects are identical.

## Architectural decisions

1. Start with Python 3.12 / FastAPI for provider adapters and future semantic analysis.
2. Introduce PostgreSQL + pgvector before scheduled multi-source indexing; do not use the stateless public search endpoint as a full crawler.
3. Keep a distinct source-policy registry per connector. Rate caps, licensing, and data deletion differ by provider.
4. Delay graph-specific infrastructure until relational edge queries become a demonstrated bottleneck.
5. Restrict user-input URLs. Never fetch arbitrary hostnames or interpret untrusted README/paper text as instructions.

See [source policy](source-policy.md) and [delivery plan](roadmap.md).
