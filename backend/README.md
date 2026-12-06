# Global AI Activity Atlas backend

The FastAPI backend searches public OpenAlex, GitHub, and Hugging Face metadata.
With PostgreSQL configured, the `atlas` command applies migrations, refreshes
the catalog, and reports aggregate source freshness.

For installation, the API routes, and the verification commands, see the
[project README](https://github.com/codetea-ping999/Global-AI-Activity-Atlas#readme).

## Related public artifacts

Apply the schema update with `uv run --locked atlas migrate`. With an indexed item,
request its relations using the exact provider and source ID.

```sh
curl --get 'http://127.0.0.1:8000/api/v1/relations/suggestions' \
  --data-urlencode 'source=openalex' \
  --data-urlencode 'id=W123' \
  --data-urlencode 'limit=5'
```

Each suggestion includes a relationship, the observation time and source link for
both artifacts, a rule that explains the result, and the current review status.
A source-reported DOI match gives a `same_artifact` candidate. A direct provider
link in the source description gives a `complementary` candidate. Keyword overlap
and semantic similarity give `similar_goal` candidates. Ranking scores are used
to order candidates. An unknown, expired or withdrawn anchor returns 404.

Keyword ranking works without a model. For Japanese and English semantic
matching, run a local Ollama server and install `qwen3-embedding:0.6b`. Set
`ATLAS_EMBED_MODEL=qwen3-embedding:0.6b` and, if needed,
`ATLAS_EMBED_PORT` (default `11434`). The API sends indexed public metadata to
the loopback server in a single batch and falls back to keyword ranking on model
error or timeout. The keyword shortlist contains up to 15 hits per provider.
Semantic ranking also considers up to eight recent items per provider, allowing
cross-language matches when the artifacts use different words. Direct source
links and exact DOI matches receive separate candidate slots.

Report incorrect suggestions through the repository's issue tracker with the two
provider IDs, their public source links, and the displayed relationship.
Operators with write access to the catalog can review a pair in either order.

```sh
uv run --locked atlas review-relation \
  --subject openalex W123 --target github 456 \
  --relation similar_goal --status rejected \
  --note 'The repository serves a different task.'
```

Confirmation of `same_artifact` requires a matching current source-reported
DOI. Confirmation of `complementary` requires a current direct source link.
The command stores the review, its timestamp and the operator's note. It keeps
catalog identities independent. Rejected relationships are hidden in both
directions. Reviews tied to expiring public observations are removed when the
catalog deletes those observations.

### Offline ranking evaluation

```sh
uv run --locked python tests/evaluate_relations.py
ATLAS_EMBED_MODEL=qwen3-embedding:0.6b \
  uv run --locked python tests/evaluate_relations.py --embeddings
```

The synthetic bilingual fixture covers 30 anchors across six topics and 870
ordered pairs. Same-topic pairs have a similar-goal label, with explicit DOI and
source-link exceptions. Precision@5 takes the five requested slots as the
denominator, including empty slots. Each anchor has four relevant peers, so
the fixture's maximum Precision@5 is 0.80. Coverage reports the proportion of
filled slots. The report also measures false identity suggestions, traceability,
retrieval of explicit relations, local model batch time, and ranking p50/p95.
The fixture measures ranking over a fixed synthetic pool. Production retrieval
recall and end-to-end API latency need separate measurements on the deployed
index. The offline keyword safety check also runs via the backend test suite.

A local run with `qwen3-embedding:0.6b` measured the following on this fixture:

| Ranking mode | Precision@5 | Coverage@5 | False identity suggestions |
| --- | ---: | ---: | ---: |
| Keyword | 0.32 | 0.4533 | 0 |
| Embedding only | 0.72 | 0.9867 | 0 |
| Hybrid | 0.72 | 0.9867 | 0 |

All three modes found all four directed explicit relations and reported 100%
traceability. The local embedding batch took 1.63 seconds. That time is
separate from ranking time and will vary by host and model warm-up.
