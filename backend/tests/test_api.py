"""API tests do not connect to public upstream services."""

import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.connectors.openalex import (
    ResearchSearchResult,
    ResearchWork,
    UpstreamUnavailable,
)
from app.main import app, get_openalex_client


class FakeOpenAlex:
    async def search_works(self, query: str, limit: int) -> ResearchSearchResult:
        return ResearchSearchResult(
            query=query,
            items=[
                ResearchWork(
                    source_id="W12345",
                    title="Sample evidence-based research",
                    source_url="https://openalex.org/W12345",
                )
            ],
        )


class FailingOpenAlex:
    async def search_works(self, query: str, limit: int) -> ResearchSearchResult:
        raise UpstreamUnavailable("OpenAlex is currently unavailable")


class ApiTests(unittest.TestCase):
    def tearDown(self) -> None:
        app.dependency_overrides.clear()

    def test_health(self) -> None:
        with TestClient(app) as client:
            response = client.get("/api/v1/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")

    def test_stored_lookup_requires_configured_database(self) -> None:
        with (
            patch.dict(os.environ, {"ATLAS_DATABASE_URL": ""}),
            TestClient(app) as client,
        ):
            self.assertEqual(
                client.get("/api/v1/research/stored/W123").status_code, 503
            )
            self.assertEqual(
                client.get("/api/v1/research/stored/unknown").status_code, 404
            )

    def test_search_returns_source_link(self) -> None:
        app.dependency_overrides[get_openalex_client] = lambda: FakeOpenAlex()
        with TestClient(app) as client:
            response = client.get(
                "/api/v1/research/search", params={"q": " agent security ", "limit": 5}
            )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["query"], "agent security")
        self.assertEqual(body["items"][0]["source_url"], "https://openalex.org/W12345")

    def test_blank_and_oversized_queries_rejected(self) -> None:
        app.dependency_overrides[get_openalex_client] = lambda: FakeOpenAlex()
        with TestClient(app) as client:
            self.assertEqual(
                client.get("/api/v1/research/search", params={"q": "  "}).status_code,
                422,
            )
            self.assertEqual(
                client.get(
                    "/api/v1/research/search", params={"q": "valid", "limit": 200}
                ).status_code,
                422,
            )

    def test_upstream_failure_is_safe(self) -> None:
        app.dependency_overrides[get_openalex_client] = lambda: FailingOpenAlex()
        with TestClient(app) as client:
            response = client.get(
                "/api/v1/research/search", params={"q": "rag evaluation"}
            )
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("traceback", response.text.lower())


if __name__ == "__main__":
    unittest.main()
