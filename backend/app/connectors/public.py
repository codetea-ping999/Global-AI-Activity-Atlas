"""Shared anonymous transport for interactive discovery and catalog refresh."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx

from app.connectors import github, huggingface
from app.connectors.artifacts import ArtifactKind, ArtifactSearchResult
from app.connectors.http import MetadataHTTP, RequestBudget

_GITHUB_BUDGET = RequestBudget((8, 60), (48, 3600))
_HUB_BUDGET = RequestBudget((60, 300))


@asynccontextmanager
async def metadata_http(kind: ArtifactKind) -> AsyncIterator[MetadataHTTP]:
    headers = {
        "User-Agent": "Global-AI-Activity-Atlas/0.1 (artifact discovery)",
        "Accept": "application/json",
        "Accept-Encoding": "identity",
    }
    if kind == "repository":
        provider, base_url, budget = "github", github.API_URL, _GITHUB_BUDGET
        headers.update(github.API_HEADERS)
    else:
        provider, base_url, budget = "huggingface", huggingface.API_URL, _HUB_BUDGET
    async with httpx.AsyncClient(
        base_url=base_url,
        timeout=httpx.Timeout(5.0),
        headers=headers,
        trust_env=False,
        follow_redirects=False,
    ) as client:
        yield MetadataHTTP(client, budget, provider=provider)


async def search_public(
    http: MetadataHTTP, kind: ArtifactKind, query: str, limit: int
) -> ArtifactSearchResult:
    if kind == "repository":
        return await github.GitHubClient(http).search(query, limit)
    return await huggingface.HuggingFaceClient(http).search(kind, query, limit)
