ALTER TABLE developer_profiles ADD COLUMN moderation_hidden boolean NOT NULL DEFAULT false;

DROP INDEX developer_profiles_public;
CREATE INDEX developer_profiles_public ON developer_profiles (updated_at DESC, account_id)
    WHERE is_public AND NOT moderation_hidden;

CREATE TABLE profile_reports (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    reporter_id uuid NOT NULL REFERENCES profile_accounts(id) ON DELETE CASCADE,
    profile_id uuid NOT NULL REFERENCES developer_profiles(account_id) ON DELETE CASCADE,
    reason text NOT NULL CHECK (reason IN ('spam', 'impersonation', 'harassment', 'other')),
    created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    decision text CHECK (decision IN ('dismiss', 'hide')),
    resolved_at timestamptz,
    CHECK (reporter_id <> profile_id),
    CHECK ((decision IS NULL) = (resolved_at IS NULL))
);

CREATE INDEX profile_reports_reporter ON profile_reports (reporter_id, created_at DESC);
CREATE INDEX profile_reports_profile ON profile_reports (profile_id);
CREATE INDEX profile_reports_pending ON profile_reports (created_at, id) WHERE decision IS NULL;
