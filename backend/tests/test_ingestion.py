"""Exercise real PostgreSQL transactions with synthetic OpenAlex pages."""

import os
import unittest
from datetime import date
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from app.connectors.openalex import OPENALEX_API, OpenAlexClient
from app.database import connect, migrate
from app.ingestion import IngestionConfigurationError, ingest_openalex
from app.main import app
from app.stored_research import read_work
from psycopg import sql
from psycopg.conninfo import make_conninfo

TEST_URL = os.environ.get("ATLAS_TEST_DATABASE_URL")
START = date(2026, 1, 1)
END = date(2026, 1, 5)
QUERY = "agent security"


def work(
    native_id: str,
    title: str,
    *,
    updated: str = "2026-01-02T03:00:00.123456",
    pulled: bool = False,
) -> dict[str, object]:
    return {
        "id": f"https://openalex.org/{native_id}",
        "display_name": title,
        "updated_date": updated,
        "publication_date": "2021-02-03",
        "doi": "https://doi.org/10.1000/same-fixture",
        "primary_location": {"landing_page_url": "https://example.org/paper"},
        "is_pulled": pulled,
    }


def page(*items: dict[str, object], following: str | None = None) -> httpx.Response:
    return httpx.Response(
        200, json={"meta": {"next_cursor": following}, "results": items}
    )


