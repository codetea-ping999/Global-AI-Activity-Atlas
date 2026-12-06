"""Bounded OpenAlex ingestion with a durable, source-specific checkpoint."""

from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid5

import psycopg
from psycopg import AsyncConnection
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from app.catalog_listing import held_ids, lock_ingestion
from app.connectors.openalex import OpenAlexClient, SyncError, UpdatedWork

_ARTIFACT_NAMESPACE = UUID("65efbe41-18cb-50db-beab-8a1047d88bc8")
_SOURCE = "openalex"
_DAY = timedelta(days=1)


class IngestionConfigurationError(ValueError):
    """An operator can correct this request and try again."""


class IngestionRun(BaseModel):
    id: int
    source: str
    query: str
    window_start: date
    window_end: date
    status: Literal["running", "paused", "failed", "completed"]
    next_cursor: str | None
    last_successful_cursor: str | None
    pages: int
    records_seen: int
    error_code: str | None


def artifact_id(source: str, native_id: str) -> UUID:
    """Stable identity for the exact source/native-ID pair."""
    return uuid5(_ARTIFACT_NAMESPACE, f"{len(source)}:{source}{native_id}")


async def _prepare_run(
    db: AsyncConnection[DictRow],
    query: str,
    since: date | None,
    through: date | None,
    restart_window: bool,
) -> IngestionRun:
    previous = await db.execute(
        """SELECT * FROM ingestion_runs WHERE source = %s AND query = %s
           ORDER BY id DESC LIMIT 1""",
        (_SOURCE, query),
    )
    row = await previous.fetchone()
    if row and row["status"] != "completed":
        if (since is not None and since != row["window_start"]) or (
            through is not None and through != row["window_end"]
        ):
            raise IngestionConfigurationError(
                "resume the saved window before choosing another period"
            )
        if not restart_window:
            updated = await db.execute(
                """UPDATE ingestion_runs SET status = 'running', error_code = NULL, updated_at = now()
                   WHERE id = %s RETURNING *""",
                (row["id"],),
            )
            return IngestionRun.model_validate(await updated.fetchone())
        since, through = row["window_start"], row["window_end"]
    elif restart_window:
        raise IngestionConfigurationError("there is no unfinished window to restart")

    if since is None:
        last_window = await db.execute(
            """SELECT window_start, window_end FROM ingestion_runs
               WHERE source = %s AND query = %s AND status = 'completed'
               ORDER BY window_end DESC, id DESC LIMIT 1""",
            (_SOURCE, query),
        )
        last = await last_window.fetchone()
        if last is None:
            raise IngestionConfigurationError(
                "--since is required for the first run of each query"
            )
        since = max(last["window_start"], last["window_end"] - _DAY)
    through = through or (datetime.now(UTC).date() - _DAY)
    if since > through or through >= datetime.now(UTC).date():
        raise IngestionConfigurationError(
            "the UTC update window must be ordered and use completed days"
        )
    created = await db.execute(
        """INSERT INTO ingestion_runs (source, query, window_start, window_end)
           VALUES (%s, %s, %s, %s) RETURNING *""",
        (_SOURCE, query, since, through),
    )
    return IngestionRun.model_validate(await created.fetchone())


