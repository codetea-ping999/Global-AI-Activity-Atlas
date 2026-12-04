"""Read currently visible catalog data and store operator relation reviews."""

from typing import Annotated, Any, Literal
from uuid import UUID

import psycopg
from fastapi import APIRouter, HTTPException, Query
from psycopg import AsyncConnection
from psycopg.rows import DictRow

from app.database import connect, database_url
from app.ingestion import artifact_id
from app.public_catalog import CATALOG_RETENTION
from app.related import (
    Artifact,
    RelatedArtifacts,
    RelationKind,
    Source,
    embed,
    embedding_settings,
    japanese_bigrams,
    keywords,
    links_to,
    normalized_doi,
    rank,
)

router = APIRouter(prefix="/api/v1/relations", tags=["relations"])

_VISIBLE = """a.source IN ('openalex', 'github', 'huggingface')
    AND NOT a.is_pulled
    AND (a.source = 'openalex' OR a.observed_at > statement_timestamp() - %(retention)s)"""
_FIELDS = """
    SELECT jsonb_object_agg(e.source_field, e.value) AS fields
    FROM evidence e
    WHERE e.artifact_id = a.id AND e.observed_at = a.observed_at
          AND e.source_url = a.canonical_url AND e.review_status = 'source_reported'
          AND (
              (a.source = 'openalex' AND e.extraction_method = 'openalex_api' AND e.source_field = 'doi')
              OR (a.source IN ('github', 'huggingface')
                  AND e.extraction_method = a.source || '_metadata_api'
                  AND e.source_field IN ('purpose', 'tags'))
          )
"""


def _artifact(row: DictRow) -> Artifact:
    fields = row["fields"] or {}
    tags = fields.get("tags")
    return Artifact(
        source=row["source"],
        source_id=row["source_native_id"],
        kind=row["kind"],
        title=row["title"],
        source_url=row["canonical_url"],
        observed_at=row["observed_at"],
        doi=fields["doi"] if isinstance(fields.get("doi"), str) else None,
        purpose=fields["purpose"] if isinstance(fields.get("purpose"), str) else None,
        tags=tuple(tag for tag in tags if isinstance(tag, str))
        if isinstance(tags, list)
        else (),
    )


async def _read(
    db: AsyncConnection[DictRow], identifiers: list[UUID], *, lock: bool = False
) -> dict[UUID, Artifact]:
    row_lock = "FOR SHARE OF a" if lock else ""
    # Only constant SQL fragments are interpolated. All data is bound as parameters.
    cursor = await db.execute(
        f"""SELECT a.*, e.fields
            FROM artifacts a
            LEFT JOIN LATERAL ({_FIELDS}) e ON true
            WHERE {_VISIBLE} AND a.id = ANY(%(ids)s)
            ORDER BY a.id {row_lock}""",
        {"ids": identifiers, "retention": CATALOG_RETENTION},
    )
    return {row["id"]: _artifact(row) for row in await cursor.fetchall()}


async def _candidate_rows(
    db: AsyncConnection[DictRow],
    identifier: UUID,
    anchor: Artifact,
    use_embeddings: bool,
) -> list[DictRow]:
    # OR across terms so that an artifact needs only a subset of the anchor's words.
    # Tokenization above leaves letters and numbers only, so no tsquery operators
    # from the original metadata can enter this expression.
    doi = normalized_doi(anchor.doi)
    terms = sorted(keywords(anchor.text), key=lambda word: (-len(word), word))[:40]
    japanese = [f"%{term}%" for term in sorted(japanese_bigrams(anchor.text))[:12]]
    cursor = await db.execute(
        f"""WITH providers(source) AS (VALUES ('openalex'), ('github'), ('huggingface')),
            lexical AS (
                SELECT pick.id FROM providers p
                CROSS JOIN LATERAL (
                    SELECT id FROM artifacts a
                    WHERE {_VISIBLE} AND source = p.source AND id <> %(anchor)s
                          AND to_tsvector('simple', coalesce(index_text, title))
                              @@ to_tsquery('simple', %(terms)s)
                    ORDER BY ts_rank(to_tsvector('simple', coalesce(index_text, title)),
                                     to_tsquery('simple', %(terms)s)) DESC,
                             observed_at DESC, id
                    LIMIT 15
                ) pick
            ), japanese AS (
                SELECT pick.id FROM providers p
                CROSS JOIN LATERAL (
                    SELECT id FROM artifacts a
                    WHERE {_VISIBLE} AND source = p.source AND id <> %(anchor)s
                          AND normalize(coalesce(index_text, title), NFKC)
                              LIKE ANY(%(japanese)s::text[])
                    ORDER BY observed_at DESC, id LIMIT 8
                ) pick
            ), recent AS (
                SELECT pick.id FROM providers p
                CROSS JOIN LATERAL (
                    SELECT id FROM artifacts a
                    WHERE {_VISIBLE} AND source = p.source
                          AND id <> %(anchor)s AND %(use_embeddings)s
                    ORDER BY observed_at DESC, id LIMIT 8
                ) pick
            ), identifiers AS (
                SELECT a.id FROM evidence e JOIN artifacts a ON a.id = e.artifact_id
                WHERE {_VISIBLE} AND a.id <> %(anchor)s AND a.source = 'openalex'
                      AND e.source_field = 'doi' AND e.extraction_method = 'openalex_api'
                      AND e.review_status = 'source_reported' AND e.observed_at = a.observed_at
                      AND e.source_url = a.canonical_url
                      AND lower(e.value #>> '{{}}') = %(doi)s
                ORDER BY a.id LIMIT 12
            ), linked AS (
                SELECT a.id FROM artifacts a
                WHERE {_VISIBLE} AND a.id <> %(anchor)s AND (
                    strpos(lower(%(purpose)s), lower(rtrim(a.canonical_url, '/'))) > 0
                    OR EXISTS (
                        SELECT 1 FROM evidence e
                        WHERE e.artifact_id = a.id AND e.observed_at = a.observed_at
                              AND e.source_url = a.canonical_url AND e.source_field = 'purpose'
                              AND e.extraction_method = a.source || '_metadata_api'
                              AND e.review_status = 'source_reported'
                              AND strpos(lower(e.value #>> '{{}}'), lower(%(url)s)) > 0
                    )
                )
                ORDER BY a.id LIMIT 12
            ), candidates AS (
                SELECT id FROM lexical UNION SELECT id FROM japanese UNION SELECT id FROM recent
                UNION SELECT id FROM identifiers UNION SELECT id FROM linked
            )
            SELECT a.*, e.fields
            FROM candidates c JOIN artifacts a USING (id)
            LEFT JOIN LATERAL ({_FIELDS}) e ON true
            ORDER BY a.id""",
        {
            "anchor": identifier,
            "terms": " | ".join(terms) or "''",
            "japanese": japanese,
            "use_embeddings": use_embeddings,
            "retention": CATALOG_RETENTION,
            "doi": f"https://doi.org/{doi}" if doi else None,
            "purpose": anchor.purpose or "",
            "url": anchor.source_url.rstrip("/"),
        },
    )
    return await cursor.fetchall()


