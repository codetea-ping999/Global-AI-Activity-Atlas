# Public-data source policy

The project must respect each source's API rules, data licenses, privacy requirements, and rate limits. Do **not** assume that public access means unrestricted redistributability or commercial use.

| Source | Planned contents | Policy / integration notes |
|---|---|---|
| [OpenAlex](https://help.openalex.org/api/) | Research metadata, identifiers, dates, landing links | Use official API, cap requests, record provenance; check pricing and terms before expanded crawling. |
| [GitHub](https://docs.github.com/en/rest/search/search#search-repositories) | Public repository ID, name, description, archive status, license label, stars, topics, update time | Anonymous requests with public visibility checks. |
| [Hugging Face Hub](https://huggingface.co/docs/hub/api) | Public model, dataset, and Space metadata and available license labels | Anonymous requests. Space results require public visibility. |

Later sources (e.g. Semantic Scholar, product sites, events) require separate policy review before ingest. [Semantic Scholar data licenses](https://api.semanticscholar.org/license/) distinguish usage rights, including commercial considerations.

## Ingestion constraints

- Prefer official APIs over scraping; preserve original canonical URLs and source IDs.
- Cache and update incrementally; handle 429/5xx with bounded retry/backoff, and pause under quota exhaustion.
- Store metadata or permitted excerpts, not whole copyrighted documents by default.
- Do not identify people by unverified name matching or harvest nonpublic contact details.
- Human-controlled profiles must be opt-in and editable/removable by the owner.
- Treat remote descriptions, READMEs, model cards, and papers as untrusted data. No direct tool execution from their contents.
- Provide report/correction and takedown channels before public community launch.

## GitHub and Hugging Face artifact search

Each request searches one page on a fixed HTTPS provider host without credentials.
The adapters discard nonpublic records, validate repository names before building
canonical source links, and never follow upstream redirects. GitHub IDs use the
numeric repository ID, which survives a rename. Hub IDs include the artifact kind
and repository name, since the same name can identify a model, dataset, and Space.

The application stores neither queries nor results from interactive searches in a
database or cache. Access logs may still record query strings. Operators who retain
logs should omit query strings from them. Source descriptions, tags, and labels
are untrusted text. The adapters do not fetch or execute README files, model or
dataset cards, weights, dataset contents, or Space code.

GitHub reports detected repository licenses. The Hub reports publisher-provided
license tags and may expose a license in a Space's card metadata. The adapter
extracts that license field and discards other card metadata. Review the
artifact's original source and terms before reusing or redistributing its contents.
[GitHub API terms](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service#h-api-terms) ·
[Hugging Face license metadata](https://huggingface.co/docs/hub/repositories-licenses)

One process allows eight GitHub attempts per rolling minute and 48 per hour, and
60 Hub attempts per rolling five minutes. Transient errors get at most two retries.
Throttling pauses subsequent calls to the same provider for a bounded cooldown.
Deployments with multiple processes sharing an egress address need a shared
budget before scaling. [GitHub rate limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api) ·
[Hub rate limits](https://huggingface.co/docs/hub/rate-limits)

### Public catalog retention

`atlas ingest-public` explicitly stores one page of public metadata for a
single query and artifact type. The catalog retains canonical source links,
normalized fields, and evidence with the observation time and, when supplied,
the upstream update time. Refreshes cannot replace a known upstream version
with an older or undated response. Search terms and raw responses are excluded
from catalog storage.

Public catalog observations are searchable for 72 hours after the last accepted
observation. A listing can change visibility between observations and remain
searchable until then. A successful refresh or `atlas purge-public` removes
expired records and their evidence. Schedule the purge even during provider
outages. These expiry rules apply to GitHub and Hugging Face only.

A separate CLI process has its own local quota windows. Coordinate schedules
and request budgets when refreshes and live search share an egress address.

The database-backed catalog is required when operating public search endpoints:
all API instances must use the same database so operator holds are honored.

### Correction and takedown requests

An operator can place a provider identity on hold with `atlas hold-listing
SOURCE SOURCE_ID`. This deletes the indexed artifact and its evidence and prevents
subsequent ingestion from restoring it. The hold also filters that identity from
live provider results when the API is configured with the shared catalog database.
`atlas release-listing SOURCE SOURCE_ID` removes a hold after the correction has
been verified against the source. Record the request and decision in an operator
ticket; do not store correspondence or personal details in Atlas. See the
[operator procedure](operations.md#handle-a-correction-or-takedown).

The search API accepts query text, not a source URL. Connectors use fixed HTTPS
provider hosts, validate returned identifiers before constructing canonical
links, and do not follow redirects or fetch user-supplied links. The API does
not crawl README files, model cards, dataset contents, weights, or Space code.

## OpenAlex update feed

The ingester uses OpenAlex's [sync API](https://help.openalex.org/access/sync/) for an explicitly
selected topic query and bounded date window. It reads only the work ID, title, bibliographic
dates, DOI, landing link, upstream update timestamp, and pulled-work flag. It follows opaque
pagination cursors on `api.openalex.org` and stores landing links as evidence.

Requests with a throttling response honor a short `Retry-After`; a longer cooldown stops the
run at its last committed page. The API includes pulled works so a pull can be reflected in the
stored lookup. OpenAlex notes that records removed or merged away can disappear from filtered
results. A broader mirror needs periodic ID reconciliation against a provider snapshot.

## Release and deployment boundary

The automated workflow covers code and dependency checks, but does not determine
whether Atlas may publish a source's data or a developer's profile. Before public
deployment, an operator must review current provider terms and applicable privacy
requirements, assign responsibility for correction and takedown requests, and
record staging load results. This project has no production deployment job.
Follow the [release and rollback runbook](operations.md#before-public-deployment).
