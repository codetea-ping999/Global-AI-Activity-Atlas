"""Rank related public artifacts without changing their identities."""

import asyncio
import json
import math
import os
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel

Source = Literal["openalex", "github", "huggingface"]
RelationKind = Literal["same_artifact", "similar_goal", "complementary"]
ReviewStatus = Literal["candidate", "confirmed", "rejected"]
Ranking = Literal["keyword", "embedding", "hybrid"]
SOURCES = ("openalex", "github", "huggingface")
HOSTS = {
    "openalex": "openalex.org",
    "github": "github.com",
    "huggingface": "huggingface.co",
}
_MODELS = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:-]{0,99}")
_DOI = re.compile(r"https://doi\.org/(10\.\d{4,9}/[^\s?#]+)", re.IGNORECASE)
_JAPANESE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]+")
_WORD = re.compile(r"[^\W_]+")
_LINK = re.compile(r"https://[^\s<>\[\]{}()\"']+")
_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "as",
        "at",
        "by",
        "for",
        "from",
        "in",
        "is",
        "of",
        "on",
        "or",
        "the",
        "to",
        "using",
        "with",
    ]
)
_MAX_EMBED_TEXTS = 120
_MAX_EMBED_BYTES = 1024 * 1024


@dataclass(frozen=True)
class Artifact:
    source: Source
    source_id: str
    kind: str
    title: str
    source_url: str
    observed_at: datetime
    purpose: str | None = None
    tags: tuple[str, ...] = ()
    doi: str | None = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.source, self.source_id)

    @property
    def text(self) -> str:
        return " ".join((self.title, self.purpose or "", *self.tags))[:1200]


class SourceEvidence(BaseModel):
    source_url: str
    observed_at: datetime
    field: Literal["catalog_metadata", "doi", "purpose"]
    value: str


class Suggestion(BaseModel):
    source: Source
    source_id: str
    kind: str
    title: str
    source_url: str
    relation: RelationKind
    reason: Literal["shared_doi", "source_link", "shared_terms", "embedding_similarity"]
    score: float
    review_status: ReviewStatus
    shared_terms: list[str]
    evidence: list[SourceEvidence]


class RelatedArtifacts(BaseModel):
    ranking: Ranking
    items: list[Suggestion]


def japanese_bigrams(value: str) -> set[str]:
    value = unicodedata.normalize("NFKC", value)
    return {
        word[index : index + 2]
        for word in _JAPANESE.findall(value)
        for index in range(len(word) - 1)
    }


def keywords(value: str) -> set[str]:
    value = unicodedata.normalize("NFKC", value).casefold()
    words = _WORD.findall(_JAPANESE.sub(" ", value))
    return japanese_bigrams(value) | {
        word for word in words if len(word) > 1 and word not in _STOP
    }


def _source_link(value: str) -> tuple[str, str] | None:
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    if (
        url.scheme != "https"
        or url.netloc not in HOSTS.values()
        or not url.path.strip("/")
    ):
        return None
    path = url.path.rstrip("/")
    if url.netloc == "github.com":
        path = path.casefold()
    return (url.netloc, path)


def links_to(subject: Artifact, target: Artifact) -> bool:
    target_url = _source_link(target.source_url)
    return target_url is not None and any(
        _source_link(url.rstrip(".,!;:")) == target_url
        for url in _LINK.findall(subject.purpose or "")
    )


def normalized_doi(doi: str | None) -> str | None:
    match = _DOI.fullmatch(doi or "")
    return match[1].casefold() if match else None


def _evidence(
    item: Artifact,
    field: Literal["catalog_metadata", "doi", "purpose"],
    value: str,
) -> SourceEvidence:
    return SourceEvidence(
        source_url=item.source_url,
        observed_at=item.observed_at,
        field=field,
        value=value,
    )


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(left * right for left, right in zip(a, b, strict=True))
    length = math.hypot(*a) * math.hypot(*b)
    return max(0.0, min(1.0, dot / length)) if length else 0.0


