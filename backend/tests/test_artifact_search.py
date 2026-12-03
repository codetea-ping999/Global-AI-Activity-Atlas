"""Exercise the public catalog API with deterministic fake provider responses."""

import gzip
import unittest
from unittest.mock import AsyncMock, Mock

import httpx
from fastapi.testclient import TestClient

from app.artifact_search import get_metadata_http
from app.connectors.http import MetadataHTTP, RequestBudget
from app.main import app


def _caller(
    transport: httpx.MockTransport,
    *,
    budget: RequestBudget | None = None,
    sleep: AsyncMock | None = None,
) -> TestClient:
    async def dependency():
        async with httpx.AsyncClient(
            base_url="https://metadata.example",
            transport=transport,
            follow_redirects=True,
        ) as client:
            yield MetadataHTTP(
                client, budget or RequestBudget(), sleep=sleep or AsyncMock()
            )

    app.dependency_overrides[get_metadata_http] = dependency
    return TestClient(app)


class ArtifactSearchTests(unittest.TestCase):
    def tearDown(self) -> None:
        app.dependency_overrides.clear()

    def test_github_normalizes_public_metadata_and_excludes_private_or_invalid_rows(
        self,
    ) -> None:
        repo = {
            "id": 723,
            "full_name": "example/Safe-Repository",
            "private": False,
            "visibility": "public",
            "stargazers_count": 17,
            "topics": ["rag", "rag", "bad\x00tag", 2],
            "updated_at": "2026-02-15T01:00:00+01:00",
            "license": {"spdx_id": "MIT"},
            "description": "  RAG evaluation\n toolkit   ",
            "archived": True,
            "html_url": "https://not-a-provider.example/ignore",
            "clone_url": "https://not-a-provider.example/ignore",
            "owner": {"id": 42, "login": "example"},
        }

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.path, "/search/repositories")
            self.assertEqual(request.url.params["q"], "rag eval is:public")
            self.assertEqual(request.url.params["per_page"], "6")
            self.assertNotIn("Authorization", request.headers)
            return httpx.Response(
                200,
                json={
                    "items": [
                        repo,
                        {**repo, "id": 724, "private": True},
                        {**repo, "id": 725, "visibility": "internal"},
                        {**repo, "id": True},
                        {**repo, "id": 726, "full_name": "example/.."},
                        {**repo, "id": 727, "license": {"spdx_id": "NOASSERTION"}},
                        {**repo, "id": 728},
                    ]
                },
            )

        with _caller(httpx.MockTransport(handler)) as client:
            response = client.get(
                "/api/v1/artifacts/repository/search",
                params={"q": " rag eval ", "limit": 6},
            )
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["query"], "rag eval")
        self.assertEqual(result["source"], "github")
        self.assertEqual(
            [item["source_id"] for item in result["items"]], ["723", "727"]
        )
        artifact, second = result["items"]
        self.assertEqual(
            artifact["source_url"], "https://github.com/example/Safe-Repository"
        )
        self.assertEqual(artifact["source_updated_at"], "2026-02-15T00:00:00Z")
        self.assertEqual(artifact["licenses"], ["MIT"])
        self.assertEqual(second["licenses"], [])
        self.assertEqual(artifact["stars"], 17)
        self.assertEqual(artifact["tags"], ["rag"])
        self.assertEqual(artifact["purpose"], "RAG evaluation toolkit")
        self.assertIs(artifact["archived"], True)
        self.assertNotIn("owner", artifact)
        self.assertNotIn("not-a-provider", response.text)

    def test_hub_uses_metadata_only_for_models_datasets_and_spaces(self) -> None:
        for kind, path, canonical_path in (
            ("model", "/api/models", ""),
            ("dataset", "/api/datasets", "/datasets"),
            ("space", "/api/spaces", "/spaces"),
        ):
            with self.subTest(kind=kind):

                def handler(
                    request: httpx.Request,
                    expected_path: str = path,
                    expected_kind: str = kind,
                ) -> httpx.Response:
                    self.assertEqual(request.url.path, expected_path)
                    self.assertEqual(request.url.params["search"], "Example Artifact")
                    self.assertNotIn("Authorization", request.headers)
                    fields = request.url.params.get_list("expand[]")
                    self.assertIn("private", fields)
                    self.assertNotIn("siblings", fields)
                    self.assertEqual("cardData" in fields, expected_kind == "space")
                    self.assertEqual("visibility" in fields, expected_kind == "space")
                    self.assertEqual("pipeline_tag" in fields, expected_kind == "model")
                    return httpx.Response(
                        200,
                        json=[
                            {
                                "id": "Org/Example",
                                "private": False,
                                "visibility": "public",
                                "gated": "manual",
                                "tags": (
                                    ["gradio"]
                                    if expected_kind == "space"
                                    else ["license:apache-2.0", "text-generation"]
                                ),
                                "likes": 4,
                                "downloads": 100,
                                "pipeline_tag": "text-generation",
                                "lastModified": "2026-02-15T00:00:00.000Z",
                                "_id": "internal-id",
                                "siblings": [{"rfilename": "weights.bin"}],
                                "cardData": {
                                    "license": "mit",
                                    "title": "card body omitted",
                                },
                            },
                            {"id": "Org/Excluded", "private": True},
                            {"id": "Org/MissingVisibility"},
                            {"id": "Org/%2fInjected", "private": False},
                            {"id": "Org/Example", "private": False},
                            *(
                                [
                                    {
                                        "id": "Org/Protected",
                                        "private": False,
                                        "visibility": "protected",
                                    },
                                    {
                                        "id": "Org/UnknownSpaceVisibility",
                                        "private": False,
                                    },
                                ]
                                if expected_kind == "space"
                                else []
                            ),
                        ],
                    )

                with _caller(httpx.MockTransport(handler)) as client:
                    response = client.get(
                        f"/api/v1/artifacts/{kind}/search",
                        params={"q": "Example Artifact"},
                    )
                self.assertEqual(response.status_code, 200)
                result = response.json()
                self.assertEqual(result["source"], "huggingface")
                self.assertEqual(result["kind"], kind)
                self.assertEqual(len(result["items"]), 1)
                artifact = result["items"][0]
                self.assertEqual(artifact["source_id"], f"{kind}:Org/Example")
                self.assertEqual(
                    artifact["source_url"],
                    f"https://huggingface.co{canonical_path}/Org/Example",
                )
                self.assertEqual(
                    artifact["licenses"], ["mit"] if kind == "space" else ["apache-2.0"]
                )
                self.assertEqual(artifact["likes"], 4)
                self.assertIs(artifact["gated"], None if kind == "space" else True)
                self.assertEqual(
                    artifact["purpose"], "text-generation" if kind == "model" else None
                )
                self.assertEqual(
                    artifact["downloads"], None if kind == "space" else 100
                )
                self.assertNotIn("weights.bin", response.text)
                self.assertNotIn("card body omitted", response.text)

    def test_input_validation_makes_no_upstream_request(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            self.fail(f"Unexpected request to {request.url.path}")

        with _caller(httpx.MockTransport(handler)) as client:
            for kind, query, limit in (
                ("repository", "   ", 10),
                ("repository", "x ", 10),
                ("repository", "ok\x00", 10),
                ("model", "good", 21),
                ("unknown", "good", 10),
            ):
                response = client.get(
                    f"/api/v1/artifacts/{kind}/search",
                    params={"q": query, "limit": limit},
                )
                self.assertEqual(response.status_code, 422)

    def test_transient_errors_retry_at_most_twice_and_hide_upstream_body(self) -> None:
        attempts = []
        sleep = AsyncMock()

        def handler(request: httpx.Request) -> httpx.Response:
            attempts.append(request.url.path)
            if len(attempts) == 1:
                raise httpx.ConnectError("secret diagnostic", request=request)
            return httpx.Response(503, text="secret diagnostic")

        with _caller(httpx.MockTransport(handler), sleep=sleep) as client:
            response = client.get(
                "/api/v1/artifacts/model/search", params={"q": "valid"}
            )
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("secret", response.text)
        self.assertEqual(len(attempts), 3)
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [1, 2])

    def test_cooldown_from_upstream_is_shared_across_requests(self) -> None:
        for code, headers, seconds, kind in (
            (403, {"Retry-After": "120"}, 120, "repository"),
            (429, {"RateLimit": '"api";r=0;t=87'}, 87, "model"),
        ):
            with self.subTest(code=code, kind=kind):
                clock = Mock(return_value=1_000.0)
                sleep = AsyncMock()
                handler = Mock(
                    side_effect=[
                        httpx.Response(code, headers=headers, text="provider message"),
                        httpx.Response(
                            200, json={"items": []} if kind == "repository" else []
                        ),
                    ]
                )
                budget = RequestBudget(clock=clock)
                with _caller(
                    httpx.MockTransport(handler), budget=budget, sleep=sleep
                ) as client:
                    url = f"/api/v1/artifacts/{kind}/search?q=valid"
                    first = client.get(url)
                    self.assertEqual(first.status_code, 503)
                    self.assertEqual(first.headers["Retry-After"], str(seconds))
                    self.assertNotIn("provider message", first.text)
                    clock.return_value += 1
                    cooldown = client.get(url)
                    self.assertEqual(cooldown.headers["Retry-After"], str(seconds - 1))
                    handler.assert_called_once()
                    clock.return_value += seconds
                    self.assertEqual(client.get(url).status_code, 200)
                sleep.assert_not_awaited()

    def test_success_with_exhausted_quota_starts_cooldown_and_budget_rolls_forward(
        self,
    ) -> None:
        now = 100.0
        budget = RequestBudget((2, 60), clock=lambda: now)

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=[], headers={"RateLimit": '"api";r=0;t=10'})

        with _caller(httpx.MockTransport(handler), budget=budget) as client:
            url = "/api/v1/artifacts/space/search?q=valid"
            self.assertEqual(client.get(url).status_code, 200)
            self.assertEqual(client.get(url).headers["Retry-After"], "10")
            now += 10
            self.assertEqual(client.get(url).status_code, 200)
            self.assertEqual(client.get(url).headers["Retry-After"], "50")
            now += 50
            self.assertEqual(client.get(url).status_code, 200)

    def test_redirect_invalid_shape_large_body_and_encoding_are_not_retried(
        self,
    ) -> None:
        for upstream in (
            httpx.Response(302, headers={"Location": "http://unexpected.invalid"}),
            httpx.Response(200, json={"items": []}),
            httpx.Response(200, content=b"[" + b" " * 1024 * 1024 + b"]"),
            httpx.Response(
                200, content=gzip.compress(b"[]"), headers={"Content-Encoding": "gzip"}
            ),
        ):
            with self.subTest(upstream=upstream):
                handler = Mock(return_value=upstream)
                with _caller(httpx.MockTransport(handler)) as client:
                    response = client.get(
                        "/api/v1/artifacts/model/search", params={"q": "valid"}
                    )
                self.assertEqual(response.status_code, 502)
                handler.assert_called_once()
                self.assertEqual(handler.call_args.args[0].url.path, "/api/models")
