"""Verify provider normalization, source request shape, and failure handling."""

import asyncio
import unittest
from datetime import date
from unittest.mock import AsyncMock, Mock

import httpx

from app.connectors.openalex import OpenAlexClient, SyncError, UpstreamUnavailable


class OpenAlexTests(unittest.TestCase):
    def test_valid_works_and_malformed_records(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.path, "/works")
            self.assertEqual(request.url.params["per-page"], "3")
            self.assertEqual(request.url.params["search"], "agent security")
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "https://openalex.org/W123",
                            "display_name": "An AI safety paper",
                            "doi": "https://doi.org/10.1000/example",
                            "publication_date": "2026-01-02",
                            "updated_date": "2026-11-27",
                            "primary_location": {
                                "landing_page_url": "https://example.org/article"
                            },
                        },
                        {"id": "https://openalex.org/W999", "display_name": ""},
                    ]
                },
            )

        async def scenario() -> None:
            async with httpx.AsyncClient(
                base_url="https://api.openalex.org",
                transport=httpx.MockTransport(handler),
            ) as http_client:
                result = await OpenAlexClient(http_client).search_works(
                    "agent security", 3
                )
            self.assertEqual(len(result.items), 1)
            self.assertEqual(result.items[0].source_id, "W123")
            self.assertEqual(str(result.items[0].publication_date), "2026-01-02")

        asyncio.run(scenario())

    def test_upstream_error(self) -> None:
        async def scenario() -> None:
            async with httpx.AsyncClient(
                base_url="https://api.openalex.org",
                transport=httpx.MockTransport(lambda request: httpx.Response(429)),
            ) as http_client:
                with self.assertRaises(UpstreamUnavailable):
                    await OpenAlexClient(http_client).search_works("rag", 5)

        asyncio.run(scenario())

    def test_invalid_payload(self) -> None:
        async def scenario() -> None:
            async with httpx.AsyncClient(
                base_url="https://api.openalex.org",
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(200, json={"results": None})
                ),
            ) as http_client:
                with self.assertRaises(UpstreamUnavailable):
                    await OpenAlexClient(http_client).search_works("rag", 5)

        asyncio.run(scenario())


class OpenAlexSyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_plan_denial_and_long_cooldown_stop_without_retries(self) -> None:
        for response, error in (
            (
                httpx.Response(403, json={"message": "Plan upgrade required"}),
                "sync_access_denied",
            ),
            (httpx.Response(429, headers={"Retry-After": "120"}), "rate_limited"),
        ):
            with self.subTest(error=error):
                respond = Mock(return_value=response)
                sleep = AsyncMock()
                async with httpx.AsyncClient(
                    base_url="https://api.openalex.org",
                    transport=httpx.MockTransport(respond),
                ) as http:
                    with self.assertRaisesRegex(SyncError, error):
                        await OpenAlexClient(http, sleep=sleep).updated_works(
                            query="agent security",
                            since=date(2026, 1, 1),
                            through=date(2026, 1, 3),
                            cursor="*",
                        )
                self.assertEqual(respond.call_count, 1)
                sleep.assert_not_awaited()

    async def test_unknown_pull_state_cannot_advance_a_page(self) -> None:
        payload = {
            "meta": {"next_cursor": "next"},
            "results": [
                {
                    "id": "https://openalex.org/W123",
                    "display_name": "Fixture",
                    "updated_date": "2026-01-02T14:00:00.800123",
                }
            ],
        }
        async with httpx.AsyncClient(
            base_url="https://api.openalex.org",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json=payload)
            ),
        ) as http:
            with self.assertRaisesRegex(SyncError, "invalid_work"):
                await OpenAlexClient(http).updated_works(
                    query="agent security",
                    since=date(2026, 1, 1),
                    through=date(2026, 1, 3),
                    cursor="*",
                )


if __name__ == "__main__":
    unittest.main()