@unittest.skipUnless(
    TEST_URL, "set ATLAS_TEST_DATABASE_URL to a disposable PostgreSQL database"
)
class IngestionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        assert TEST_URL is not None
        schema = f"atlas_test_{uuid4().hex}"
        admin = await connect(TEST_URL)
        self.addAsyncCleanup(admin.close)
        identifier = sql.Identifier(schema)
        await admin.execute(sql.SQL("CREATE SCHEMA {}").format(identifier))
        self.addAsyncCleanup(
            admin.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(identifier)
        )
        self.url = make_conninfo(TEST_URL, options=f"-c search_path={schema}")
        self.db = await connect(self.url)
        self.addAsyncCleanup(self.db.close)
        await migrate(self.db)
        await migrate(self.db)

    async def test_failure_resume_idempotency_and_public_evidence(self) -> None:
        calls = []
        retry_sleep = AsyncMock()

        def fail_second(request: httpx.Request) -> httpx.Response:
            params = request.url.params
            self.assertEqual(
                params["filter"],
                "from_updated_date:2026-01-01,to_updated_date:2026-01-05",
            )
            self.assertEqual(params["corpus"], "all")
            self.assertEqual(params["include_pulled"], "true")
            calls.append(params["cursor"])
            if params["cursor"] == "*":
                return page(
                    work("W1", "First"), work("W2", "Second"), following="second"
                )
            return httpx.Response(
                503, json={"secret": "do not store upstream error payloads"}
            )

        async with httpx.AsyncClient(
            base_url=OPENALEX_API, transport=httpx.MockTransport(fail_second)
        ) as http:
            failed = await ingest_openalex(
                self.db,
                OpenAlexClient(http, sleep=retry_sleep),
                query=QUERY,
                since=START,
                through=END,
            )
        self.assertEqual(calls, ["*", "second", "second", "second"])
        self.assertEqual(retry_sleep.await_count, 2)
        self.assertEqual(failed.status, "failed")
        self.assertEqual(failed.error_code, "upstream_unavailable")
        self.assertEqual(failed.last_successful_cursor, "*")
        self.assertEqual(failed.next_cursor, "second")
        self.assertEqual(
            await self.count("artifacts"), 2
        )  # Shared DOI cannot merge IDs.

        def resume(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.params["cursor"], "second")
            self.assertIn("to_updated_date:2026-01-05", request.url.params["filter"])
            return page(
                work("W1", "Corrected title", updated="2026-01-04T08:00:00"),
                work("W2", "Withdrawn", updated="2026-01-05T09:00:00", pulled=True),
            )

        async with httpx.AsyncClient(
            base_url=OPENALEX_API, transport=httpx.MockTransport(resume)
        ) as http:
            completed = await ingest_openalex(
                self.db, OpenAlexClient(http), query=QUERY
            )
        self.assertEqual(
            (completed.id, completed.pages, completed.records_seen), (failed.id, 2, 4)
        )
        self.assertEqual(completed.status, "completed")
        self.assertIsNone(completed.next_cursor)
        self.assertIsNone(completed.error_code)
        self.assertEqual(await self.count("artifacts"), 2)
        self.assertEqual(await self.count("evidence"), 10)

        # Replay old observations from another tracked query without regressing current evidence.
        async with httpx.AsyncClient(
            base_url=OPENALEX_API,
            transport=httpx.MockTransport(
                lambda request: page(work("W1", "Old"), work("W2", "Old"))
            ),
        ) as http:
            other = await ingest_openalex(
                self.db, OpenAlexClient(http), query="rag", since=START, through=END
            )
        self.assertNotEqual(completed.id, other.id)
        self.assertEqual(other.status, "completed")
        self.assertEqual(await self.count("artifacts"), 2)
        self.assertEqual(await self.count("evidence"), 10)

        with patch.dict(os.environ, {"ATLAS_DATABASE_URL": self.url}):
            async with httpx.AsyncClient(
                base_url="http://atlas.test", transport=httpx.ASGITransport(app=app)
            ) as http:
                response = await http.get("/api/v1/research/stored/W1")
                hidden = await http.get("/api/v1/research/stored/W2")
        self.assertEqual(response.status_code, 200)
        facts = {fact["source_field"]: fact for fact in response.json()["facts"]}
        self.assertEqual(facts["display_name"]["value"], "Corrected title")
        self.assertEqual(hidden.status_code, 404)
        for fact in facts.values():
            self.assertEqual(fact["source_url"], "https://openalex.org/W1")
            self.assertEqual(fact["source_updated_at"], "2026-01-04T08:00:00Z")
            self.assertTrue(fact["observed_at"])

    async def test_page_rollback_keeps_last_cursor(self) -> None:
        await self.db.execute(
            """ALTER TABLE evidence ADD CONSTRAINT reject_fixture
               CHECK (value <> '"Reject fixture"'::jsonb)"""
        )
        async with httpx.AsyncClient(
            base_url=OPENALEX_API,
            transport=httpx.MockTransport(
                lambda request: page(work("W1", "First"), work("W2", "Reject fixture"))
            ),
        ) as http:
            connector = OpenAlexClient(http)
            run = await ingest_openalex(
                self.db, connector, query=QUERY, since=START, through=END
            )
            self.assertEqual(run.status, "failed")
            self.assertEqual(run.error_code, "storage_error")
            self.assertEqual(run.next_cursor, "*")
            self.assertIsNone(run.last_successful_cursor)
            self.assertEqual(run.pages, 0)
            self.assertEqual(await self.count("artifacts"), 0)
            self.assertEqual(await self.count("evidence"), 0)
            await self.db.execute("ALTER TABLE evidence DROP CONSTRAINT reject_fixture")
            recovered = await ingest_openalex(self.db, connector, query=QUERY)
        self.assertEqual(recovered.id, run.id)
        self.assertEqual(recovered.status, "completed")
        self.assertEqual(await self.count("artifacts"), 2)

    async def test_budget_pause_resumes_and_next_window_overlaps(self) -> None:
        requested = []

        def respond(request: httpx.Request) -> httpx.Response:
            params = request.url.params
            requested.append((params["cursor"], params["filter"]))
            if len(requested) == 1:
                return page(work("W1", "First"), following="second")
            return page()

        async with httpx.AsyncClient(
            base_url=OPENALEX_API, transport=httpx.MockTransport(respond)
        ) as http:
            connector = OpenAlexClient(http)
            paused = await ingest_openalex(
                self.db, connector, query=QUERY, since=START, through=END, max_pages=1
            )
            self.assertEqual(paused.status, "paused")
            self.assertEqual(len(requested), 1)
            with self.assertRaisesRegex(IngestionConfigurationError, "saved window"):
                await ingest_openalex(
                    self.db, connector, query=QUERY, through=date(2026, 1, 6)
                )
            completed = await ingest_openalex(self.db, connector, query=QUERY)
            later = await ingest_openalex(
                self.db, connector, query=QUERY, through=date(2026, 1, 6)
            )
        self.assertEqual(completed.id, paused.id)
        self.assertEqual(requested[1], ("second", requested[0][1]))
        self.assertNotEqual(later.id, completed.id)
        self.assertEqual(later.window_start, date(2026, 1, 4))
        self.assertEqual(
            requested[2],
            ("*", "from_updated_date:2026-01-04,to_updated_date:2026-01-06"),
        )

    async def test_lock_for_one_query_does_not_block_another(self) -> None:
        await self.db.execute(
            "SELECT pg_advisory_lock(hashtextextended(%s, 0))", (f"openalex:{QUERY}",)
        )
        async with (
            await connect(self.url) as other,
            httpx.AsyncClient(
                base_url=OPENALEX_API, transport=httpx.MockTransport(lambda _: page())
            ) as http,
        ):
            connector = OpenAlexClient(http)
            with self.assertRaisesRegex(IngestionConfigurationError, "another worker"):
                await ingest_openalex(
                    other, connector, query=QUERY, since=START, through=END
                )
            isolated = await ingest_openalex(
                other, connector, query="rag", since=START, through=END
            )
        self.assertEqual(isolated.status, "completed")
        self.assertIsNone(await read_work(self.db, "W404"))

    async def test_expired_cursor_can_replay_without_erasing_the_previous_run(
        self,
    ) -> None:
        calls = []

        def respond(request: httpx.Request) -> httpx.Response:
            cursor = request.url.params["cursor"]
            calls.append(cursor)
            if len(calls) == 1:
                return page(work("W1", "First"), following="expired")
            if cursor == "expired":
                return httpx.Response(400)
            return page(work("W1", "First"), work("W2", "Second"))

        async with httpx.AsyncClient(
            base_url=OPENALEX_API, transport=httpx.MockTransport(respond)
        ) as http:
            connector = OpenAlexClient(http)
            failed = await ingest_openalex(
                self.db, connector, query=QUERY, since=START, through=END
            )
            recovered = await ingest_openalex(
                self.db, connector, query=QUERY, restart_window=True
            )
        self.assertEqual(calls, ["*", "expired", "*"])
        self.assertEqual(failed.last_successful_cursor, "*")
        self.assertEqual(failed.error_code, "upstream_rejected")
        self.assertEqual(recovered.status, "completed")
        self.assertNotEqual(recovered.id, failed.id)
        self.assertEqual(await self.count("ingestion_runs"), 2)
        self.assertEqual(await self.count("artifacts"), 2)

    async def count(self, table: str) -> int:
        cursor = await self.db.execute(
            sql.SQL("SELECT count(*) AS total FROM {}").format(sql.Identifier(table))
        )
        row = await cursor.fetchone()
        assert row is not None
        return row["total"]
