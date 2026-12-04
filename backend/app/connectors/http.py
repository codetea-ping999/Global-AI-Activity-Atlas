"""Helpers for bounded, read-only requests to metadata providers."""

import asyncio
import json
import math
import re
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from threading import Lock
from time import monotonic, time

import httpx

from app.telemetry import provider_request

_ATTEMPTS = 3
_ATTEMPT_TIMEOUT_SECONDS = 6
_MAX_RESPONSE_BYTES = 1024 * 1024
_DEFAULT_COOLDOWN_SECONDS = 60
_MAX_COOLDOWN_SECONDS = 24 * 60 * 60


class MetadataUnavailable(Exception):
    """The upstream service did not return usable public metadata."""


class MetadataThrottled(MetadataUnavailable):
    def __init__(self, retry_after: int) -> None:
        self.retry_after = retry_after


def retry_after_seconds(value: str | None) -> int | None:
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


class RequestBudget:
    """Share rolling request windows and the upstream cooldown in one process."""

    def __init__(
        self,
        *windows: tuple[int, int],
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._windows = [(count, seconds, deque[float]()) for count, seconds in windows]
        self._clock = clock
        self._cooldown_until = 0.0
        self._lock = Lock()

    def reserve(self) -> None:
        with self._lock:
            now = self._clock()
            wait = self._cooldown_until - now
            for count, seconds, started in self._windows:
                while started and started[0] + seconds <= now:
                    started.popleft()
                if len(started) >= count:
                    wait = max(wait, started[0] + seconds - now)
            if wait > 0:
                raise MetadataThrottled(math.ceil(wait))
            for _, _, started in self._windows:
                started.append(now)

    def defer(self, seconds: int) -> None:
        with self._lock:
            self._cooldown_until = max(self._cooldown_until, self._clock() + seconds)

    def cooldown_seconds(self) -> int:
        with self._lock:
            return max(0, math.ceil(self._cooldown_until - self._clock()))


def _quota_wait(headers: httpx.Headers) -> int | None:
    """Read GitHub's reset epoch or the Hub API's quota window in seconds."""
    if headers.get("X-RateLimit-Remaining") == "0":
        reset = headers.get("X-RateLimit-Reset", "")
        if reset.isascii() and reset.isdecimal() and len(reset) <= 12:
            return max(1, math.ceil(int(reset) - time()))
        return _DEFAULT_COOLDOWN_SECONDS

    limit = headers.get("RateLimit", "")
    if re.search(r"(?:^|;)\s*r\s*=\s*0\s*(?:;|$)", limit):
        remaining = re.search(r"(?:^|;)\s*t\s*=\s*([0-9]{1,8})\s*(?:;|$)", limit)
        return max(1, int(remaining[1])) if remaining else _DEFAULT_COOLDOWN_SECONDS
    return None


class MetadataHTTP:
    """Fetch a single bounded JSON page from the client's configured provider."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        budget: RequestBudget,
        *,
        provider: str | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._budget = budget
        self._provider = provider
        self._sleep = sleep

    def cooldown_seconds(self) -> int:
        return self._budget.cooldown_seconds()

    async def read(self, path: str, params: list[tuple[str, str]]) -> object:
        for attempt in range(_ATTEMPTS):
            self._budget.reserve()
            try:
                with provider_request(self._provider) as observe_status:
                    async with asyncio.timeout(_ATTEMPT_TIMEOUT_SECONDS):
                        return await self._read_once(path, params, observe_status)
            except (httpx.TransportError, TimeoutError, _RetryableResponse):
                if attempt + 1 == _ATTEMPTS:
                    raise MetadataUnavailable from None
                await self._sleep(2**attempt)
            except (ValueError, RecursionError, httpx.DecodingError):
                raise MetadataUnavailable from None
        raise AssertionError("retry loop must return or fail")

    async def _read_once(
        self,
        path: str,
        params: list[tuple[str, str]],
        observe_status: Callable[[int], None],
    ) -> object:
        async with self._client.stream(
            "GET", path, params=params, follow_redirects=False
        ) as response:
            code = response.status_code
            observe_status(code)
            quota_wait = _quota_wait(response.headers)
            if response.is_success:
                if quota_wait is not None:
                    self._budget.defer(min(quota_wait, _MAX_COOLDOWN_SECONDS))
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise MetadataUnavailable
                data = bytearray()
                async for chunk in response.aiter_bytes(8192):
                    if len(data) + len(chunk) > _MAX_RESPONSE_BYTES:
                        raise MetadataUnavailable
                    data.extend(chunk)
                return json.loads(data)

            retry_after = retry_after_seconds(response.headers.get("Retry-After"))
            if code in {403, 429} or (
                (code == 408 or 500 <= code < 600) and retry_after is not None
            ):
                candidates = [delay for delay in (retry_after, quota_wait) if delay]
                wait = max(candidates, default=_DEFAULT_COOLDOWN_SECONDS)
                # Cap malformed or extreme cooldown headers to a bounded local outage.
                wait = min(wait, _MAX_COOLDOWN_SECONDS)
                self._budget.defer(wait)
                raise MetadataThrottled(wait)
            if code == 408 or 500 <= code < 600:
                raise _RetryableResponse
            raise MetadataUnavailable


class _RetryableResponse(Exception):
    pass
