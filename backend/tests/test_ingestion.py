"""Exercise real PostgreSQL transactions with synthetic OpenAlex pages."""

import asyncio
import os
import unittest
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from psycopg import sql
from psycopg.conninfo import make_conninfo

from app.artifact_search import artifact_search
from app.catalog_listing import hold_listing, release_listing
from app.connectors.artifacts import ArtifactSearchResult, PublicArtifact
from app.connectors.http import MetadataHTTP, RequestBudget
from app.connectors.openalex import OPENALEX_API, OpenAlexClient
from app.database import connect, migrate
from app.ingestion import IngestionConfigurationError, ingest_openalex
from app.main import app, research_search
from app.public_catalog import (
    purge_expired_public,
    refresh_public_catalog,
    save_public_page,
)
from app.related_store import review_relation
from app.status_dashboard import app as status_app
from app.stored_research import read_work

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

    async def test_status_dashboard_shows_aggregates_without_source_content(self) -> None:
        with patch.dict(os.environ, {"ATLAS_DATABASE_URL": self.url}):
            async with httpx.AsyncClient(
                base_url="http://127.0.0.1:8041",
                transport=httpx.ASGITransport(app=status_app),
            ) as client:
                empty = await client.get("/")
                self.assertEqual(empty.status_code, 200)
                self.assertIn("No OpenAlex sync has run.", empty.text)
                self.assertEqual(empty.text.count("No observations"), 5)
                async with httpx.AsyncClient(
                    base_url=OPENALEX_API,
                    transport=httpx.MockTransport(
                        lambda _: page(work("W1", "Private fixture title"))
                    ),
                ) as provider:
                    await ingest_openalex(
                        self.db,
                        OpenAlexClient(provider),
                        query="private fixture query",
                        since=START,
                        through=END,
                    )
                refreshed = await client.get("/")
        self.assertEqual(refreshed.status_code, 200)
        self.assertIn("Completed", refreshed.text)
        self.assertEqual(refreshed.headers["cache-control"], "no-store")
        self.assertIn("<dt>Searchable</dt><dd>1</dd>", refreshed.text)
        self.assertNotIn("Private fixture title", refreshed.text)
        self.assertNotIn("private fixture query", refreshed.text)
        self.assertNotIn(self.url, refreshed.text)

    async def test_listing_hold_deletes_data_and_prevents_refresh_until_released(self) -> None:
        async with httpx.AsyncClient(
            base_url=OPENALEX_API,
            transport=httpx.MockTransport(lambda _: page(work("W1", "Fixture"))),
        ) as provider:
            first = await ingest_openalex(
                self.db, OpenAlexClient(provider), query=QUERY, since=START, through=END
            )
            self.assertEqual(first.status, "completed")
            self.assertIsNotNone(await read_work(self.db, "W1"))
            self.assertTrue(await hold_listing(self.db, "openalex", "W1"))
            self.assertFalse(await hold_listing(self.db, "openalex", "W1"))
            self.assertIsNone(await read_work(self.db, "W1"))
            replay = await ingest_openalex(
                self.db, OpenAlexClient(provider), query="another query", since=START, through=END
            )
        self.assertEqual(replay.status, "completed")
        self.assertIsNone(await read_work(self.db, "W1"))
        self.assertTrue(await release_listing(self.db, "openalex", "W1"))
        self.assertFalse(await release_listing(self.db, "openalex", "W1"))

    async def test_listing_hold_serializes_with_public_refresh(self) -> None:
        item = PublicArtifact(
            source="github",
            kind="repository",
            source_id="4321",
            title="sample/example",
            source_url="https://github.com/sample/example",
            licenses=["MIT"],
            tags=[],
        )
        page = ArtifactSearchResult(
            query="example", source="github", kind="repository", items=[item]
        )
        async with await connect(self.url) as worker, asyncio.TaskGroup() as tasks:
            async with self.db.transaction():
                self.assertFalse(await hold_listing(self.db, "github", "4321"))
                refresh = tasks.create_task(
                    save_public_page(worker, page, datetime.now(UTC))
                )
                async with asyncio.timeout(5):
                    while True:
                        locks = await self.db.execute(
                            """SELECT 1 FROM pg_locks
                               WHERE pid = %s AND locktype = 'advisory' AND NOT granted""",
                            (worker.info.backend_pid,),
                        )
                        if await locks.fetchone():
                            break
                        await asyncio.sleep(0.01)
            outcome = await refresh
        self.assertEqual((outcome.seen, outcome.indexed), (1, 0))
        self.assertEqual(await self.count("artifacts"), 0)

    async def test_listing_holds_filter_live_provider_search_results(self) -> None:
        await hold_listing(self.db, "openalex", "W1")
        await hold_listing(self.db, "huggingface", "model:sample/example")
        with patch.dict(os.environ, {"ATLAS_DATABASE_URL": self.url}):
            async with httpx.AsyncClient(
                base_url=OPENALEX_API,
                transport=httpx.MockTransport(
                    lambda _: page(work("W1", "Held"), work("W2", "Visible"))
                ),
            ) as upstream:
                research = await research_search(
                    OpenAlexClient(upstream), q="fixture", limit=10
                )
            async with httpx.AsyncClient(
                base_url="https://huggingface.co",
                transport=httpx.MockTransport(
                    lambda _: httpx.Response(
                        200,
                        json=[
                            {"id": "sample/example", "private": False},
                            {"id": "sample/other", "private": False},
                        ],
                    )
                ),
            ) as upstream:
                metadata = MetadataHTTP(
                    upstream, RequestBudget(), provider="huggingface"
                )
                models = await artifact_search(
                    kind="model", http=metadata, q="example", limit=10
                )
        self.assertEqual([item.source_id for item in research.items], ["W2"])
        self.assertEqual(
            [item.source_id for item in models.items], ["model:sample/other"]
        )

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

    async def test_related_api_and_operator_review(self) -> None:
        first = work("W1", "Retrieval augmented generation")
        duplicate = work("W2", "Independent title")
        duplicate["doi"] = "https://doi.org/10.1000/SAME-FIXTURE"
        different = work("W3", "Retrieval augmented generation")
        different["doi"] = "https://doi.org/10.1000/different"
        withdrawn = work("W4", "Withdrawal", pulled=True)
        async with httpx.AsyncClient(
            base_url=OPENALEX_API,
            transport=httpx.MockTransport(
                lambda _: page(first, duplicate, different, withdrawn)
            ),
        ) as http:
            await ingest_openalex(
                self.db, OpenAlexClient(http), query=QUERY, since=START, through=END
            )

        now = datetime.now(UTC)
        for id in (21, 22):
            model = PublicArtifact(
                source="github",
                kind="repository",
                source_id=str(id),
                source_url=f"https://github.com/test/repo-{id}",
                title=f"test/repo-{id}",
                licenses=[],
                tags=[],
                purpose="Example implementation for https://openalex.org/W1.",
            )
            await save_public_page(
                self.db,
                ArtifactSearchResult(
                    query="fixture", source="github", kind="repository", items=[model]
                ),
                now,
            )
        # Simulate a row that expired while the cleanup job was offline.
        await self.db.execute(
            "UPDATE artifacts SET observed_at = %s WHERE source = 'github' AND source_native_id = '21'",
            (now - timedelta(days=4),),
        )
        transport = httpx.ASGITransport(app=app)
        with patch.dict(
            "os.environ", {"ATLAS_DATABASE_URL": self.url, "ATLAS_EMBED_MODEL": ""}
        ):
            async with httpx.AsyncClient(
                transport=transport, base_url="http://atlas"
            ) as client:
                params = {"source": "openalex", "id": "W1"}
                response = await client.get(
                    "/api/v1/relations/suggestions", params=params
                )
                self.assertEqual(response.status_code, 200, response.text)
                items = response.json()["items"]
                self.assertEqual(
                    [(item["source_id"], item["relation"]) for item in items],
                    [
                        ("W2", "same_artifact"),
                        ("22", "complementary"),
                        ("W3", "similar_goal"),
                    ],
                )
                self.assertEqual(items[0]["review_status"], "candidate")
                self.assertEqual(
                    items[0]["evidence"][1]["source_url"], "https://openalex.org/W2"
                )
                self.assertTrue(items[0]["evidence"][1]["observed_at"].endswith("Z"))
                self.assertEqual(await self.count("relations"), 0)
                with self.assertRaisesRegex(ValueError, "matching source-reported DOI"):
                    await review_relation(
                        self.db,
                        ("openalex", "W1"),
                        ("openalex", "W3"),
                        "same_artifact",
                        "confirmed",
                        "Titles match",
                    )
                for status in ("confirmed", "rejected"):
                    await review_relation(
                        self.db,
                        ("openalex", "W2"),
                        ("openalex", "W1"),
                        "same_artifact",
                        status,
                        "Operator reviewed sources",
                    )
                    response = await client.get(
                        "/api/v1/relations/suggestions", params=params
                    )
                    items = response.json()["items"]
                    if status == "confirmed":
                        self.assertEqual(items[0]["review_status"], status)
                    else:
                        self.assertEqual(
                            [item["source_id"] for item in items], ["22", "W3"]
                        )
                self.assertEqual(await self.count("relations"), 1)
                for source, hidden in (("github", "21"), ("openalex", "W4")):
                    response = await client.get(
                        "/api/v1/relations/suggestions",
                        params={"source": source, "id": hidden},
                    )
                    self.assertEqual(response.status_code, 404)

    async def test_embeddings_add_cross_language_candidates(self) -> None:
        entry = work("W15", "Automatic speech recognition")
        async with httpx.AsyncClient(
            base_url=OPENALEX_API,
            transport=httpx.MockTransport(lambda _: page(entry)),
        ) as http:
            await ingest_openalex(
                self.db, OpenAlexClient(http), query=QUERY, since=START, through=END
            )
        anchor = PublicArtifact(
            source="huggingface",
            kind="model",
            source_id="model:fixture/japanese",
            source_url="https://huggingface.co/fixture/japanese",
            title="音声認識",
            purpose="録音の自動文字起こし",
            licenses=[],
            tags=[],
        )
        await save_public_page(
            self.db,
            ArtifactSearchResult(
                query="fixture", source="huggingface", kind="model", items=[anchor]
            ),
            datetime.now(UTC),
        )
        transport = httpx.ASGITransport(app=app)
        with (
            patch.dict(
                "os.environ",
                {"ATLAS_DATABASE_URL": self.url, "ATLAS_EMBED_MODEL": "fixture"},
            ),
            patch("app.related_store.embed", new_callable=AsyncMock) as embeddings,
        ):
            async with httpx.AsyncClient(
                transport=transport, base_url="http://atlas"
            ) as client:
                params = {"source": "huggingface", "id": anchor.source_id}
                embeddings.return_value = [[1.0, 0], [1.0, 0]]
                response = await client.get(
                    "/api/v1/relations/suggestions", params=params
                )
                self.assertEqual(response.status_code, 200, response.text)
                hybrid = response.json()
                self.assertEqual(hybrid["ranking"], "hybrid")
                self.assertEqual(hybrid["items"][0]["source_id"], "W15")
                self.assertEqual(hybrid["items"][0]["reason"], "embedding_similarity")
                self.assertEqual(hybrid["items"][0]["relation"], "similar_goal")
                embeddings.return_value = None
                response = await client.get(
                    "/api/v1/relations/suggestions", params=params
                )
                self.assertEqual(response.json(), {"ranking": "keyword", "items": []})

    async def test_japanese_lexical_candidates_are_found_in_postgres(self) -> None:
        items = [
            PublicArtifact(
                source="huggingface",
                kind="model",
                source_id=f"model:fixture/{name}",
                source_url=f"https://huggingface.co/fixture/{name}",
                title=title,
                licenses=[],
                tags=[],
            )
            for name, title in (
                ("one", "音声認識モデル"),
                ("two", "音声認識システム"),
                ("fullwidth", "ドラゴンクエスト"),
                ("halfwidth", "ﾄﾞﾗｺﾞﾝｸｴｽﾄ"),
            )
        ]
        await save_public_page(
            self.db,
            ArtifactSearchResult(
                query="fixture", source="huggingface", kind="model", items=items
            ),
            datetime.now(UTC),
        )
        with patch.dict(
            "os.environ", {"ATLAS_DATABASE_URL": self.url, "ATLAS_EMBED_MODEL": ""}
        ):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://atlas"
            ) as client:
                for anchor, expected in ((0, 1), (2, 3), (3, 2)):
                    with self.subTest(anchor=items[anchor].title):
                        response = await client.get(
                            "/api/v1/relations/suggestions",
                            params={"source": "huggingface", "id": items[anchor].source_id},
                        )
                        self.assertEqual(response.status_code, 200, response.text)
                        suggestions = response.json()["items"]
                        self.assertEqual(
                            [item["source_id"] for item in suggestions],
                            [items[expected].source_id],
                        )
                        self.assertEqual(suggestions[0]["reason"], "shared_terms")
        self.assertEqual(await self.count("relations"), 0)

    async def count(self, table: str) -> int:
        cursor = await self.db.execute(
            sql.SQL("SELECT count(*) AS total FROM {}").format(sql.Identifier(table))
        )
        row = await cursor.fetchone()
        assert row is not None
        return row["total"]

    async def test_public_catalog_keeps_source_identity_and_current_evidence(
        self,
    ) -> None:
        before = {
            "id": 73,
            "full_name": "sample/previous",
            "private": False,
            "visibility": "public",
            "updated_at": "2026-11-28T10:00:00Z",
            "description": "BERT benchmark",
            "topics": ["bert", "benchmark"],
            "license": {"spdx_id": "MIT"},
            "clone_url": "https://example.org/untrusted-data",
        }
        after = {
            **before,
            "full_name": "sample/renamed",
            "updated_at": "2026-11-29T10:00:00Z",
            "description": None,
            "license": None,
        }
        responses = [
            httpx.Response(
                200, json={"items": [before, {**before, "id": 74, "private": True}]}
            ),
            httpx.Response(200, json={"items": [after]}),
            httpx.Response(200, json={"items": [{**before, "updated_at": None}]}),
            httpx.Response(200, json={"items": [before]}),
        ]
        async with httpx.AsyncClient(
            base_url="https://api.github.com",
            transport=httpx.MockTransport(lambda _: responses.pop(0)),
        ) as provider:
            http = MetadataHTTP(provider, RequestBudget())
            first = await refresh_public_catalog(self.db, http, "repository", "bert", 5)
            second = await refresh_public_catalog(
                self.db, http, "repository", "bert", 5
            )
            unknown_update = await refresh_public_catalog(
                self.db, http, "repository", "bert", 5
            )
            older_update = await refresh_public_catalog(
                self.db, http, "repository", "bert", 5
            )
        self.assertEqual(first.seen, 1)
        self.assertEqual(first.indexed, 1)
        self.assertEqual(second.indexed, 1)
        self.assertEqual(unknown_update.indexed, 0)
        self.assertEqual(older_update.indexed, 0)
        self.assertEqual(await self.count("artifacts"), 1)

        stored = await self.db.execute(
            "SELECT source_url, source_field, value FROM evidence ORDER BY source_field"
        )
        self.assertEqual(
            await stored.fetchall(),
            [
                {
                    "source_url": "https://github.com/sample/renamed",
                    "source_field": "licenses",
                    "value": [],
                },
                {
                    "source_url": "https://github.com/sample/renamed",
                    "source_field": "tags",
                    "value": ["bert", "benchmark"],
                },
            ],
        )
        with patch.dict(os.environ, {"ATLAS_DATABASE_URL": self.url}):
            async with httpx.AsyncClient(
                base_url="http://atlas.test", transport=httpx.ASGITransport(app=app)
            ) as client:
                response = await client.get(
                    "/api/v1/artifacts/repository/indexed/search",
                    params={"q": "BENCHMARK"},
                )
        self.assertEqual(response.status_code, 200)
        items = response.json()["items"]
        self.assertEqual([item["source_id"] for item in items], ["73"])
        self.assertEqual(items[0]["title"], "sample/renamed")
        self.assertEqual(items[0]["source_url"], "https://github.com/sample/renamed")
        self.assertEqual(
            items[0]["observed_at"],
            second.observed_at.isoformat().replace("+00:00", "Z"),
        )
        self.assertIsNone(items[0]["purpose"])

    async def test_catalog_expiry_and_scope_leave_other_sources_untouched(self) -> None:
        now = datetime.now(UTC)
        for kind in ("model", "dataset"):
            item = PublicArtifact(
                source="huggingface",
                kind=kind,
                source_id=f"{kind}:sample/BERT",
                title="sample/BERT",
                source_url=f"https://huggingface.co/{'datasets/' if kind == 'dataset' else ''}sample/BERT",
                tags=["features"],
                licenses=["apache-2.0"],
            )
            await save_public_page(
                self.db,
                ArtifactSearchResult(
                    query="bert", source=item.source, kind=item.kind, items=[item]
                ),
                now,
            )
        expired = now - timedelta(hours=73)
        await self.db.execute(
            "UPDATE artifacts SET observed_at = %s WHERE source_native_id = 'dataset:sample/BERT'",
            (expired,),
        )
        await self.db.execute(
            """INSERT INTO artifacts (id, source, source_native_id, kind, canonical_url, title, source_updated_at, observed_at)
               VALUES (gen_random_uuid(), 'openalex', 'W50', 'research_work', 'https://openalex.org/W50', 'BERT article', %s, %s)""",
            (expired, expired),
        )
        async with httpx.AsyncClient(
            base_url="http://atlas.test", transport=httpx.ASGITransport(app=app)
        ) as client:
            with patch.dict(os.environ, {"ATLAS_DATABASE_URL": self.url}):
                models = await client.get(
                    "/api/v1/artifacts/model/indexed/search", params={"q": "bert"}
                )
                datasets = await client.get(
                    "/api/v1/artifacts/dataset/indexed/search", params={"q": "bert"}
                )
                papers = await client.get(
                    "/api/v1/research/indexed/search", params={"q": "bert"}
                )
                paper = await client.get(
                    "/api/v1/research/indexed/item", params={"id": "W50"}
                )
                exact_model = await client.get(
                    "/api/v1/artifacts/model/indexed/item",
                    params={"id": "model:sample/BERT"},
                )
                wrong_kind = await client.get(
                    "/api/v1/artifacts/space/indexed/item",
                    params={"id": "model:sample/BERT"},
                )
                expired_dataset = await client.get(
                    "/api/v1/artifacts/dataset/indexed/item",
                    params={"id": "dataset:sample/BERT"},
                )
            with patch.dict(os.environ, {"ATLAS_DATABASE_URL": ""}):
                missing = await client.get(
                    "/api/v1/artifacts/model/indexed/search", params={"q": "bert"}
                )
        self.assertEqual(models.status_code, 200)
        self.assertEqual(
            [item["source_id"] for item in models.json()["items"]],
            ["model:sample/BERT"],
        )
        self.assertIsNone(models.json()["items"][0]["source_updated_at"])
        self.assertEqual(datasets.status_code, 200)
        self.assertEqual(datasets.json()["items"], [])
        self.assertEqual(exact_model.json(), models.json()["items"][0])
        self.assertEqual(wrong_kind.status_code, 404)
        self.assertEqual(expired_dataset.status_code, 404)
        self.assertEqual(
            [item["source_id"] for item in papers.json()["items"]], ["W50"]
        )
        self.assertEqual(
            papers.json()["items"][0]["observed_at"],
            expired.isoformat().replace("+00:00", "Z"),
        )
        self.assertEqual(paper.json(), papers.json()["items"][0])
        self.assertEqual(missing.status_code, 503)
        self.assertEqual(await purge_expired_public(self.db), 1)
        self.assertEqual(await purge_expired_public(self.db), 0)
        self.assertEqual(await self.count("artifacts"), 2)
        self.assertEqual(await self.count("evidence"), 2)
