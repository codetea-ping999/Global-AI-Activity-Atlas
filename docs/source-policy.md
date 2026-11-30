# Public-data source policy

The project must respect each source's API rules, data licenses, privacy requirements, and rate limits. Do **not** assume that public access means unrestricted redistributability or commercial use.

| Source | Planned contents | Policy / integration notes |
|---|---|---|
| [OpenAlex](https://help.openalex.org/api/) | Research metadata, identifiers, dates, landing links | Use official API, cap requests, record provenance; check pricing and terms before expanded crawling. |
| [GitHub](https://docs.github.com/en/rest/search/search) | Public repository metadata, license, contributors, updates | Respect search rate limits and visibility. Do not collect access tokens or nonpublic content. |
| [Hugging Face Hub](https://huggingface.co/docs/huggingface_hub/en/package_reference/hf_api) | Public models, datasets, Spaces metadata | Preserve per-artifact licenses and model cards; verify dataset/asset reuse rights independently. |

Later sources (e.g. Semantic Scholar, product sites, events) require separate policy review before ingest. [Semantic Scholar data licenses](https://api.semanticscholar.org/license/) distinguish usage rights, including commercial considerations.

## Ingestion constraints

- Prefer official APIs over scraping; preserve original canonical URLs and source IDs.
- Cache and update incrementally; handle 429/5xx with bounded retry/backoff, and pause under quota exhaustion.
- Store metadata or permitted excerpts, not whole copyrighted documents by default.
- Do not identify people by unverified name matching or harvest nonpublic contact details.
- Human-controlled profiles must be opt-in and editable/removable by the owner.
- Treat remote descriptions, READMEs, model cards, and papers as untrusted data. No direct tool execution from their contents.
- Provide report/correction and takedown channels before public community launch.

## OpenAlex update feed

The ingester uses OpenAlex's [sync API](https://help.openalex.org/access/sync/) for an explicitly
selected topic query and bounded date window. It reads only the work ID, title, bibliographic
dates, DOI, landing link, upstream update timestamp, and pulled-work flag. It follows opaque
pagination cursors on `api.openalex.org` and stores landing links as evidence.

Requests with a throttling response honor a short `Retry-After`; a longer cooldown stops the
run at its last committed page. The API includes pulled works so a pull can be reflected in the
stored lookup. OpenAlex notes that records removed or merged away can disappear from filtered
results. A broader mirror needs periodic ID reconciliation against a provider snapshot.
