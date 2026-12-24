"""Exercise plan validation and cycle reporting without a database."""

import asyncio
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.connectors.http import MetadataThrottled, MetadataUnavailable
from app.ingestion import IngestionConfigurationError
from app.maintenance import (
    OpenAlexTarget,
    Plan,
    PublicTarget,
    cycle_exit_code,
    load_plan,
    run_cycle,
)


def write_plan(text: str) -> Path:
    handle = tempfile.NamedTemporaryFile(
        "w", suffix=".toml", delete=False, encoding="utf-8"
    )
    with handle:
        handle.write(text)
    return Path(handle.name)


class PlanTests(unittest.TestCase):
    def test_defaults_and_empty_plan(self) -> None:
        self.assertEqual(load_plan(write_plan("")), Plan(public=(), openalex=()))
        plan = load_plan(
            write_plan(
                '[[openalex]]\nquery = "agent security"\n'
                '[[public]]\nkind = "model"\nquery = "retrieval"\n'
            )
        )
        self.assertEqual(plan.openalex, (OpenAlexTarget("agent security", 3),))
        self.assertEqual(plan.public, (PublicTarget("model", "retrieval", 10),))

    def test_invalid_plans_are_rejected(self) -> None:
        for text in (
            "[[public]]\nkind = 'paper'\nquery = 'x'\n",
            "[[public]]\nkind = 'model'\nquery = 'x'\nlimit = 21\n",
            "[[public]]\nkind = 'model'\nquery = 'x'\nlimit = true\n",
            "[[openalex]]\nquery = 'x'\nmax_pages = 0\n",
            "[[openalex]]\nquery = '  '\n",
            "[[openalex]]\nquery = 'x'\nextra = 1\n",
            "[[other]]\nquery = 'x'\n",
            "not toml [",
        ):
            with (
                self.subTest(text=text),
                self.assertRaises(IngestionConfigurationError),
            ):
                load_plan(write_plan(text))
        with self.assertRaises(IngestionConfigurationError):
            load_plan(Path("/nonexistent/atlas-plan.toml"))


@asynccontextmanager
async def _unused_http(kind):
    yield object()


@asynccontextmanager
async def _unused_openalex():
    yield object()


class CycleTests(unittest.TestCase):
    def run_cycle(
        self, plan: Plan, refresh: AsyncMock, ingest: AsyncMock | None = None
    ):
        with (
            patch("app.maintenance.purge_expired_public", AsyncMock(return_value=2)),
            patch("app.maintenance.refresh_public_catalog", refresh),
            patch("app.maintenance.ingest_openalex", ingest or AsyncMock()),
        ):
            return asyncio.run(
                run_cycle(object(), plan, _unused_http, _unused_openalex)
            )

    def test_empty_plan_only_purges(self) -> None:
        results = self.run_cycle(Plan((), ()), AsyncMock())
        self.assertEqual(
            results, [{"target": "purge", "status": "success", "expired": 2}]
        )
        self.assertEqual(cycle_exit_code(results), 0)

    def test_throttled_provider_is_skipped_for_the_rest_of_the_cycle(self) -> None:
        refresh = AsyncMock(side_effect=[MetadataThrottled(60)])
        plan = Plan(
            (
                PublicTarget("repository", "secret query one", 5),
                PublicTarget("repository", "secret query two", 5),
            ),
            (),
        )
        results = self.run_cycle(plan, refresh)
        self.assertEqual(refresh.await_count, 1)
        self.assertEqual(
            [item["status"] for item in results], ["success", "cooldown", "cooldown"]
        )
        self.assertEqual(cycle_exit_code(results), 1)
        self.assertNotIn("secret", str(results))

    def test_failure_does_not_stop_later_targets(self) -> None:
        refresh = AsyncMock(
            side_effect=[
                MetadataUnavailable(),
                type("Refresh", (), {"indexed": 4})(),
            ]
        )
        plan = Plan(
            (PublicTarget("model", "a", 1), PublicTarget("dataset", "b", 1)), ()
        )
        results = self.run_cycle(plan, refresh)
        self.assertEqual(
            [item["status"] for item in results], ["success", "failed", "success"]
        )
        self.assertEqual(cycle_exit_code(results), 1)

    def test_openalex_statuses(self) -> None:
        runs = [
            type("Run", (), {"status": status})()
            for status in ("completed", "paused", "failed")
        ]
        plan = Plan((), tuple(OpenAlexTarget(f"query {i}", 1) for i in range(3)))
        results = self.run_cycle(plan, AsyncMock(), AsyncMock(side_effect=runs))
        self.assertEqual(
            [item["status"] for item in results[1:]], ["success", "paused", "failed"]
        )

    def test_missing_openalex_key_fails_every_openalex_target(self) -> None:
        @asynccontextmanager
        async def missing_key():
            raise IngestionConfigurationError("set OPENALEX_API_KEY")
            yield

        plan = Plan((), (OpenAlexTarget("one", 1), OpenAlexTarget("two", 1)))
        with patch("app.maintenance.purge_expired_public", AsyncMock(return_value=0)):
            results = asyncio.run(run_cycle(object(), plan, _unused_http, missing_key))
        self.assertEqual(
            [item["status"] for item in results], ["success", "failed", "failed"]
        )


if __name__ == "__main__":
    unittest.main()
