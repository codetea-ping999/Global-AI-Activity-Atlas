"""Run one scheduled catalog maintenance cycle from an operator-owned TOML plan."""

import tomllib
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from psycopg import AsyncConnection
from psycopg import Error as PostgresError
from psycopg.rows import DictRow

from app.connectors.artifacts import ARTIFACT_KINDS, ArtifactKind
from app.connectors.http import MetadataHTTP, MetadataThrottled, MetadataUnavailable
from app.connectors.openalex import OpenAlexClient
from app.ingestion import IngestionConfigurationError, ingest_openalex
from app.public_catalog import purge_expired_public, refresh_public_catalog

_MAINTENANCE_LOCK = 7649372211832
_PLAN_SECTIONS = {"openalex", "public"}


@dataclass(frozen=True)
class OpenAlexTarget:
    query: str
    max_pages: int


@dataclass(frozen=True)
class PublicTarget:
    kind: ArtifactKind
    query: str
    limit: int


@dataclass(frozen=True)
class Plan:
    public: tuple[PublicTarget, ...]
    openalex: tuple[OpenAlexTarget, ...]


def load_plan(path: Path) -> Plan:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise IngestionConfigurationError("could not read the catalog plan") from None
    if set(raw) - _PLAN_SECTIONS:
        raise IngestionConfigurationError(
            "the catalog plan accepts openalex and public sections"
        )
    public = tuple(_public_target(item) for item in _section(raw, "public"))
    openalex = tuple(_openalex_target(item) for item in _section(raw, "openalex"))
    return Plan(public=public, openalex=openalex)


def _section(raw: dict[str, Any], name: str) -> list[dict[str, Any]]:
    items = raw.get(name, [])
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise IngestionConfigurationError(f"[[{name}]] must be a list of tables")
    return items


def _bounded(
    item: dict[str, Any], key: str, default: int, high: int, section: str
) -> int:
    value = item.get(key, default)
    if type(value) is not int or not 1 <= value <= high:
        raise IngestionConfigurationError(
            f"{section}.{key} must be between 1 and {high}"
        )
    return value


def _query(item: dict[str, Any], section: str) -> str:
    query = item.get("query")
    if not isinstance(query, str) or not query.strip():
        raise IngestionConfigurationError(f"{section}.query is required")
    return query


def _public_target(item: dict[str, Any]) -> PublicTarget:
    if set(item) - {"kind", "query", "limit"}:
        raise IngestionConfigurationError(
            "public targets accept kind, query, and limit"
        )
    kind = item.get("kind")
    if kind not in ARTIFACT_KINDS:
        raise IngestionConfigurationError(
            "public.kind must be repository, model, dataset, or space"
        )
    return PublicTarget(
        kind, _query(item, "public"), _bounded(item, "limit", 10, 20, "public")
    )


def _openalex_target(item: dict[str, Any]) -> OpenAlexTarget:
    if set(item) - {"query", "max_pages"}:
        raise IngestionConfigurationError("openalex targets accept query and max_pages")
    return OpenAlexTarget(
        _query(item, "openalex"), _bounded(item, "max_pages", 3, 100, "openalex")
    )


@asynccontextmanager
async def maintenance_lock(db: AsyncConnection[DictRow]) -> AsyncIterator[bool]:
    """Hold a session-level lock so scheduled cycles never overlap on one database."""
    cursor = await db.execute(
        "SELECT pg_try_advisory_lock(%s) AS locked", (_MAINTENANCE_LOCK,)
    )
    row = await cursor.fetchone()
    locked = bool(row and row["locked"])
    try:
        yield locked
    finally:
        if locked:
            await db.execute("SELECT pg_advisory_unlock(%s)", (_MAINTENANCE_LOCK,))


async def run_cycle(
    db: AsyncConnection[DictRow],
    plan: Plan,
    public_http: Callable[[ArtifactKind], AbstractAsyncContextManager[MetadataHTTP]],
    openalex_client: Callable[[], AbstractAsyncContextManager[OpenAlexClient]],
) -> list[dict[str, object]]:
    """Return one result per target, identified by section position only.

    A provider that is rate limited is skipped for the rest of this cycle. Results
    never include the query, the provider's raw error, or a cursor.
    """
    results: list[dict[str, object]] = []
    try:
        results.append(
            {
                "target": "purge",
                "status": "success",
                "expired": await purge_expired_public(db),
            }
        )
    except PostgresError:
        results.append({"target": "purge", "status": "failed"})
    cooling: set[str] = set()
    for position, target in enumerate(plan.public, start=1):
        label = f"public[{position}]"
        provider = "github" if target.kind == "repository" else "huggingface"
        if provider in cooling:
            results.append({"target": label, "status": "cooldown"})
            continue
        try:
            async with public_http(target.kind) as http:
                refreshed = await refresh_public_catalog(
                    db, http, target.kind, target.query, target.limit
                )
            results.append(
                {"target": label, "status": "success", "indexed": refreshed.indexed}
            )
        except MetadataThrottled:
            cooling.add(provider)
            results.append({"target": label, "status": "cooldown"})
        except (MetadataUnavailable, IngestionConfigurationError):
            results.append({"target": label, "status": "failed"})
    if plan.openalex:
        await _run_openalex(db, plan.openalex, openalex_client, results)
    return results


async def _run_openalex(
    db: AsyncConnection[DictRow],
    targets: tuple[OpenAlexTarget, ...],
    openalex_client: Callable[[], AbstractAsyncContextManager[OpenAlexClient]],
    results: list[dict[str, object]],
) -> None:
    try:
        async with openalex_client() as client:
            for position, target in enumerate(targets, start=1):
                label = f"openalex[{position}]"
                try:
                    run = await ingest_openalex(
                        db, client, query=target.query, max_pages=target.max_pages
                    )
                except MetadataThrottled:
                    results.extend(
                        {"target": f"openalex[{index}]", "status": "cooldown"}
                        for index in range(position, len(targets) + 1)
                    )
                    return
                except (MetadataUnavailable, IngestionConfigurationError):
                    results.append({"target": label, "status": "failed"})
                    continue
                status = {"completed": "success", "paused": "paused"}.get(
                    run.status, "failed"
                )
                results.append({"target": label, "status": status})
    except IngestionConfigurationError:
        done = {str(item["target"]) for item in results}
        results.extend(
            {"target": f"openalex[{index}]", "status": "failed"}
            for index in range(1, len(targets) + 1)
            if f"openalex[{index}]" not in done
        )


def cycle_exit_code(results: list[dict[str, object]]) -> int:
    return 0 if all(item["status"] in {"success", "paused"} for item in results) else 1
