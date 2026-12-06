"""Verify actual metrics, safe diagnostics and local OTLP delivery."""

import asyncio
import io
import json
import logging
import os
import re
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsServiceRequest,
)
from opentelemetry.proto.metrics.v1.metrics_pb2 import AGGREGATION_TEMPORALITY_DELTA
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from app.cli import main as cli_main
from app.connectors.http import MetadataHTTP, RequestBudget
from app.main import app
from app.telemetry import (
    AtlasMetrics,
    TelemetryConfigurationError,
    bind_metrics,
    ingestion_run,
    telemetry_runtime,
)

_PRIVATE = "private-query-and-exception-text"


def _points(reader: InMemoryMetricReader) -> dict:
    data = reader.get_metrics_data()
    assert data is not None
    return {
        metric.name: metric.data.data_points
        for resource in data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
    }


class TelemetryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.reader = InMemoryMetricReader()
        self.provider = MeterProvider(
            metric_readers=[self.reader], shutdown_on_exit=False
        )
        self.addCleanup(self.provider.shutdown)
        self.metrics = AtlasMetrics(self.provider.get_meter("atlas.tests"))

    async def test_http_uses_templates_and_ignores_client_identifiers(self) -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://atlas.test"
        ) as client:
            with (
                patch.object(app.state, "atlas_metrics", self.metrics, create=True),
                patch("app.main.database_url", return_value=None),
                self.assertLogs("atlas.telemetry", level=logging.WARNING) as logs,
            ):
                replies = await asyncio.gather(
                    *(
                        client.get(
                            f"/api/v1/research/stored/W{index + 100}",
                            params={"q": _PRIVATE},
                            headers={"X-Request-ID": _PRIVATE},
                        )
                        for index in range(20)
                    )
                )
                missing = await client.get(f"/{_PRIVATE}")
        identifiers = {response.headers["X-Request-ID"] for response in replies}
        self.assertEqual(len(identifiers), 20)
        self.assertTrue(
            all(re.fullmatch(r"[a-f0-9]{32}", item) for item in identifiers)
        )
        self.assertTrue(all(response.status_code == 503 for response in replies))
        self.assertEqual(missing.status_code, 404)

        points = _points(self.reader)
        requests = {
            (point.attributes["route"], point.attributes["status_class"]): point.value
            for point in points["atlas.http.requests"]
        }
        self.assertEqual(
            requests,
            {
                ("/api/v1/research/stored/{source_id}", "5xx"): 20,
                ("<unmatched>", "4xx"): 1,
            },
        )
        durations = points["atlas.http.request.duration"]
        self.assertEqual(sum(point.count for point in durations), 21)
        self.assertTrue(
            all(sum(point.bucket_counts) == point.count for point in durations)
        )
        events = [json.loads(record.getMessage()) for record in logs.records]
        self.assertEqual({event["request_id"] for event in events}, identifiers)
        self.assertNotIn(_PRIVATE, repr((points, events)))

    async def test_unexpected_errors_remain_correlated_and_safe(self) -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://atlas.test",
        ) as client:
            with (
                patch("app.main.database_url", return_value="unused"),
                patch("app.main.connect", side_effect=RuntimeError(_PRIVATE)),
                self.assertLogs("atlas.telemetry", level=logging.WARNING) as logs,
            ):
                reply = await client.get("/api/v1/research/stored/W100")
        self.assertEqual(reply.status_code, 500)
        self.assertEqual(reply.json(), {"detail": "Internal server error"})
        event = json.loads(logs.records[0].getMessage())
        self.assertEqual(event["request_id"], reply.headers["X-Request-ID"])
        self.assertNotIn(_PRIVATE, logs.output[0])

    async def test_provider_retries_and_ingestion_emit_bounded_outcomes(self) -> None:
        statuses = iter([500, 200])

        async def no_wait(_delay: float) -> None:
            pass

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(next(statuses), json={})
            ),
            base_url="https://provider.example",
        ) as client:
            with (
                bind_metrics(self.metrics),
                self.assertLogs("atlas.telemetry", logging.INFO),
            ):
                with ingestion_run("github") as finish:
                    http = MetadataHTTP(
                        client, RequestBudget(), provider="github", sleep=no_wait
                    )
                    self.assertEqual(await http.read("/example", [("q", _PRIVATE)]), {})
                    finish("completed")
                with self.assertRaises(RuntimeError), ingestion_run("openalex"):
                    raise RuntimeError(_PRIVATE)
        points = _points(self.reader)
        providers = points["atlas.provider.requests"]
        self.assertEqual(
            {point.attributes["outcome"] for point in providers},
            {
                "success",
                "http_error",
            },
        )
        runs = points["atlas.ingestion.runs"]
        self.assertEqual(
            {
                (point.attributes["source"], point.attributes["outcome"])
                for point in runs
            },
            {
                ("github", "completed"),
                ("openalex", "failed"),
            },
        )
        self.assertNotIn(_PRIVATE, repr(points))


