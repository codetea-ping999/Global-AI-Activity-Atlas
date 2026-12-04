"""Aggregate operator information without source content or query strings."""

from datetime import datetime
from typing import Literal

from psycopg import AsyncConnection
from psycopg.rows import DictRow
from pydantic import BaseModel

from app.public_catalog import CATALOG_RETENTION


class SourceStatus(BaseModel):
    source: str
    kind: str
    searchable: int
    expired: int
    withdrawn: int
    latest_observed_at: datetime | None


class SyncStatus(BaseModel):
    status: Literal["running", "paused", "failed", "completed"]
    updated_at: datetime
    pages: int
    records_seen: int


class CatalogStatus(BaseModel):
    checked_at: datetime
    sources: list[SourceStatus]
    last_openalex_sync: SyncStatus | None


async def read_catalog_status(db: AsyncConnection[DictRow]) -> CatalogStatus:
    clock = await db.execute("SELECT statement_timestamp() AS checked_at")
    stamp = await clock.fetchone()
    assert stamp is not None
    checked_at = stamp["checked_at"]
    cursor = await db.execute(
        """WITH sources(source, kind) AS (VALUES
               ('openalex', 'research_work'), ('github', 'repository'),
               ('huggingface', 'model'), ('huggingface', 'dataset'), ('huggingface', 'space')
           )
           SELECT s.source, s.kind,
               count(a.id) FILTER (
                   WHERE NOT a.is_pulled AND (s.source = 'openalex' OR a.observed_at > %s)
               ) AS searchable,
               count(a.id) FILTER (
                   WHERE NOT a.is_pulled AND s.source <> 'openalex' AND a.observed_at <= %s
               ) AS expired,
               count(a.id) FILTER (WHERE a.is_pulled) AS withdrawn,
               max(a.observed_at) FILTER (WHERE NOT a.is_pulled) AS latest_observed_at
           FROM sources s
           LEFT JOIN artifacts a ON a.source = s.source AND a.kind = s.kind
           GROUP BY s.source, s.kind ORDER BY s.source, s.kind""",
        (checked_at - CATALOG_RETENTION, checked_at - CATALOG_RETENTION),
    )
    sources = [SourceStatus.model_validate(row) for row in await cursor.fetchall()]
    latest = await db.execute(
        """SELECT status, updated_at, pages, records_seen
           FROM ingestion_runs WHERE source = 'openalex'
           ORDER BY updated_at DESC, id DESC LIMIT 1"""
    )
    row = await latest.fetchone()
    return CatalogStatus(
        checked_at=checked_at,
        sources=sources,
        last_openalex_sync=SyncStatus.model_validate(row) if row else None,
    )
