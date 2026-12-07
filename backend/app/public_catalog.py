"""Store and search recent, source-attributed observations of public artifacts."""

import re
from datetime import datetime, timedelta
from typing import Any

from psycopg import AsyncConnection, sql
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from app.catalog_listing import held_ids, lock_ingestion
from app.connectors.artifacts import (
    ArtifactKind,
    ArtifactSearchResult,
    ArtifactSource,
    IndexedArtifactSearchResult,
    IndexedPublicArtifact,
    PublicArtifact,
    artifact_source,
    public_search_query,
)
from app.connectors.http import MetadataHTTP
from app.connectors.public import search_public
from app.ingestion import IngestionConfigurationError, artifact_id

CATALOG_RETENTION = timedelta(hours=72)
_WRITE_LOCK = 7649372211832
_FACT_FIELDS = {
    "licenses",
    "tags",
    "stars",
    "likes",
    "downloads",
    "gated",
    "purpose",
    "archived",
}


class CatalogRefresh(BaseModel):
    source: ArtifactSource
    kind: ArtifactKind
    seen: int
    indexed: int
    expired: int
    observed_at: datetime


async def refresh_public_catalog(
    db: AsyncConnection[DictRow],
    http: MetadataHTTP,
    kind: ArtifactKind,
    query: str,
    limit: int,
) -> CatalogRefresh:
    try:
        query = public_search_query(query)
    except ValueError as exc:
        raise IngestionConfigurationError(str(exc)) from exc
    if not 1 <= limit <= 20:
        raise IngestionConfigurationError("--limit must be between 1 and 20")

    stamp = await db.execute("SELECT clock_timestamp() AS observed_at")
    row = await stamp.fetchone()
    assert row is not None
    # Use the shared database clock before the provider request. A slower, older
    # refresh cannot overwrite an observation from a later request.
    observed_at = row["observed_at"]
    page = await search_public(http, kind, query, limit)
    return await save_public_page(db, page, observed_at)


async def save_public_page(
    db: AsyncConnection[DictRow], page: ArtifactSearchResult, observed_at: datetime
) -> CatalogRefresh:
    if page.source != artifact_source(page.kind) or any(
        item.source != page.source or item.kind != page.kind for item in page.items
    ):
        raise ValueError("Inconsistent public metadata page")

    indexed = 0
    async with db.transaction():
        await db.execute("SELECT pg_advisory_xact_lock(%s)", (_WRITE_LOCK,))
        if page.items:
            await lock_ingestion(db)
            blocked = await held_ids(
                db, page.source, [item.source_id for item in page.items]
            )
        else:
            blocked = set()
        for item in page.items:
            if item.source_id not in blocked:
                indexed += await _save_artifact(db, item, observed_at)
        expired = await _purge_expired(db)
    return CatalogRefresh(
        source=page.source,
        kind=page.kind,
        seen=len(page.items),
        indexed=indexed,
        expired=expired,
        observed_at=observed_at,
    )


