"""Measure concurrent Atlas index reads on a disposable, synthetic PostgreSQL schema."""

import argparse
import asyncio
import json
import math
import os
from collections import Counter
from datetime import UTC, datetime
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

import httpx
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from psycopg import sql
from psycopg.conninfo import make_conninfo
from test_ingestion import END, START, page, work

from app.connectors.artifacts import ArtifactSearchResult, PublicArtifact
from app.connectors.openalex import OPENALEX_API, OpenAlexClient
from app.database import connect, migrate
from app.ingestion import ingest_openalex
from app.main import app
from app.public_catalog import save_public_page
from app.telemetry import AtlasMetrics

_QUERY = "atlas synthetic index"
_ROUTES = {
    "/api/v1/research/indexed/search": {"q": _QUERY, "limit": "5"},
    "/api/v1/artifacts/repository/indexed/search": {"q": _QUERY, "limit": "5"},
    "/api/v1/relations/suggestions": {"source": "openalex", "id": "W1", "limit": "5"},
}


async def _seed(url: str, scale: int) -> None:
    papers = [
        {
            **work(f"W{number}", f"{_QUERY} paper {number}"),
            "doi": f"https://doi.org/10.1000/atlas-fixture-{number}",
        }
        for number in range(1, 48 * scale + 1)
    ]
    repositories = [
        PublicArtifact(
            source="github",
            kind="repository",
            source_id=str(number),
            source_url=f"https://github.com/atlas-fixture/repo-{number}",
            title=f"atlas-fixture/repo-{number}",
            purpose=f"{_QUERY} repository example",
            licenses=[],
            tags=[],
        )
        for number in range(1, 16 * scale + 1)
    ]
    def paper_page(request: httpx.Request) -> httpx.Response:
        cursor = request.url.params["cursor"]
        offset = 0 if cursor == "*" else int(cursor)
        end = offset + 48
        following = str(end) if end < len(papers) else None
        return page(*papers[offset:end], following=following)

    async with (
        await connect(url) as db,
        httpx.AsyncClient(
            base_url=OPENALEX_API,
            transport=httpx.MockTransport(paper_page),
        ) as http,
    ):
        await migrate(db)
        result = await ingest_openalex(
            db, OpenAlexClient(http), query=_QUERY, since=START, through=END, max_pages=scale
        )
        if result.status != "completed" or result.records_seen != len(papers):
            raise RuntimeError(
                "Synthetic index did not ingest the expected research records"
            )
        refreshed = await save_public_page(
            db,
            ArtifactSearchResult(
                query=_QUERY, source="github", kind="repository", items=repositories
            ),
            datetime.now(UTC),
        )
        if refreshed.indexed != len(repositories):
            raise RuntimeError(
                "Synthetic index did not ingest the expected repositories"
            )


async def _exercise(url: str, per_route: int, concurrency: int) -> dict:
    limiter = asyncio.Semaphore(concurrency)
    reader = InMemoryMetricReader()
    provider = MeterProvider(metric_readers=[reader], shutdown_on_exit=False)
    try:
        with (
            patch.dict(
                os.environ, {"ATLAS_DATABASE_URL": url, "ATLAS_EMBED_MODEL": ""}
            ),
            patch.object(
                app.state,
                "atlas_metrics",
                AtlasMetrics(provider.get_meter("atlas")),
                create=True,
            ),
        ):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                base_url="http://atlas.test",
            ) as client:

                async def hit(
                    path: str, params: dict[str, str]
                ) -> tuple[str, str, float]:
                    async with limiter:
                        start = perf_counter()
                        try:
                            async with asyncio.timeout(10):
                                response = await client.get(path, params=params)
                        except TimeoutError:
                            status = "timeout"
                        else:
                            status = str(response.status_code)
                            if response.status_code == 200 and not response.json().get(
                                "items"
                            ):
                                status = "empty"
                        return path, status, (perf_counter() - start) * 1000

                start = perf_counter()
                samples = await asyncio.gather(
                    *(
                        hit(path, params)
                        for _ in range(per_route)
                        for path, params in _ROUTES.items()
                    )
                )
                elapsed = perf_counter() - start

        counts = reader.get_metrics_data()
        assert counts is not None
        observed = sum(
            point.value
            for resource in counts.resource_metrics
            for scope in resource.scope_metrics
            for metric in scope.metrics
            if metric.name == "atlas.http.requests"
            for point in metric.data.data_points
        )
        routes = {}
        for path in _ROUTES:
            results = [(status, ms) for route, status, ms in samples if route == path]
            times = sorted(ms for _, ms in results)
            routes[path] = {
                "outcomes": dict(Counter(status for status, _ in results)),
                **{
                    f"p{int(percentile * 100)}_ms": round(
                        times[math.ceil(percentile * per_route) - 1], 2
                    )
                    for percentile in (0.50, 0.95, 0.99)
                },
            }
        return {
            "concurrency": concurrency,
            "requests": len(samples),
            "recorded_requests": observed,
            "requests_per_second": round(len(samples) / elapsed, 2),
            "failures": sum(status != "200" for _, status, _ in samples),
            "routes": routes,
        }
    finally:
        provider.shutdown()


async def _run(database: str, per_route: int, concurrency: int, scale: int) -> dict:
    schema = f"atlas_load_{uuid4().hex}"
    identifier = sql.Identifier(schema)
    url = make_conninfo(database, options=f"-c search_path={schema}")
    async with await connect(database) as admin:
        await admin.execute(sql.SQL("CREATE SCHEMA {}").format(identifier))
        try:
            await _seed(url, scale)
            result = await _exercise(url, per_route, concurrency)
            return {"fixture_artifacts": 64 * scale, **result}
        finally:
            await admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(identifier))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--per-route", type=int, default=100)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--scale", type=int, default=1, choices=range(1, 101), metavar="1–100",
                        help="seed 64 artifacts per scale unit")
    args = parser.parse_args()
    if not (1 <= args.per_route <= 1000 and 1 <= args.concurrency <= 24):
        parser.error("set --per-route to 1–1000 and --concurrency to 1–24")
    database = os.environ.get("ATLAS_TEST_DATABASE_URL")
    if not database:
        parser.error("set ATLAS_TEST_DATABASE_URL to a disposable PostgreSQL database")
    result = asyncio.run(_run(database, args.per_route, args.concurrency, args.scale))
    print(json.dumps(result, indent=2))
    return int(
        result["failures"] != 0 or result["recorded_requests"] != result["requests"]
    )


if __name__ == "__main__":
    raise SystemExit(main())
