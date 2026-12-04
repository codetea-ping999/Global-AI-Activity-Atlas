"""Read-only discovery over public provider APIs."""

from collections.abc import AsyncIterator
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query

from app.catalog_listing import held_live_ids
from app.connectors.artifacts import (
    ArtifactKind,
    ArtifactSearchResult,
    IndexedArtifactSearchResult,
    IndexedPublicArtifact,
    public_search_query,
)
from app.connectors.http import MetadataHTTP, MetadataThrottled, MetadataUnavailable
from app.connectors.public import metadata_http, search_public
from app.database import connect, database_url
from app.public_catalog import search_public_index

router = APIRouter()


async def get_metadata_http(kind: ArtifactKind) -> AsyncIterator[MetadataHTTP]:
    async with metadata_http(kind) as http:
        yield http


def _query(value: str) -> str:
    try:
        return public_search_query(value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/api/v1/artifacts/{kind}/search", response_model=ArtifactSearchResult)
async def artifact_search(
    kind: ArtifactKind,
    http: Annotated[MetadataHTTP, Depends(get_metadata_http)],
    q: Annotated[str, Query(min_length=2, max_length=200)],
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
) -> ArtifactSearchResult:
    query = _query(q)
    try:
        result = await search_public(http, kind, query, limit)
        blocked = await held_live_ids(
            result.source, [item.source_id for item in result.items]
        )
        result.items = [item for item in result.items if item.source_id not in blocked]
        return result
    except MetadataThrottled as exc:
        raise HTTPException(
            status_code=503,
            detail="Metadata provider is temporarily rate limited",
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    except MetadataUnavailable as exc:
        raise HTTPException(
            status_code=502, detail="Metadata provider is unavailable"
        ) from exc


@router.get(
    "/api/v1/artifacts/{kind}/indexed/search",
    response_model=IndexedArtifactSearchResult,
)
async def indexed_artifact_search(
    kind: ArtifactKind,
    q: Annotated[str, Query(min_length=2, max_length=200)],
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
) -> IndexedArtifactSearchResult:
    return await _read_index(kind, _query(q), limit)


@router.get(
    "/api/v1/artifacts/{kind}/indexed/item", response_model=IndexedPublicArtifact
)
async def indexed_artifact_item(
    kind: ArtifactKind, id: Annotated[str, Query(min_length=1, max_length=250)]
) -> IndexedPublicArtifact:
    if not id.isprintable():
        raise HTTPException(status_code=422, detail="Invalid artifact identity")
    result = await _read_index(kind, id, 1, source_id=id)
    if not result.items:
        raise HTTPException(status_code=404, detail="Artifact not found")
    return result.items[0]


async def _read_index(
    kind: ArtifactKind, query: str, limit: int, *, source_id: str | None = None
) -> IndexedArtifactSearchResult:
    url = database_url()
    if not url:
        raise HTTPException(
            status_code=503, detail="Artifact storage is not configured"
        )
    try:
        async with await connect(url) as db:
            return await search_public_index(
                db, kind, query, limit, source_id=source_id
            )
    except psycopg.Error as exc:
        raise HTTPException(
            status_code=503, detail="Artifact storage is unavailable"
        ) from exc
