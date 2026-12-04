"""Read-only research discovery and stored evidence API."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from os import environ
from typing import Annotated

import httpx
import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from app.artifact_search import router as artifact_router
from app.catalog_listing import held_live_ids
from app.connectors.artifacts import public_search_query
from app.connectors.openalex import (
    OPENALEX_API,
    WORK_ID,
    OpenAlexClient,
    ResearchSearchResult,
    UpstreamUnavailable,
)
from app.database import connect, database_url
from app.profiles import router as profile_router
from app.related_store import router as related_router
from app.stored_research import (
    IndexedResearchSearchResult,
    IndexedResearchWork,
    StoredResearchWork,
    read_work,
    search_index,
)
from app.telemetry import RequestMetrics, telemetry_runtime


@asynccontextmanager
async def lifespan(instance: FastAPI) -> AsyncIterator[None]:
    with telemetry_runtime("api") as metrics:
        instance.state.atlas_metrics = metrics
        try:
            yield
        finally:
            del instance.state.atlas_metrics


app = FastAPI(
    title="Global AI Activity Atlas API", version="0.1.0", lifespan=lifespan
)
app.add_middleware(RequestMetrics)
app.include_router(artifact_router)
app.include_router(related_router)
app.include_router(profile_router)


@app.exception_handler(Exception)
async def unexpected_error(request: Request, _exc: Exception) -> JSONResponse:
    request_id = getattr(request.state, "atlas_request_id", None)
    return JSONResponse(
        {"detail": "Internal server error"},
        status_code=500,
        headers={"X-Request-ID": request_id} if request_id else None,
    )


async def get_openalex_client() -> AsyncIterator[OpenAlexClient]:
    headers = {"User-Agent": "Global-AI-Activity-Atlas/0.1 (research discovery)"}
    key = environ.get("OPENALEX_API_KEY")
    if key and all(33 <= ord(char) <= 126 for char in key):
        headers["Authorization"] = f"Bearer {key}"
    async with httpx.AsyncClient(
        base_url=OPENALEX_API,
        timeout=httpx.Timeout(10.0),
        headers=headers,
        follow_redirects=False,
    ) as client:
        yield OpenAlexClient(client)


@app.get("/api/v1/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "global-ai-activity-atlas"}


@app.get("/api/v1/research/search", response_model=ResearchSearchResult)
async def research_search(
    connector: Annotated[OpenAlexClient, Depends(get_openalex_client)],
    q: Annotated[str, Query(min_length=2, max_length=200)],
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
) -> ResearchSearchResult:
    if not q.strip():
        raise HTTPException(status_code=422, detail="Query cannot be blank")
    try:
        result = await connector.search_works(q.strip(), limit)
        blocked = await held_live_ids("openalex", [item.source_id for item in result.items])
        result.items = [item for item in result.items if item.source_id not in blocked]
        return result
    except UpstreamUnavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except psycopg.Error as exc:
        raise HTTPException(
            status_code=503, detail="Research storage is unavailable"
        ) from exc


@app.get("/api/v1/research/stored/{source_id}", response_model=StoredResearchWork)
async def stored_research(source_id: str) -> StoredResearchWork:
    if not WORK_ID.fullmatch(source_id):
        raise HTTPException(status_code=404, detail="Work not found")
    url = database_url()
    if not url:
        raise HTTPException(
            status_code=503, detail="Research storage is not configured"
        )
    try:
        async with await connect(url) as db:
            stored = await read_work(db, source_id)
    except psycopg.Error as exc:
        raise HTTPException(
            status_code=503, detail="Research storage is unavailable"
        ) from exc
    if stored is None:
        raise HTTPException(status_code=404, detail="Work not found")
    return stored


@app.get("/api/v1/research/indexed/search", response_model=IndexedResearchSearchResult)
async def indexed_research_search(
    q: Annotated[str, Query(min_length=2, max_length=200)],
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
) -> IndexedResearchSearchResult:
    try:
        query = public_search_query(q)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return await _read_research_index(query, limit)


@app.get("/api/v1/research/indexed/item", response_model=IndexedResearchWork)
async def indexed_research_item(
    id: Annotated[str, Query(min_length=1, max_length=31)],
) -> IndexedResearchWork:
    if not WORK_ID.fullmatch(id):
        raise HTTPException(status_code=422, detail="Invalid research identity")
    result = await _read_research_index(id, 1, source_id=id)
    if not result.items:
        raise HTTPException(status_code=404, detail="Work not found")
    return result.items[0]


async def _read_research_index(
    query: str, limit: int, *, source_id: str | None = None
) -> IndexedResearchSearchResult:
    url = database_url()
    if not url:
        raise HTTPException(
            status_code=503, detail="Research storage is not configured"
        )
    try:
        async with await connect(url) as db:
            return await search_index(db, query, limit, source_id=source_id)
    except psycopg.Error as exc:
        raise HTTPException(
            status_code=503, detail="Research storage is unavailable"
        ) from exc
