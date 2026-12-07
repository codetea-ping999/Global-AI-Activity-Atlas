"""Read anonymous results from GitHub's public repository search API."""

import re

from app.connectors.artifacts import (
    ArtifactSearchResult,
    PublicArtifact,
    metadata_count,
    metadata_description,
    metadata_labels,
    metadata_timestamp,
)
from app.connectors.http import MetadataHTTP, MetadataUnavailable

API_URL = "https://api.github.com"
API_HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
}
_NAME = re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}")


def valid_repository_name(name: str) -> bool:
    return bool(_NAME.fullmatch(name)) and name.rsplit("/", 1)[-1] not in {".", ".."}


class GitHubClient:
    def __init__(self, http: MetadataHTTP) -> None:
        self._http = http

    async def search(self, query: str, limit: int) -> ArtifactSearchResult:
        page = await self._http.read(
            "/search/repositories",
            [("q", f"{query} is:public"), ("per_page", str(limit))],
        )
        if not isinstance(page, dict) or not isinstance(page.get("items"), list):
            raise MetadataUnavailable
        items = _normalize_page(page["items"][:limit])
        return ArtifactSearchResult(
            query=query, source="github", kind="repository", items=items
        )


def _normalize_page(records: list[object]) -> list[PublicArtifact]:
    items: dict[str, PublicArtifact] = {}
    for record in records:
        if (
            not isinstance(record, dict)
            or record.get("private") is not False
            or record.get("visibility", "public") != "public"
        ):
            continue
        repo_id = metadata_count(record.get("id"))
        name = record.get("full_name")
        if (
            not repo_id
            or not isinstance(name, str)
            or not valid_repository_name(name)
            or str(repo_id) in items
        ):
            continue
        license_info = record.get("license")
        spdx = license_info.get("spdx_id") if isinstance(license_info, dict) else None
        archived = record.get("archived")
        owner = record.get("owner")
        owner_id = owner.get("id") if isinstance(owner, dict) else None
        if (
            not isinstance(owner_id, int)
            or isinstance(owner_id, bool)
            or not 0 < owner_id < 2**63
        ):
            owner_id = None
        items[str(repo_id)] = PublicArtifact(
            source="github",
            kind="repository",
            source_id=str(repo_id),
            title=name,
            source_url=f"https://github.com/{name}",
            source_updated_at=metadata_timestamp(record.get("updated_at")),
            licenses=metadata_labels([spdx]) if spdx != "NOASSERTION" else [],
            tags=metadata_labels(record.get("topics")),
            stars=metadata_count(record.get("stargazers_count")),
            purpose=metadata_description(record.get("description")),
            archived=archived if isinstance(archived, bool) else None,
            github_owner_id=owner_id,
        )
    return list(items.values())
