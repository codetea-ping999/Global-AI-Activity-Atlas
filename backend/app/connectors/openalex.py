"""Conservative, read-only OpenAlex work search adapter.

Only public metadata needed for source attribution is retained. This adapter does
not follow any URL supplied by an upstream work or by the end user.
"""

from datetime import date
from typing import Any

import httpx
from pydantic import BaseModel, Field


OPENALEX_API = "https://api.openalex.org"


class ResearchWork(BaseModel):
    source: str = "openalex"
    source_id: str
    title: str
    source_url: str
    doi: str | None = None
    publication_date: date | None = None
    landing_page_url: str | None = None
    source_updated_date: date | None = None


class ResearchSearchResult(BaseModel):
    query: str
    items: list[ResearchWork] = Field(default_factory=list)
    source: str = "openalex"


class UpstreamUnavailable(Exception):
    """An upstream service did not return a usable response."""


class OpenAlexClient:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def search_works(self, query: str, limit: int = 10) -> ResearchSearchResult:
        try:
            response = await self._client.get(
                "/works",
                params={
                    "search": query,
                    "per-page": limit,
                    "select": "id,display_name,publication_date,doi,primary_location,updated_date",
                },
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise UpstreamUnavailable("OpenAlex is currently unavailable") from exc

        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise UpstreamUnavailable("Unexpected OpenAlex response shape")

        items: list[ResearchWork] = []
        for record in payload["results"]:
            work = _normalize_work(record)
            if work is not None:
                items.append(work)
        return ResearchSearchResult(query=query, items=items)


def _normalize_work(record: Any) -> ResearchWork | None:
    if not isinstance(record, dict):
        return None

    work_id = record.get("id")
    title = record.get("display_name")
    if not isinstance(work_id, str) or not work_id.startswith("https://openalex.org/W"):
        return None
    if not isinstance(title, str) or not title.strip():
        return None

    primary_location = record.get("primary_location")
    landing_page_url = (
        primary_location.get("landing_page_url")
        if isinstance(primary_location, dict)
        else None
    )

    try:
        return ResearchWork(
            source_id=work_id.removeprefix("https://openalex.org/"),
            source_url=work_id,
            title=title,
            doi=record.get("doi"),
            publication_date=record.get("publication_date"),
            source_updated_date=record.get("updated_date"),
            landing_page_url=landing_page_url,
        )
    except ValueError:
        # Incomplete metadata should not abort the entire search response.
        return None
