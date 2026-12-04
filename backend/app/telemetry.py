"""Bounded Atlas metrics and request correlation."""

import json
import logging
import os
from asyncio import CancelledError
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from opentelemetry.metrics import Meter, NoOpMeter
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 120)
_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"})
_LOGGER = logging.getLogger("atlas.telemetry")


class TelemetryConfigurationError(ValueError):
    """Telemetry export is configured incorrectly."""


class AtlasMetrics:
    def __init__(self, meter: Meter) -> None:
        self.http_requests = meter.create_counter(
            "atlas.http.requests", unit="{request}"
        )
        self.http_duration = meter.create_histogram(
            "atlas.http.request.duration",
            unit="s",
            explicit_bucket_boundaries_advisory=_BUCKETS,
        )
        self.provider_requests = meter.create_counter(
            "atlas.provider.requests", unit="{request}"
        )
        self.provider_duration = meter.create_histogram(
            "atlas.provider.request.duration",
            unit="s",
            explicit_bucket_boundaries_advisory=_BUCKETS,
        )
        self.ingestion_runs = meter.create_counter("atlas.ingestion.runs", unit="{run}")
        self.ingestion_duration = meter.create_histogram(
            "atlas.ingestion.duration",
            unit="s",
            explicit_bucket_boundaries_advisory=_BUCKETS,
        )


_NOOP = AtlasMetrics(NoOpMeter("atlas"))
_CURRENT = ContextVar("atlas_metrics", default=_NOOP)


@contextmanager
def bind_metrics(metrics: AtlasMetrics) -> Iterator[None]:
    token = _CURRENT.set(metrics)
    try:
        yield
    finally:
        _CURRENT.reset(token)


@contextmanager
def telemetry_runtime(component: str) -> Iterator[AtlasMetrics]:
    endpoint = os.environ.get("ATLAS_OTLP_METRICS_ENDPOINT")
    if not endpoint:
        yield _NOOP
        return

    try:
        target = urlsplit(endpoint)
        valid = (
            not any(character.isspace() for character in endpoint)
            and target.scheme in {"http", "https"}
            and target.hostname is not None
            and target.port != 0
            and target.username is None
            and target.password is None
            and not target.query
            and not target.fragment
        )
    except ValueError:
        valid = False
    if not valid:
        raise TelemetryConfigurationError(
            "Set ATLAS_OTLP_METRICS_ENDPOINT to an HTTP(S) metrics receiver URL."
        )

    from opentelemetry.exporter.otlp.proto.http.metric_exporter import (
        OTLPMetricExporter,
    )
    from opentelemetry.sdk.metrics import Counter, Histogram, MeterProvider
    from opentelemetry.sdk.metrics.export import (
        AggregationTemporality,
        PeriodicExportingMetricReader,
    )
    from opentelemetry.sdk.resources import Resource

    attributes = {
        "service.name": "global-ai-activity-atlas",
        "atlas.component": component,
    }
    temporality = None
    if component == "ingestion":
        # One-shot CLI invocations contribute increments to shared series.
        temporality = {
            Counter: AggregationTemporality.DELTA,
            Histogram: AggregationTemporality.DELTA,
        }
    else:
        attributes["service.instance.id"] = uuid4().hex
    exporter = OTLPMetricExporter(
        endpoint=endpoint, timeout=2, preferred_temporality=temporality
    )
    reader = PeriodicExportingMetricReader(
        exporter, export_interval_millis=30_000, export_timeout_millis=2_000
    )
    provider = MeterProvider(
        resource=Resource(attributes),
        metric_readers=[reader],
        shutdown_on_exit=False,
    )
    try:
        yield AtlasMetrics(provider.get_meter("atlas"))
    finally:
        provider.shutdown(timeout_millis=5_000)


@contextmanager
def provider_request(provider: str | None) -> Iterator[Callable[[int], None]]:
    outcome = "failed"
    start = monotonic()

    def status(code: int) -> None:
        nonlocal outcome
        outcome = (
            "throttled"
            if code == 429
            else ("success" if 200 <= code < 300 else "http_error")
        )

    try:
        yield status
    except (httpx.TimeoutException, TimeoutError):
        outcome = "timeout"
        raise
    except httpx.TransportError:
        outcome = "transport_error"
        raise
    except CancelledError:
        outcome = "cancelled"
        raise
    finally:
        if provider is not None:
            labels = {"provider": provider, "outcome": outcome}
            metrics = _CURRENT.get()
            metrics.provider_requests.add(1, labels)
            metrics.provider_duration.record(monotonic() - start, labels)


@contextmanager
def ingestion_run(source: str) -> Iterator[Callable[[str], None]]:
    start = monotonic()
    outcome = "failed"
    run_id = uuid4().hex

    def finish(result: str) -> None:
        nonlocal outcome
        outcome = result

    try:
        yield finish
    except (CancelledError, KeyboardInterrupt):
        outcome = "cancelled"
        raise
    finally:
        labels = {"source": source, "outcome": outcome}
        metrics = _CURRENT.get()
        metrics.ingestion_runs.add(1, labels)
        metrics.ingestion_duration.record(monotonic() - start, labels)
        level = logging.WARNING if outcome in {"failed", "throttled"} else logging.INFO
        _LOGGER.log(
            level,
            json.dumps({"event": "ingestion_finished", "run_id": run_id, **labels}),
        )


class RequestMetrics:
    """Measure requests using matched route templates and generated correlation IDs."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        metrics = getattr(scope["app"].state, "atlas_metrics", _NOOP)
        request_id = uuid4().hex
        scope.setdefault("state", {})["atlas_request_id"] = request_id
        start = monotonic()
        status = 500
        cancelled = False

        async def send_response(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["x-request-id"] = request_id
            await send(message)

        with bind_metrics(metrics):
            try:
                await self.app(scope, receive, send_response)
            except CancelledError:
                cancelled = True
                raise
            finally:
                route = getattr(scope.get("route"), "path", None) or "<unmatched>"
                method = scope["method"]
                labels = {
                    "route": route,
                    "method": method if method in _METHODS else "OTHER",
                    "status_class": "cancelled" if cancelled else f"{status // 100}xx",
                }
                metrics.http_requests.add(1, labels)
                metrics.http_duration.record(monotonic() - start, labels)
                if status >= 500 and not cancelled:
                    _LOGGER.warning(
                        json.dumps(
                            {
                                "event": "http_request_failed",
                                "request_id": request_id,
                                **labels,
                            }
                        )
                    )
