"""Read public Hub metadata without fetching card files, weights or Space code."""

import re

from app.connectors.artifacts import (
    ArtifactSearchResult,
    HubKind,
    PublicArtifact,
    metadata_count,
    metadata_description,
    metadata_labels,
    metadata_timestamp,
)
from app.connectors.http import MetadataHTTP, MetadataUnavailable

API_URL = "https://huggingface.co"
_PATHS = {"model": "models", "dataset": "datasets", "space": "spaces"}
_PART = r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,95}"
HUB_REPOSITORY_NAME = re.compile(rf"{_PART}/{_PART}")


class HuggingFaceClient:
    def __init__(self, http: MetadataHTTP) -> None:
        self._http = http

    async def search(
        self, kind: HubKind, query: str, limit: int
    ) -> ArtifactSearchResult:
        path = _PATHS[kind]
        fields = ["private", "tags", "lastModified", "likes"]
        if kind == "space":
            fields.extend(("cardData", "visibility"))
        else:
            fields.extend(("downloads", "gated"))
        if kind == "model":
            fields.append("pipeline_tag")
        page = await self._http.read(
            f"/api/{path}",
            [
                ("search", query),
                ("limit", str(limit)),
                *(("expand[]", field) for field in fields),
            ],
        )
        if not isinstance(page, list):
            raise MetadataUnavailable
        items = _normalize_page(kind, page[:limit])
        return ArtifactSearchResult(
            query=query, source="huggingface", kind=kind, items=items
        )


def _normalize_page(kind: HubKind, records: list[object]) -> list[PublicArtifact]:
    items: dict[str, PublicArtifact] = {}
    url_prefix = "" if kind == "model" else f"/{_PATHS[kind]}"
    for record in records:
        if not isinstance(record, dict) or record.get("private") is not False:
            continue
        if kind == "space" and record.get("visibility") != "public":
            continue
        name = record.get("id")
        if (
            not isinstance(name, str)
            or not HUB_REPOSITORY_NAME.fullmatch(name)
            or name in items
        ):
            continue
        tags = metadata_labels(record.get("tags"))
        license_tags = [
            tag.removeprefix("license:") for tag in tags if tag.startswith("license:")
        ]
        if kind == "space":
            card = record.get("cardData")
            declared = card.get("license") if isinstance(card, dict) else None
            license_tags.extend(
                metadata_labels(declared if isinstance(declared, list) else [declared])
            )
        gated = record.get("gated") if kind != "space" else None
        items[name] = PublicArtifact(
            source="huggingface",
            kind=kind,
            source_id=f"{kind}:{name}",
            title=name,
            source_url=f"{API_URL}{url_prefix}/{name}",
            source_updated_at=metadata_timestamp(record.get("lastModified")),
            licenses=metadata_labels(license_tags),
            tags=tags,
            likes=metadata_count(record.get("likes")),
            downloads=metadata_count(record.get("downloads"))
            if kind != "space"
            else None,
            gated=False
            if gated is False
            else True
            if gated in ("auto", "manual")
            else None,
            purpose=metadata_description(record.get("pipeline_tag"))
            if kind == "model"
            else None,
        )
    return list(items.values())