def rank(
    anchor: Artifact,
    candidates: Sequence[Artifact],
    *,
    vectors: list[list[float]] | None = None,
    reviews: dict[tuple[tuple[str, str], RelationKind], ReviewStatus] | None = None,
    embedding_only: bool = False,
    limit: int = 5,
) -> RelatedArtifacts:
    """A DOI match is the only rule that can emit a same_artifact candidate."""
    anchor_terms = keywords(anchor.text)
    doi = normalized_doi(anchor.doi)
    ranked = []
    for index, candidate in enumerate(candidates):
        if candidate.key == anchor.key:
            continue
        terms = keywords(candidate.text)
        common = sorted(anchor_terms & terms, key=lambda term: (-len(term), term))
        lexical = (
            len(common) / math.sqrt(len(anchor_terms) * len(terms)) if common else 0
        )
        semantic = _cosine(vectors[0], vectors[index + 1]) if vectors else 0
        relation: RelationKind
        reason: Literal[
            "shared_doi", "source_link", "shared_terms", "embedding_similarity"
        ]
        anchor_links = links_to(anchor, candidate)
        if (
            anchor.source == candidate.source == "openalex"
            and doi
            and doi == normalized_doi(candidate.doi)
        ):
            relation, reason, score = "same_artifact", "shared_doi", 1.0
            evidence = [
                _evidence(item, "doi", item.doi or "") for item in (anchor, candidate)
            ]
        elif anchor_links or links_to(candidate, anchor):
            relation, reason, score = "complementary", "source_link", 1.0
            referring, linked = (
                (anchor, candidate) if anchor_links else (candidate, anchor)
            )
            evidence = [
                _evidence(referring, "purpose", referring.purpose or ""),
                _evidence(linked, "catalog_metadata", linked.title),
            ]
        else:
            semantic_match = semantic >= 0.55
            lexical_match = lexical >= 0.15 and not embedding_only
            if not semantic_match and not lexical_match:
                continue
            relation = "similar_goal"
            reason = "shared_terms" if lexical_match else "embedding_similarity"
            score = max(
                lexical if lexical_match else 0, semantic * 0.8 if semantic_match else 0
            )
            evidence = [
                _evidence(item, "catalog_metadata", item.text)
                for item in (anchor, candidate)
            ]
        status = (reviews or {}).get((candidate.key, relation), "candidate")
        if status == "rejected":
            continue
        ranked.append(
            Suggestion(
                source=candidate.source,
                source_id=candidate.source_id,
                source_url=candidate.source_url,
                kind=candidate.kind,
                title=candidate.title,
                relation=relation,
                reason=reason,
                score=round(score, 4),
                review_status=status,
                shared_terms=common[:8],
                evidence=evidence,
            )
        )
    order = {"same_artifact": 0, "complementary": 1, "similar_goal": 2}
    ranked.sort(
        key=lambda item: (
            order[item.relation],
            -item.score,
            item.source,
            item.source_id,
        )
    )
    mode = "keyword" if vectors is None else "embedding" if embedding_only else "hybrid"
    return RelatedArtifacts(ranking=mode, items=ranked[:limit])


def embedding_settings() -> tuple[str, int] | None:
    model = os.environ.get("ATLAS_EMBED_MODEL", "")
    port = os.environ.get("ATLAS_EMBED_PORT", "11434")
    if not _MODELS.fullmatch(model) or not re.fullmatch(r"\d{1,5}", port):
        return None
    port_number = int(port)
    return (model, port_number) if 1 <= port_number <= 65535 else None


async def embed(
    texts: Sequence[str], model: str, port: int
) -> list[list[float]] | None:
    """Optional local Ollama inference, with bounded CPU wait and keyword fallback."""
    if not 1 <= len(texts) <= _MAX_EMBED_TEXTS or any(
        len(text) > 1200 for text in texts
    ):
        return None
    try:
        async with (
            asyncio.timeout(4),
            httpx.AsyncClient(trust_env=False, follow_redirects=False) as client,
            client.stream(
                "POST",
                f"http://127.0.0.1:{port}/api/embed",
                headers={"Accept-Encoding": "identity"},
                json={
                    "model": model,
                    "input": list(texts),
                    "truncate": True,
                    "dimensions": 256,
                },
            ) as response,
        ):
            response.raise_for_status()
            if (
                response.headers.get("Content-Encoding", "identity").lower()
                != "identity"
            ):
                return None
            data = bytearray()
            async for chunk in response.aiter_bytes(8192):
                if len(data) + len(chunk) > _MAX_EMBED_BYTES:
                    return None
                data.extend(chunk)
            body = json.loads(data)
    except (httpx.HTTPError, TimeoutError, ValueError, RecursionError):
        return None
    if not isinstance(body, dict):
        return None
    vectors = body.get("embeddings")
    if not isinstance(vectors, list) or len(vectors) != len(texts):
        return None
    if any(
        not isinstance(vector, list)
        or len(vector) != 256
        or not all(type(value) in (int, float) and -1 <= value <= 1 for value in vector)
        or not any(vector)
        for vector in vectors
    ):
        return None
    return vectors
