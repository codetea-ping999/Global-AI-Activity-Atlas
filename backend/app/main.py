"""Minimal public API; data storage and other connectors are later milestones."""

from collections.abc import AsyncIterator

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query

from app.connectors.openalex import (
    OPENALEX_API,
    OpenAlexClient,
    ResearchSearchResult,
    UpstreamUnavailable,
)


app = FastAPI(title="Global AI Activity Atlas API", version="0.1.0")


async def get_openalex_client() -> AsyncIterator[OpenAlexClient]:
    async with httpx.AsyncClient(
        base_url=OPENALEX_API,
        timeout=httpx.Timeout(10.0),
        headers={"User-Agent": "Global-AI-Activity-Atlas/0.1 (research discovery)"},
        follow_redirects=False,
    ) as client:
        yield OpenAlexClient(client)


@app.get("/api/v1/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "global-ai-activity-atlas"}


@app.get("/api/v1/research/search", response_model=ResearchSearchResult)
async def research_search(
    q: str = Query(min_length=2, max_length=200),
    limit: int = Query(default=10, ge=1, le=20),
    connector: OpenAlexClient = Depends(get_openalex_client),
) -> ResearchSearchResult:
    if not q.strip():
        raise HTTPException(status_code=422, detail="Query cannot be blank")
    try:
        return await connector.search_works(q.strip(), limit)
    except UpstreamUnavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
