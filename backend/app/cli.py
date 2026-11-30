"""Run schema migrations or ingest one bounded OpenAlex batch."""

import argparse
import asyncio
import os
import sys
from datetime import date

import httpx
import psycopg

from app.connectors.openalex import OPENALEX_API, OpenAlexClient
from app.database import connect, database_url, migrate
from app.ingestion import IngestionConfigurationError, ingest_openalex


async def _run(args: argparse.Namespace) -> int:
    url = database_url()
    if not url:
        raise IngestionConfigurationError("set ATLAS_DATABASE_URL")
    if args.command == "migrate":
        async with await connect(url) as db:
            await migrate(db)
        print("Atlas schema is up to date")
        return 0

    key = os.environ.get("OPENALEX_API_KEY")
    if not key or any(not 33 <= ord(char) <= 126 for char in key):
        raise IngestionConfigurationError(
            "set OPENALEX_API_KEY to a key with OpenAlex sync access"
        )
    async with (
        await connect(url) as db,
        httpx.AsyncClient(
            base_url=OPENALEX_API,
            timeout=15,
            follow_redirects=False,
            headers={
                "Authorization": f"Bearer {key}",
                "User-Agent": "Global-AI-Activity-Atlas/0.1",
            },
        ) as client,
    ):
        result = await ingest_openalex(
            db,
            OpenAlexClient(client),
            query=args.query,
            since=args.since,
            through=args.through,
            max_pages=args.max_pages,
            restart_window=args.restart_window,
        )
    print(result.model_dump_json())
    if result.error_code == "sync_access_denied":
        print(
            "OpenAlex refused sync access. Check the key and its plan.", file=sys.stderr
        )
    return 1 if result.status == "failed" else 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="atlas")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="apply PostgreSQL migrations")
    ingest = commands.add_parser(
        "ingest-openalex", help="start or resume a bounded update window"
    )
    ingest.add_argument("--query", required=True, help="OpenAlex search query to track")
    ingest.add_argument(
        "--since", type=date.fromisoformat, help="first UTC date (YYYY-MM-DD)"
    )
    ingest.add_argument(
        "--through", type=date.fromisoformat, help="last UTC date (YYYY-MM-DD)"
    )
    ingest.add_argument("--max-pages", type=int, default=10)
    ingest.add_argument(
        "--restart-window",
        action="store_true",
        help="replay an unfinished window from its start",
    )
    try:
        return asyncio.run(_run(parser.parse_args()))
    except IngestionConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except psycopg.Error:
        print(
            "PostgreSQL operation failed; verify the database connection and migrations.",
            file=sys.stderr,
        )
        return 1
    except KeyboardInterrupt:
        print(
            "interrupted; rerun the query to resume from the last completed page",
            file=sys.stderr,
        )
        return 130
