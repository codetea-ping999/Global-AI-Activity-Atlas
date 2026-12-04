"""Run schema migrations or ingest bounded provider metadata."""

import argparse
import asyncio
import json
import os
import sys
from datetime import date

import httpx
import psycopg

from app.connectors.artifacts import ARTIFACT_KINDS
from app.connectors.http import MetadataThrottled, MetadataUnavailable
from app.connectors.openalex import OPENALEX_API, OpenAlexClient
from app.connectors.public import metadata_http
from app.database import connect, database_url, migrate
from app.ingestion import IngestionConfigurationError, ingest_openalex
from app.public_catalog import purge_expired_public, refresh_public_catalog
from app.related import SOURCES
from app.related_store import review_relation


async def _run(args: argparse.Namespace) -> int:
    url = database_url()
    if not url:
        raise IngestionConfigurationError("set ATLAS_DATABASE_URL")
    if args.command == "migrate":
        async with await connect(url) as db:
            await migrate(db)
        print("Atlas schema is up to date")
        return 0
    if args.command == "purge-public":
        async with await connect(url) as db:
            print(json.dumps({"expired": await purge_expired_public(db)}))
        return 0
    if args.command == "ingest-public":
        async with await connect(url) as db, metadata_http(args.kind) as http:
            result = await refresh_public_catalog(
                db, http, args.kind, args.query, args.limit
            )
        print(result.model_dump_json())
        return 0
    if args.command == "review-relation":
        subject, target = tuple(args.subject), tuple(args.target)
        if subject[0] not in SOURCES or target[0] not in SOURCES:
            raise IngestionConfigurationError(
                "Use openalex, github, or huggingface as the source"
            )
        try:
            async with await connect(url) as db:
                review = await review_relation(
                    db, subject, target, args.relation, args.status, args.note
                )
        except ValueError as exc:
            raise IngestionConfigurationError(str(exc)) from exc
        print(json.dumps(review, default=str))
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
    commands.add_parser(
        "purge-public", help="delete expired public metadata and its evidence"
    )
    public = commands.add_parser(
        "ingest-public", help="index one page of public metadata"
    )
    public.add_argument("--kind", choices=ARTIFACT_KINDS, required=True)
    public.add_argument("--query", required=True)
    public.add_argument("--limit", type=int, default=10)
    review = commands.add_parser(
        "review-relation", help="confirm or reject a suggested relation"
    )
    review.add_argument("--subject", nargs=2, required=True, metavar=("SOURCE", "ID"))
    review.add_argument("--target", nargs=2, required=True, metavar=("SOURCE", "ID"))
    review.add_argument(
        "--relation",
        required=True,
        choices=["same_artifact", "similar_goal", "complementary"],
    )
    review.add_argument("--status", required=True, choices=["confirmed", "rejected"])
    review.add_argument("--note", required=True)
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
    except MetadataThrottled as exc:
        print(
            f"Metadata provider rate limited; retry after {exc.retry_after} seconds.",
            file=sys.stderr,
        )
        return 1
    except MetadataUnavailable:
        print("Metadata provider is unavailable.", file=sys.stderr)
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