async def _upsert_work(
    db: AsyncConnection[DictRow], update: UpdatedWork, observed_at: datetime
) -> None:
    work = update.work
    changed = await db.execute(
        """INSERT INTO artifacts (
               id, source, source_native_id, kind, canonical_url, title,
               source_updated_at, observed_at, is_pulled
           ) VALUES (%s, %s, %s, 'research_work', %s, %s, %s, %s, %s)
           ON CONFLICT (source, source_native_id) DO UPDATE SET
               canonical_url = excluded.canonical_url,
               title = excluded.title,
               source_updated_at = excluded.source_updated_at,
               observed_at = excluded.observed_at,
               is_pulled = excluded.is_pulled
           WHERE (artifacts.source_updated_at, artifacts.observed_at)
               <= (excluded.source_updated_at, excluded.observed_at)
           RETURNING id""",
        (
            artifact_id(_SOURCE, work.source_id),
            _SOURCE,
            work.source_id,
            work.source_url,
            work.title,
            update.updated_at,
            observed_at,
            update.is_pulled,
        ),
    )
    row = await changed.fetchone()
    if row is None:
        return  # An overlapping run already saved a newer version of the same work.
    facts = {
        "display_name": work.title,
        "doi": work.doi,
        "publication_date": None
        if work.publication_date is None
        else work.publication_date.isoformat(),
        "primary_location.landing_page_url": work.landing_page_url,
        "is_pulled": update.is_pulled,
    }
    async with db.cursor() as cursor:
        await cursor.executemany(
            """INSERT INTO evidence (
                   artifact_id, source_url, source_field, value, observed_at,
                   source_updated_at, extraction_method
               ) VALUES (%s, %s, %s, %s, %s, %s, 'openalex_api')
               ON CONFLICT (artifact_id, activity_id, relation_id, source_url, source_field)
               DO UPDATE SET value = excluded.value, observed_at = excluded.observed_at,
                   source_updated_at = excluded.source_updated_at""",
            [
                (
                    row["id"],
                    work.source_url,
                    field,
                    Jsonb(value),
                    observed_at,
                    update.updated_at,
                )
                for field, value in facts.items()
            ],
        )


async def _ingest_pages(
    db: AsyncConnection[DictRow],
    connector: OpenAlexClient,
    run: IngestionRun,
    max_pages: int,
) -> IngestionRun:
    seen: set[str] = set()
    for page_index in range(max_pages):
        requested = run.next_cursor
        if requested is None:
            break
        seen.add(requested)
        try:
            page = await connector.updated_works(
                query=run.query,
                since=run.window_start,
                through=run.window_end,
                cursor=requested,
            )
            if page.next_cursor in seen:
                raise SyncError("repeated_cursor")
            async with db.transaction():
                observed_at = datetime.now(UTC)
                blocked: set[str] = set()
                if page.items:
                    await lock_ingestion(db)
                    blocked = await held_ids(
                        db,
                        _SOURCE,
                        [update.work.source_id for update in page.items],
                    )
                for update in sorted(page.items, key=lambda item: item.work.source_id):
                    if update.work.source_id not in blocked:
                        await _upsert_work(db, update, observed_at)
                status = (
                    "completed"
                    if page.next_cursor is None
                    else "paused"
                    if page_index == max_pages - 1
                    else "running"
                )
                checkpoint = await db.execute(
                    """UPDATE ingestion_runs SET status = %s, pages = pages + 1,
                           records_seen = records_seen + %s, next_cursor = %s,
                           last_successful_cursor = %s, updated_at = now()
                       WHERE id = %s RETURNING *""",
                    (status, len(page.items), page.next_cursor, requested, run.id),
                )
                run = IngestionRun.model_validate(await checkpoint.fetchone())
        except (SyncError, psycopg.Error) as exc:
            code = str(exc) if isinstance(exc, SyncError) else "storage_error"
            failed = await db.execute(
                """UPDATE ingestion_runs SET status = 'failed', error_code = %s, updated_at = now()
                   WHERE id = %s RETURNING *""",
                (code, run.id),
            )
            return IngestionRun.model_validate(await failed.fetchone())
    return run


async def ingest_openalex(
    db: AsyncConnection[DictRow],
    connector: OpenAlexClient,
    *,
    query: str,
    since: date | None = None,
    through: date | None = None,
    max_pages: int = 10,
    restart_window: bool = False,
) -> IngestionRun:
    query = query.strip()
    if not 2 <= len(query) <= 200 or any(ord(char) < 32 for char in query):
        raise IngestionConfigurationError(
            "query must be 2 to 200 characters without control characters"
        )
    if not 1 <= max_pages <= 100:
        raise IngestionConfigurationError("--max-pages must be between 1 and 100")
    key = f"{_SOURCE}:{query}"
    lock = await db.execute(
        "SELECT pg_try_advisory_lock(hashtextextended(%s, 0)) AS locked", (key,)
    )
    locked = await lock.fetchone()
    if not locked or not locked["locked"]:
        raise IngestionConfigurationError(
            "another worker is already ingesting this query"
        )
    try:
        run = await _prepare_run(db, query, since, through, restart_window)
        return await _ingest_pages(db, connector, run, max_pages)
    finally:
        if not db.closed:
            await db.execute(
                "SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (key,)
            )
