CREATE TABLE activities (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title text NOT NULL CHECK (length(btrim(title)) > 0),
    objective text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE artifacts (
    id uuid PRIMARY KEY,
    source text NOT NULL CHECK (length(btrim(source)) > 0),
    source_native_id text NOT NULL CHECK (length(btrim(source_native_id)) > 0),
    kind text NOT NULL,
    canonical_url text NOT NULL CHECK (canonical_url ~ '^https?://'),
    title text NOT NULL CHECK (length(btrim(title)) > 0),
    source_updated_at timestamptz NOT NULL,
    observed_at timestamptz NOT NULL,
    is_pulled boolean NOT NULL DEFAULT false,
    UNIQUE (source, source_native_id)
);

CREATE TABLE relations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    subject_activity_id uuid REFERENCES activities(id) ON DELETE CASCADE,
    subject_artifact_id uuid REFERENCES artifacts(id) ON DELETE CASCADE,
    object_artifact_id uuid NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (
        kind IN ('implements', 'uses_model', 'similar_goal', 'same_artifact', 'complementary')
    ),
    review_status text NOT NULL DEFAULT 'candidate'
        CHECK (review_status IN ('candidate', 'confirmed', 'rejected')),
    CHECK (num_nonnulls(subject_activity_id, subject_artifact_id) = 1),
    CHECK (subject_artifact_id IS DISTINCT FROM object_artifact_id),
    UNIQUE NULLS NOT DISTINCT (subject_activity_id, subject_artifact_id, object_artifact_id, kind)
);

CREATE TABLE evidence (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    artifact_id uuid REFERENCES artifacts(id) ON DELETE CASCADE,
    activity_id uuid REFERENCES activities(id) ON DELETE CASCADE,
    relation_id uuid REFERENCES relations(id) ON DELETE CASCADE,
    source_url text NOT NULL CHECK (source_url ~ '^https?://'),
    source_field text NOT NULL CHECK (length(btrim(source_field)) > 0),
    value jsonb NOT NULL,
    observed_at timestamptz NOT NULL,
    source_updated_at timestamptz,
    extraction_method text NOT NULL,
    review_status text NOT NULL DEFAULT 'source_reported'
        CHECK (review_status IN ('source_reported', 'candidate', 'confirmed', 'rejected')),
    CHECK (num_nonnulls(artifact_id, activity_id, relation_id) = 1),
    UNIQUE NULLS NOT DISTINCT (artifact_id, activity_id, relation_id, source_url, source_field)
);

CREATE TABLE ingestion_runs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source text NOT NULL,
    query text NOT NULL,
    window_start date NOT NULL,
    window_end date NOT NULL,
    status text NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'paused', 'failed', 'completed')),
    next_cursor text DEFAULT '*',
    last_successful_cursor text,
    pages integer NOT NULL DEFAULT 0 CHECK (pages >= 0),
    records_seen bigint NOT NULL DEFAULT 0 CHECK (records_seen >= 0),
    error_code text,
    started_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (window_start <= window_end),
    CHECK ((status = 'completed') = (next_cursor IS NULL)),
    CHECK ((status = 'failed') = (error_code IS NOT NULL))
);

CREATE INDEX ingestion_runs_stream ON ingestion_runs (source, query, id DESC);
