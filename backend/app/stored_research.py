"""Read persisted research metadata together with its field-level evidence."""

from datetime import UTC, datetime
from uuid import UUID

from psycopg import AsyncConnection, sql
from psycopg.rows import DictRow
from pydantic import BaseModel

from app.connectors.openalex import ResearchSearchResult, ResearchWork


class StoredFact(BaseModel):
    source_field: str
    value: str | bool
    source_url: str
    observed_at: datetime
    source_updated_at: datetime


class StoredResearchWork(BaseModel):
    id: UUID
    source: str
    source_native_id: str
    canonical_url: str
    observed_at: datetime
    source_updated_at: datetime
    facts: list[StoredFact]


class IndexedResearchWork(ResearchWork):
    observed_at: datetime


class IndexedResearchSearchResult(ResearchSearchResult):
    items: list[IndexedResearchWork]


async def search_index(
    db: AsyncConnection[DictRow],
    query: str,
    limit: int,
    *,
    source_id: str | None = None,
) -> IndexedResearchSearchResult:
    predicate = (
        sql.SQL("source_native_id = %s")
        if source_id is not None
        else sql.SQL(
            "to_tsvector('simple', title) @@ websearch_to_tsquery('simple', %s)"
        )
    )
    cursor = await db.execute(
        sql.SQL("""SELECT a.source_native_id, a.canonical_url, a.title, a.source_updated_at, a.observed_at,
                  e.doi, e.publication_date, e.landing_page_url, e.license
           FROM (
               SELECT id, source_native_id, canonical_url, title, source_updated_at, observed_at
               FROM artifacts
               WHERE source = 'openalex' AND kind = 'research_work' AND NOT is_pulled
                     AND {}
               ORDER BY source_updated_at DESC, source_native_id
               LIMIT %s
           ) a
           LEFT JOIN LATERAL (
               SELECT max(value #>> '{{}}') FILTER (WHERE source_field = 'doi') AS doi,
                      max(value #>> '{{}}') FILTER (WHERE source_field = 'publication_date') AS publication_date,
                      max(value #>> '{{}}') FILTER (WHERE source_field = 'primary_location.landing_page_url') AS landing_page_url,
                      max(value #>> '{{}}') FILTER (WHERE source_field = 'primary_location.license') AS license
               FROM evidence
               WHERE artifact_id = a.id AND extraction_method = 'openalex_api'
           ) e ON true
           ORDER BY a.source_updated_at DESC, a.source_native_id""").format(predicate),
        (source_id if source_id is not None else query, limit),
    )
    return IndexedResearchSearchResult(
        query=query,
        items=[
            IndexedResearchWork(
                source_id=row["source_native_id"],
                title=row["title"],
                source_url=row["canonical_url"],
                source_updated_date=row["source_updated_at"].astimezone(UTC).date(),
                observed_at=row["observed_at"],
                doi=row["doi"],
                publication_date=row["publication_date"],
                landing_page_url=row["landing_page_url"],
                license=row["license"],
            )
            for row in await cursor.fetchall()
        ],
    )


async def read_work(
    db: AsyncConnection[DictRow], source_id: str
) -> StoredResearchWork | None:
    cursor = await db.execute(
        """SELECT a.id, a.source, a.source_native_id, a.canonical_url,
                  a.observed_at, a.source_updated_at,
                  e.source_field, e.value, e.source_url,
                  e.observed_at AS fact_observed_at, e.source_updated_at AS fact_source_updated_at
           FROM artifacts a
           JOIN evidence e ON e.artifact_id = a.id
           WHERE a.source = 'openalex' AND a.source_native_id = %s AND NOT a.is_pulled
                 AND e.extraction_method = 'openalex_api' AND e.value <> 'null'::jsonb
           ORDER BY e.source_field""",
        (source_id,),
    )
    rows = await cursor.fetchall()
    if not rows:
        return None
    work = rows[0]
    return StoredResearchWork(
        id=work["id"],
        source=work["source"],
        source_native_id=work["source_native_id"],
        canonical_url=work["canonical_url"],
        observed_at=work["observed_at"],
        source_updated_at=work["source_updated_at"],
        facts=[
            StoredFact(
                source_field=fact["source_field"],
                value=fact["value"],
                source_url=fact["source_url"],
                observed_at=fact["fact_observed_at"],
                source_updated_at=fact["fact_source_updated_at"],
            )
            for fact in rows
        ],
    )
