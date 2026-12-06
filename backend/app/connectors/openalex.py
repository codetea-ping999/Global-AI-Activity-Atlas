"""Conservative, read-only OpenAlex work search adapter.

Only public metadata needed for source attribution is retained. This adapter does
not follow any URL supplied by an upstream work or by the end user.
"""

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, Field

from app.telemetry import provider_request

OPENALEX_API = "https://api.openalex.org"
WORK_ID = re.compile(r"W[1-9][0-9]{0,29}")
_SELECT = "id,display_name,publication_date,doi,primary_location,updated_date"
_ATTEMPTS = 3
_MAX_WAIT_SECONDS = 30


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


class SyncError(Exception):
    """Stable, safe error code for ingestion checkpoints and operator output."""


@dataclass(frozen=True)
class UpdatedWork:
    work: ResearchWork
    updated_at: datetime
    is_pulled: bool


@dataclass(frozen=True)
class WorksPage:
    items: tuple[UpdatedWork, ...]
    next_cursor: str | None


class OpenAlexClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._sleep = sleep

    async def search_works(self, query: str, limit: int = 10) -> ResearchSearchResult:
        try:
            with provider_request("openalex") as observe_status:
                response = await self._client.get(
                    "/works",
                    params={
                        "search": query,
                        "per-page": limit,
                        "select": _SELECT,
                    },
                )
                observe_status(response.status_code)
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise UpstreamUnavailable("OpenAlex is currently unavailable") from exc

        if not isinstance(payload, dict) or not isinstance(
            payload.get("results"), list
        ):
            raise UpstreamUnavailable("Unexpected OpenAlex response shape")

        items: list[ResearchWork] = []
        for record in payload["results"]:
            work = _normalize_work(record)
            if work is not None:
                items.append(work)
        return ResearchSearchResult(query=query, items=items)

    async def updated_works(
        self, *, query: str, since: date, through: date, cursor: str
    ) -> WorksPage:
        """Fetch one page from a fixed inclusive UTC update window."""
        params = {
            "search": query,
            "filter": f"from_updated_date:{since},to_updated_date:{through}",
            "cursor": cursor,
            "per_page": "100",
            "corpus": "all",
            "include_pulled": "true",
            "select": f"{_SELECT},is_pulled",
        }
        payload = await self._request_page(params)
        if not isinstance(payload, dict):
            raise SyncError("invalid_page")
        meta, records = payload.get("meta"), payload.get("results")
        if (
            not isinstance(meta, dict)
            or "next_cursor" not in meta
            or not isinstance(records, list)
            or len(records) > 100
        ):
            raise SyncError("invalid_page")
        next_cursor = meta["next_cursor"]
        if next_cursor is not None and (
            not isinstance(next_cursor, str)
            or not 0 < len(next_cursor) <= 8192
            or not records
        ):
            raise SyncError("invalid_cursor")
        if next_cursor == cursor:
            raise SyncError("repeated_cursor")

        items = []
        for record in records:
            work = _normalize_work(record)
            updated_at = (
                _updated_at(record.get("updated_date")) if work is not None else None
            )
            if (
                work is None
                or updated_at is None
                or type(record.get("is_pulled")) is not bool
            ):
                # Advancing after dropping an update could leave a pulled work visible.
                raise SyncError("invalid_work")
            items.append(UpdatedWork(work, updated_at, record["is_pulled"]))
        return WorksPage(tuple(items), next_cursor)

    async def _request_page(self, params: dict[str, str]) -> Any:
        for attempt in range(_ATTEMPTS):
            delay = 2**attempt
            try:
                with provider_request("openalex") as observe_status:
                    response = await self._client.get("/works", params=params)
                    observe_status(response.status_code)
            except httpx.TransportError:
                error = "network_error"
            else:
                code = response.status_code
                if response.is_success:
                    try:
                        return response.json()
                    except ValueError:
                        raise SyncError("invalid_json") from None
                if code in {401, 403}:
                    raise SyncError("sync_access_denied")
                if code not in {408, 429} and not 500 <= code <= 599:
                    raise SyncError("upstream_rejected")
                error = "rate_limited" if code == 429 else "upstream_unavailable"
                retry_after = _retry_after_seconds(response.headers.get("Retry-After"))
                if retry_after is not None:
                    delay = max(delay, retry_after)
            if attempt + 1 == _ATTEMPTS or delay > _MAX_WAIT_SECONDS:
                raise SyncError(error) from None
            await self._sleep(delay)
        raise AssertionError("retry loop must return or fail")


def _normalize_work(record: Any) -> ResearchWork | None:
    if not isinstance(record, dict):
        return None

    work_id = record.get("id")
    title = record.get("display_name")
    prefix = "https://openalex.org/"
    if (
        not isinstance(work_id, str)
        or not work_id.startswith(prefix)
        or not WORK_ID.fullmatch(work_id.removeprefix(prefix))
    ):
        return None
    if not isinstance(title, str) or not title.strip() or "\x00" in title:
        return None

    primary_location = record.get("primary_location")
    landing_page_url = (
        primary_location.get("landing_page_url")
        if isinstance(primary_location, dict)
        else None
    )

    updated = _updated_at(record.get("updated_date"))
    try:
        return ResearchWork(
            source_id=work_id.removeprefix("https://openalex.org/"),
            source_url=work_id,
            title=title,
            doi=_web_url(record.get("doi")),
            publication_date=record.get("publication_date"),
            source_updated_date=None if updated is None else updated.date(),
            landing_page_url=_web_url(landing_page_url),
        )
    except ValueError:
        # Incomplete metadata should not abort the entire search response.
        return None


def _updated_at(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return (
            parsed.replace(tzinfo=UTC)
            if parsed.tzinfo is None
            else parsed.astimezone(UTC)
        )
    except (ValueError, OverflowError):
        return None


def _web_url(value: object) -> str | None:
    if not isinstance(value, str) or any(ord(char) <= 32 for char in value):
        return None
    try:
        url = urlsplit(value)
        if url.scheme in {"https", "http"} and url.hostname and url.username is None:
            return value
    except ValueError:
        pass
    return None


def _retry_after_seconds(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return max(0, int(value))
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            seconds = (when - datetime.now(UTC)).total_seconds()
            return max(0, int(seconds) + 1)
        except (ValueError, TypeError, OverflowError):
            return None
