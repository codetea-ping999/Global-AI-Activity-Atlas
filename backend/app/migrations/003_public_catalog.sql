ALTER TABLE artifacts ALTER COLUMN source_updated_at DROP NOT NULL;
ALTER TABLE artifacts ADD CONSTRAINT openalex_update_timestamp_required
CHECK (source <> 'openalex' OR source_updated_at IS NOT NULL);
ALTER TABLE artifacts ADD COLUMN index_text text;

CREATE INDEX public_artifact_search ON artifacts
USING gin (to_tsvector('simple', coalesce(index_text, '')))
WHERE source IN ('github', 'huggingface') AND NOT is_pulled;

CREATE INDEX public_artifact_expiry ON artifacts (observed_at)
WHERE source IN ('github', 'huggingface');
