"""API contract shared by the public repository metadata providers."""

from datetime import UTC, datetime
from typing import Literal, get_args

from pydantic import BaseModel, Field

ArtifactKind = Literal["repository", "model", "dataset", "space"]
HubKind = Literal["model", "dataset", "space"]
ArtifactSource = Literal["github", "huggingface"]
ARTIFACT_KINDS = get_args(ArtifactKind)


def artifact_source(kind: ArtifactKind) -> ArtifactSource:
    return "github" if kind == "repository" else "huggingface"


def public_search_query(value: str) -> str:
    query = value.strip()
    if not 2 <= len(query) <= 200 or not query.isprintable():
        raise ValueError("Query must contain 2 to 200 printable characters")
    return query


class PublicArtifact(BaseModel):
    source: ArtifactSource
    kind: ArtifactKind
    source_id: str
    title: str
    source_url: str
    source_updated_at: datetime | None = None
    licenses: list[str]
    tags: list[str]
    stars: int | None = None
    likes: int | None = None
    downloads: int | None = None
    gated: bool | None = None
    purpose: str | None = None
    archived: bool | None = None
    # Used to verify a GitHub repository claim. Never include this in API output.
    github_owner_id: int | None = Field(default=None, exclude=True)


class ArtifactSearchResult(BaseModel):
    query: str
    source: ArtifactSource
    kind: ArtifactKind
    items: list[PublicArtifact]


class IndexedPublicArtifact(PublicArtifact):
    observed_at: datetime


class IndexedArtifactSearchResult(ArtifactSearchResult):
    items: list[IndexedPublicArtifact]


def metadata_count(value: object) -> int | None:
    return (
        value
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2**63
        else None
    )


def metadata_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(UTC) if stamp.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def metadata_description(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    # Keep plain text only, with the bound applied after normalizing whitespace.
    clean = " ".join(value.split())
    return clean[:400] if clean.isprintable() and clean else None


def metadata_labels(values: object) -> list[str]:
    if not isinstance(values, list):
        return []
    return list(
        dict.fromkeys(
            value
            for value in values[:200]
            if isinstance(value, str)
            and 0 < len(value) <= 128
            and value.isprintable()
            and value == value.strip()
        )
    )
