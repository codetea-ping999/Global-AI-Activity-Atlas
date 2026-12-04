CREATE TABLE catalog_listing_holds (
    source text NOT NULL CHECK (source IN ('openalex', 'github', 'huggingface')),
    source_native_id text NOT NULL CHECK (length(source_native_id) BETWEEN 1 AND 250),
    held_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (source, source_native_id)
);
