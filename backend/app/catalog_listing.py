"""Operator-managed holds that survive automatic catalog refreshes."""

import re
from typing import get_args

from psycopg import AsyncConnection
from psycopg.rows import DictRow

from app.connectors.artifacts import HubKind
from app.connectors.huggingface import HUB_REPOSITORY_NAME
from app.connectors.openalex import WORK_ID
from app.database import connect, database_url

_LISTING_LOCK = 7649372211836


def valid_listing_id(source: str, identifier: str) -> bool:
    if source == "openalex":
        return WORK_ID.fullmatch(identifier) is not None
    if source == "github":
        return (
            re.fullmatch(r"[1-9][0-9]{0,18}", identifier) is not None
            and int(identifier) < 2**63
        )
    if source == "huggingface":
        kind, _, name = identifier.partition(":")
        return (
            kind in get_args(HubKind)
            and HUB_REPOSITORY_NAME.fullmatch(name) is not None
        )
    return False


async def lock_ingestion(db: AsyncConnection[DictRow]) -> None:
    """Take the shared side of the listing lock inside a page transaction."""
    await db.execute("SELECT pg_advisory_xact_lock_shared(%s)", (_LISTING_LOCK,))


async def held_ids(
    db: AsyncConnection[DictRow], source: str, identifiers: list[str]
) -> set[str]:
    cursor = await db.execute(
        """SELECT source_native_id FROM catalog_listing_holds
           WHERE source = %s AND source_native_id = ANY(%s)""",
        (source, identifiers),
    )
    return {row["source_native_id"] for row in await cursor.fetchall()}


async def held_live_ids(source: str, identifiers: list[str]) -> set[str]:
    url = database_url()
    if not url or not identifiers:
        return set()
    async with await connect(url) as db:
        return await held_ids(db, source, identifiers)


async def hold_listing(
    db: AsyncConnection[DictRow], source: str, identifier: str
) -> bool:
    """Remove indexed metadata and keep later ingestion from recreating it."""
    async with db.transaction():
        await db.execute("SELECT pg_advisory_xact_lock(%s)", (_LISTING_LOCK,))
        await db.execute(
            """INSERT INTO catalog_listing_holds (source, source_native_id)
               VALUES (%s, %s) ON CONFLICT DO NOTHING""",
            (source, identifier),
        )
        removed = await db.execute(
            "DELETE FROM artifacts WHERE source = %s AND source_native_id = %s",
            (source, identifier),
        )
    return removed.rowcount > 0


async def release_listing(
    db: AsyncConnection[DictRow], source: str, identifier: str
) -> bool:
    async with db.transaction():
        await db.execute("SELECT pg_advisory_xact_lock(%s)", (_LISTING_LOCK,))
        removed = await db.execute(
            "DELETE FROM catalog_listing_holds WHERE source = %s AND source_native_id = %s",
            (source, identifier),
        )
    return removed.rowcount > 0