class ExportTests(unittest.TestCase):
    def test_bad_endpoint_reports_the_setting_without_echoing_it(self) -> None:
        with patch.dict(
            os.environ, {"ATLAS_OTLP_METRICS_ENDPOINT": f"https://{_PRIVATE}@sender"}
        ):
            with self.assertRaises(TelemetryConfigurationError) as raised:
                with telemetry_runtime("api"):
                    self.fail("invalid endpoint started telemetry")
        self.assertNotIn(_PRIVATE, str(raised.exception))

    def test_api_and_cli_deliver_otlp_metrics_on_shutdown(self) -> None:
        payloads = []

        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                payload = ExportMetricsServiceRequest()
                payload.ParseFromString(
                    self.rfile.read(int(self.headers["Content-Length"]))
                )
                payloads.append((self.path, payload))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *_args) -> None:
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                port = server.server_address[1]
                with (
                    patch.dict(
                        os.environ,
                        {
                            "ATLAS_OTLP_METRICS_ENDPOINT": f"http://127.0.0.1:{port}/v1/metrics",
                            "OTEL_EXPORTER_OTLP_METRICS_COMPRESSION": "none",
                            "NO_PROXY": "127.0.0.1",
                            "ATLAS_DATABASE_URL": "postgresql://unused",
                            "OPENALEX_API_KEY": "",
                        },
                    ),
                    patch(
                        "sys.argv", ["atlas", "ingest-openalex", "--query", _PRIVATE]
                    ),
                    patch("sys.stderr", io.StringIO()) as stderr,
                    self.assertLogs("atlas.telemetry", level=logging.WARNING),
                ):
                    with TestClient(app) as client:
                        self.assertEqual(client.get("/api/v1/health").status_code, 200)
                    self.assertEqual(cli_main(), 1)
                    self.assertNotIn(_PRIVATE, stderr.getvalue())
            finally:
                server.shutdown()
                thread.join(timeout=2)
        exported = {}
        for path, payload in payloads:
            self.assertEqual(path, "/v1/metrics")
            self.assertNotIn(_PRIVATE, str(payload))
            for resource in payload.resource_metrics:
                attributes = {
                    attr.key: attr.value.string_value
                    for attr in resource.resource.attributes
                }
                exported[attributes["atlas.component"]] = resource, attributes
        self.assertEqual(set(exported), {"api", "ingestion"})
        api_resource, _ = exported["api"]
        self.assertIn(
            "atlas.http.request.duration",
            {
                metric.name
                for scope in api_resource.scope_metrics
                for metric in scope.metrics
            },
        )
        resource, attributes = exported["ingestion"]
        self.assertNotIn("service.instance.id", attributes)
        metric = next(
            metric
            for scope in resource.scope_metrics
            for metric in scope.metrics
            if metric.name == "atlas.ingestion.runs"
        )
        self.assertEqual(
            metric.sum.aggregation_temporality, AGGREGATION_TEMPORALITY_DELTA
        )
        point = metric.sum.data_points[0]
        self.assertEqual(point.as_int, 1)
        self.assertEqual(
            {attr.key: attr.value.string_value for attr in point.attributes},
            {"source": "openalex", "outcome": "failed"},
        )
