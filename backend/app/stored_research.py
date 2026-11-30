"""Read persisted research metadata together with its field-level evidence."""

from datetime import datetime
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import DictRow
from pydantic import BaseModel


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