async def _save_artifact(
    db: AsyncConnection[DictRow], item: PublicArtifact, observed_at: datetime
) -> bool:
    identifier = artifact_id(item.source, item.source_id)
    method = f"{item.source}_metadata_api"
    # PostgreSQL parses names such as owner/BERT as paths. Include plain name
    # components so a keyword search can also find them.
    title_parts = re.sub(r"[/_.-]+", " ", item.title)
    index_text = " ".join((item.title, title_parts, item.purpose or "", *item.tags))
    cursor = await db.execute(
        """INSERT INTO artifacts (
               id, source, source_native_id, kind, canonical_url, title,
               source_updated_at, observed_at, index_text, github_owner_id
           )
           SELECT %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
           WHERE %s::timestamptz > statement_timestamp() - %s
           ON CONFLICT (source, source_native_id) DO UPDATE SET
               canonical_url = excluded.canonical_url,
               title = excluded.title,
               source_updated_at = excluded.source_updated_at,
               observed_at = excluded.observed_at,
               index_text = excluded.index_text,
               github_owner_id = excluded.github_owner_id
           WHERE NOT artifacts.is_pulled
                 AND artifacts.observed_at < excluded.observed_at
                 AND (
                     artifacts.source_updated_at IS NULL
                     OR artifacts.source_updated_at <= excluded.source_updated_at
                 )
           RETURNING id""",
        (
            identifier,
            item.source,
            item.source_id,
            item.kind,
            item.source_url,
            item.title,
            item.source_updated_at,
            observed_at,
            index_text,
            item.github_owner_id,
            observed_at,
            CATALOG_RETENTION,
        ),
    )
    saved = await cursor.fetchone()
    if saved is None:
        return False

    # Replace just this provider's observations so that a rename or an omitted field
    # cannot leave old evidence attached to the current result.
    identifier = saved["id"]
    await db.execute(
        "DELETE FROM evidence WHERE artifact_id = %s AND extraction_method = %s",
        (identifier, method),
    )
    facts = item.model_dump(include=_FACT_FIELDS, exclude_none=True)
    async with db.cursor() as writer:
        await writer.executemany(
            """INSERT INTO evidence (
                   artifact_id, source_url, source_field, value, observed_at,
                   source_updated_at, extraction_method
               ) VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            [
                (
                    identifier,
                    item.source_url,
                    field,
                    Jsonb(value),
                    observed_at,
                    item.source_updated_at,
                    method,
                )
                for field, value in facts.items()
            ],
        )
    return True


async def purge_expired_public(db: AsyncConnection[DictRow]) -> int:
    async with db.transaction():
        await db.execute("SELECT pg_advisory_xact_lock(%s)", (_WRITE_LOCK,))
        return await _purge_expired(db)


async def _purge_expired(db: AsyncConnection[DictRow]) -> int:
    cursor = await db.execute(
        """DELETE FROM artifacts
           WHERE source IN ('github', 'huggingface')
                 AND observed_at <= statement_timestamp() - %s""",
        (CATALOG_RETENTION,),
    )
    return cursor.rowcount


async def search_public_index(
    db: AsyncConnection[DictRow],
    kind: ArtifactKind,
    query: str,
    limit: int,
    *,
    source_id: str | None = None,
) -> IndexedArtifactSearchResult:
    source = artifact_source(kind)
    predicate = (
        sql.SQL("source_native_id = %s")
        if source_id is not None
        else sql.SQL("to_tsvector('simple', coalesce(index_text, '')) @@ terms.query")
    )
    cursor = await db.execute(
        sql.SQL("""SELECT a.*, e.fields
           FROM (
               SELECT id, source_native_id, title, canonical_url, source_updated_at, observed_at,
                      ts_rank(to_tsvector('simple', coalesce(index_text, '')), terms.query) AS rank
               FROM artifacts
               CROSS JOIN websearch_to_tsquery('simple', %s) AS terms(query)
               WHERE source IN ('github', 'huggingface') AND NOT is_pulled
                     AND source = %s AND kind = %s
                     AND observed_at > statement_timestamp() - %s
                     AND {}
               ORDER BY rank DESC, observed_at DESC, source_native_id
               LIMIT %s
           ) a
           LEFT JOIN LATERAL (
               SELECT jsonb_object_agg(source_field, value) AS fields
               FROM evidence
               WHERE artifact_id = a.id AND extraction_method = %s
           ) e ON true
           ORDER BY a.rank DESC, a.observed_at DESC, a.source_native_id""").format(
            predicate
        ),
        (
            query,
            source,
            kind,
            CATALOG_RETENTION,
            *((source_id,) if source_id is not None else ()),
            limit,
            f"{source}_metadata_api",
        ),
    )
    return IndexedArtifactSearchResult(
        query=query,
        source=source,
        kind=kind,
        items=[_result_item(kind, source, row) for row in await cursor.fetchall()],
    )


def _result_item(
    kind: ArtifactKind, source: ArtifactSource, row: dict[str, Any]
) -> IndexedPublicArtifact:
    fields = row["fields"] or {}
    return IndexedPublicArtifact(
        source=source,
        kind=kind,
        source_id=row["source_native_id"],
        source_url=row["canonical_url"],
        title=row["title"],
        source_updated_at=row["source_updated_at"],
        observed_at=row["observed_at"],
        licenses=fields.get("licenses", []),
        tags=fields.get("tags", []),
        stars=fields.get("stars"),
        likes=fields.get("likes"),
        downloads=fields.get("downloads"),
        gated=fields.get("gated"),
        purpose=fields.get("purpose"),
        archived=fields.get("archived"),
    )
