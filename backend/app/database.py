"""PostgreSQL connection and schema migration helpers."""

import os
from importlib.resources import files

from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row


def database_url() -> str | None:
    return os.environ.get("ATLAS_DATABASE_URL")


async def connect(url: str) -> AsyncConnection[DictRow]:
    return await AsyncConnection.connect(
        url, row_factory=dict_row, autocommit=True, connect_timeout=5
    )


async def migrate(connection: AsyncConnection[DictRow]) -> None:
    async with connection.transaction():
        await connection.execute("SELECT pg_advisory_xact_lock(7649372211831)")
        await connection.execute(
            "CREATE TABLE IF NOT EXISTS atlas_schema_migrations (version text PRIMARY KEY)"
        )
        migrations = sorted(
            files("app").joinpath("migrations").iterdir(), key=lambda file: file.name
        )
        for migration in migrations:
            if not migration.name.endswith(".sql"):
                continue
            cursor = await connection.execute(
                "SELECT version FROM atlas_schema_migrations WHERE version = %s",
                (migration.name,),
            )
            if await cursor.fetchone():
                continue
            await connection.execute(migration.read_text(encoding="utf-8"))
            await connection.execute(
                "INSERT INTO atlas_schema_migrations (version) VALUES (%s)",
                (migration.name,),
            )
