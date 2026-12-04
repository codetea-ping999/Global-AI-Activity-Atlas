CREATE TABLE profile_accounts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    github_id bigint NOT NULL UNIQUE CHECK (github_id > 0),
    github_login text NOT NULL CHECK (github_login ~ '^[A-Za-z0-9][A-Za-z0-9-]{0,38}$')
);

CREATE TABLE developer_profiles (
    account_id uuid PRIMARY KEY REFERENCES profile_accounts(id) ON DELETE CASCADE,
    display_name text NOT NULL CHECK (length(display_name) BETWEEN 1 AND 80),
    bio text NOT NULL CHECK (length(bio) <= 600),
    skills text[] NOT NULL CHECK (cardinality(skills) <= 8),
    interests text[] NOT NULL CHECK (cardinality(interests) <= 8),
    collaboration text NOT NULL CHECK (collaboration IN ('open', 'limited', 'unavailable')),
    is_public boolean NOT NULL DEFAULT false,
    share_github_link boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL DEFAULT statement_timestamp()
);

CREATE INDEX developer_profiles_public ON developer_profiles (updated_at DESC, account_id)
    WHERE is_public;

CREATE TABLE profile_sessions (
    token_hash bytea PRIMARY KEY CHECK (octet_length(token_hash) = 32),
    account_id uuid NOT NULL REFERENCES profile_accounts(id) ON DELETE CASCADE,
    expires_at timestamptz NOT NULL
);

CREATE INDEX profile_sessions_account ON profile_sessions (account_id);
CREATE INDEX profile_sessions_expiry ON profile_sessions (expires_at);

CREATE TABLE profile_oauth_challenges (
    state_hash bytea PRIMARY KEY CHECK (octet_length(state_hash) = 32),
    browser_hash bytea NOT NULL CHECK (octet_length(browser_hash) = 32),
    verifier text NOT NULL CHECK (length(verifier) = 43),
    locale text NOT NULL CHECK (locale IN ('en', 'ja')),
    expires_at timestamptz NOT NULL
);
