ALTER TABLE relations ADD COLUMN reviewed_at timestamptz;
ALTER TABLE relations ADD COLUMN review_note text CHECK (length(review_note) BETWEEN 1 AND 500);

CREATE INDEX relations_by_subject ON relations (subject_artifact_id)
WHERE subject_artifact_id IS NOT NULL;
CREATE INDEX relations_by_object ON relations (object_artifact_id);

CREATE INDEX related_artifact_terms ON artifacts
USING gin (to_tsvector('simple', coalesce(index_text, title)))
WHERE source IN ('openalex', 'github', 'huggingface') AND NOT is_pulled;

CREATE INDEX related_artifact_recency ON artifacts (source, observed_at DESC, id)
WHERE source IN ('openalex', 'github', 'huggingface') AND NOT is_pulled;

CREATE INDEX evidence_by_doi ON evidence (lower(value #>> '{}'))
WHERE source_field = 'doi' AND extraction_method = 'openalex_api'
      AND review_status = 'source_reported';
