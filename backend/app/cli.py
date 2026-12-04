"""Run schema migrations or ingest bounded provider metadata."""

import argparse
import asyncio
import json
import os
import sys
from datetime import date
from uuid import UUID

import httpx
import psycopg

from app.catalog_listing import hold_listing, release_listing, valid_listing_id
from app.connectors.artifacts import ARTIFACT_KINDS
from app.connectors.http import MetadataThrottled, MetadataUnavailable
from app.connectors.openalex import OPENALEX_API, OpenAlexClient
from app.connectors.public import metadata_http
from app.database import connect, database_url, migrate
from app.ingestion import IngestionConfigurationError, ingest_openalex
from app.profile_claims import pending_claims, review_claim
from app.profile_moderation import pending_reports, release_profile_hold, resolve_report
from app.profile_store import purge_expired_profile_state
from app.public_catalog import purge_expired_public, refresh_public_catalog
from app.related import SOURCES
from app.related_store import review_relation
from app.status import read_catalog_status
from app.telemetry import (
    TelemetryConfigurationError,
    bind_metrics,
    ingestion_run,
    telemetry_runtime,
)


async def _run(args: argparse.Namespace) -> int:
    url = database_url()
    if not url:
        raise IngestionConfigurationError("set ATLAS_DATABASE_URL")
    if args.command == "migrate":
        async with await connect(url) as db:
            await migrate(db)
        print("Atlas schema is up to date")
        return 0
    if args.command == "status":
        async with await connect(url) as db:
            current = await read_catalog_status(db)
        print(current.model_dump_json(indent=2))
        return 0
    if args.command in {"hold-listing", "release-listing"}:
        async with await connect(url) as db:
            if args.command == "hold-listing":
                removed = await hold_listing(db, args.source, args.source_id)
                result = {"held": True, "removed_from_index": removed}
            else:
                released = await release_listing(db, args.source, args.source_id)
                result = {"held": False, "released": released}
        print(json.dumps(result))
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
    if args.command == "purge-profile-state":
        async with await connect(url) as db:
            print(json.dumps(await purge_expired_profile_state(db)))
        return 0
    if args.command in {
        "profile-reports",
        "review-profile-report",
        "restore-profile",
        "profile-claims",
        "review-profile-claim",
    }:
        return await _moderate_profiles(args, url)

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


async def _moderate_profiles(args: argparse.Namespace, url: str) -> int:
    async with await connect(url) as db:
        if args.command in {"profile-reports", "profile-claims"}:
            if not 1 <= args.limit <= 100:
                raise IngestionConfigurationError("--limit must be between 1 and 100")
            result = (
                await pending_reports(db, args.limit)
                if args.command == "profile-reports"
                else await pending_claims(db, args.limit)
            )
        elif args.command == "review-profile-report":
            result = await resolve_report(db, args.report_id, args.decision)
            if result is None:
                raise IngestionConfigurationError("Pending profile report not found")
        elif args.command == "review-profile-claim":
            result = await review_claim(db, args.claim_id, args.decision)
            if result is None:
                raise IngestionConfigurationError(
                    "Claim is no longer pending or eligible for this decision"
                )
        else:
            if not await release_profile_hold(db, args.profile_id):
                raise IngestionConfigurationError("Hidden profile not found")
            result = {"profile_id": args.profile_id, "moderation_hidden": False}
    print(json.dumps(result, default=str))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="atlas")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="apply PostgreSQL migrations")
    commands.add_parser(
        "status", help="show aggregate source freshness and last OpenAlex sync"
    )
    dashboard = commands.add_parser(
        "status-dashboard", help="serve the catalog status page on 127.0.0.1"
    )
    dashboard.add_argument("--port", type=int, default=8041)
    for name, help_text in (
        ("hold-listing", "remove an artifact and prevent automatic republication"),
        ("release-listing", "allow a future refresh to index an artifact again"),
    ):
        listing = commands.add_parser(name, help=help_text)
        listing.add_argument("source", choices=SOURCES)
        listing.add_argument("source_id")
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
    commands.add_parser(
        "purge-profile-state",
        help="remove expired profile sessions, sign-in challenges and reports",
    )
    reports = commands.add_parser(
        "profile-reports", help="list pending public profile reports"
    )
    reports.add_argument("--limit", type=int, default=20)
    profile_review = commands.add_parser(
        "review-profile-report", help="resolve a report and optionally hide a profile"
    )
    profile_review.add_argument("report_id", type=UUID)
    profile_review.add_argument("--decision", choices=("dismiss", "hide"), required=True)
    restore = commands.add_parser("restore-profile", help="lift a profile moderation hold")
    restore.add_argument("profile_id", type=UUID)
    claims = commands.add_parser(
        "profile-claims", help="list pending public repository claims"
    )
    claims.add_argument("--limit", type=int, default=20)
    claim_review = commands.add_parser(
        "review-profile-claim", help="approve or reject a pending repository claim"
    )
    claim_review.add_argument("claim_id", type=UUID)
    claim_review.add_argument("--decision", choices=("approved", "rejected"), required=True)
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
    args = parser.parse_args()
    if args.command == "status-dashboard" and not 1 <= args.port <= 65535:
        dashboard.error("--port must be between 1 and 65535")
    if args.command in {"hold-listing", "release-listing"} and not valid_listing_id(
        args.source, args.source_id
    ):
        parser.error("use the exact source_id returned by the selected provider")
    try:
        if args.command == "status-dashboard":
            if not database_url():
                raise IngestionConfigurationError("set ATLAS_DATABASE_URL")
            import uvicorn

            uvicorn.run(
                "app.status_dashboard:app",
                host="127.0.0.1",
                port=args.port,
                access_log=False,
                proxy_headers=False,
            )
            return 0
        if args.command in {"ingest-public", "ingest-openalex"}:
            source = (
                "openalex"
                if args.command == "ingest-openalex"
                else ("github" if args.kind == "repository" else "huggingface")
            )
            with (
                telemetry_runtime("ingestion") as metrics,
                bind_metrics(metrics),
                ingestion_run(source) as finish,
            ):
                try:
                    result = asyncio.run(_run(args))
                except MetadataThrottled:
                    finish("throttled")
                    raise
                except Exception:
                    finish("failed")
                    raise
                finish("completed" if result == 0 else "failed")
                return result
        return asyncio.run(_run(args))
    except (IngestionConfigurationError, TelemetryConfigurationError) as exc:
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