async def suggest(
    db: AsyncConnection[DictRow], source: Source, source_id: str, limit: int
) -> RelatedArtifacts | None:
    identifier = artifact_id(source, source_id)
    settings = embedding_settings()
    async with db.transaction():
        await db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        await db.execute("SET LOCAL statement_timeout = '3000ms'")
        anchor = (await _read(db, [identifier])).get(identifier)
        if anchor is None:
            return None
        rows = await _candidate_rows(db, identifier, anchor, settings is not None)
        candidates = {row["id"]: _artifact(row) for row in rows}
        reviews = {}
        if candidates:
            cursor = await db.execute(
                """SELECT kind, review_status,
                          CASE WHEN subject_artifact_id = %(id)s THEN object_artifact_id
                               ELSE subject_artifact_id END AS other
                   FROM relations
                   WHERE ((subject_artifact_id = %(id)s AND object_artifact_id = ANY(%(ids)s))
                          OR (object_artifact_id = %(id)s AND subject_artifact_id = ANY(%(ids)s)))
                         AND review_status IN ('confirmed', 'rejected')
                   ORDER BY reviewed_at NULLS FIRST, id""",
                {"id": identifier, "ids": list(candidates)},
            )
            reviews = {
                (candidates[row["other"]].key, row["kind"]): row["review_status"]
                for row in await cursor.fetchall()
            }
    items = list(candidates.values())
    vectors = None
    if settings and items:
        vectors = await embed([anchor.text, *(item.text for item in items)], *settings)
    return rank(anchor, items, vectors=vectors, reviews=reviews, limit=limit)


async def review_relation(
    db: AsyncConnection[DictRow],
    subject: tuple[Source, str],
    target: tuple[Source, str],
    relation: RelationKind,
    status: Literal["confirmed", "rejected"],
    note: str,
) -> dict[str, Any]:
    ids = sorted(artifact_id(*item) for item in (subject, target))
    if ids[0] == ids[1]:
        raise ValueError("Select two distinct artifacts")
    note = note.strip()
    if not 1 <= len(note) <= 500 or not note.isprintable():
        raise ValueError("Supply a printable review note of 1 to 500 characters")
    async with db.transaction():
        records = await _read(db, ids, lock=True)
        if len(records) != 2:
            raise ValueError("Both artifacts must be visible in the current index")
        first, second = (records[identifier] for identifier in ids)
        if status == "confirmed":
            doi = normalized_doi(first.doi)
            if relation == "same_artifact" and (
                first.source != "openalex"
                or second.source != "openalex"
                or not doi
                or doi != normalized_doi(second.doi)
            ):
                raise ValueError("A matching source-reported DOI is required")
            if relation == "complementary" and not (
                links_to(first, second) or links_to(second, first)
            ):
                raise ValueError(
                    "A direct source link between the artifacts is required"
                )
        cursor = await db.execute(
            """INSERT INTO relations (
                   subject_artifact_id, object_artifact_id, kind, review_status,
                   reviewed_at, review_note
               ) VALUES (%s, %s, %s, %s, statement_timestamp(), %s)
               ON CONFLICT (subject_activity_id, subject_artifact_id, object_artifact_id, kind)
               DO UPDATE SET review_status = excluded.review_status,
                             reviewed_at = excluded.reviewed_at, review_note = excluded.review_note
               RETURNING id, review_status, reviewed_at""",
            (*ids, relation, status, note),
        )
        result = await cursor.fetchone()
        assert result is not None
        return result


@router.get("/suggestions", response_model=RelatedArtifacts)
async def suggestions(
    source: Source,
    id: Annotated[str, Query(min_length=1, max_length=250)],
    limit: Annotated[int, Query(ge=1, le=10)] = 5,
) -> RelatedArtifacts:
    if not id.isprintable() or id != id.strip():
        raise HTTPException(status_code=422, detail="Invalid source identifier")
    url = database_url()
    if not url:
        raise HTTPException(
            status_code=503, detail="Relation suggestions are unavailable"
        )
    try:
        async with await connect(url) as db:
            result = await suggest(db, source, id, limit)
    except psycopg.Error as exc:
        raise HTTPException(
            status_code=503, detail="Relation suggestions are unavailable"
        ) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Indexed artifact not found")
    return result
