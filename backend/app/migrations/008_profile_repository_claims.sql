ALTER TABLE artifacts ADD COLUMN github_owner_id bigint
    CHECK (github_owner_id IS NULL OR (github_owner_id > 0 AND source = 'github' AND kind = 'repository'));

CREATE INDEX github_repository_title ON artifacts (lower(title), observed_at DESC, id)
    WHERE source = 'github' AND kind = 'repository' AND NOT is_pulled;

CREATE TABLE profile_repository_claims (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    account_id uuid NOT NULL REFERENCES developer_profiles(account_id) ON DELETE CASCADE,
    artifact_id uuid NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    decided_at timestamptz,
    UNIQUE (account_id, artifact_id),
    CHECK ((status = 'pending') = (decided_at IS NULL))
);

CREATE INDEX profile_repository_claims_artifact ON profile_repository_claims (artifact_id);
CREATE INDEX profile_repository_claims_pending ON profile_repository_claims (created_at, id)
    WHERE status = 'pending';
