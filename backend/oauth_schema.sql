CREATE TABLE IF NOT EXISTS twiggy.oauth_users (
 issuer text NOT NULL,
 subject text NOT NULL,
 account_id uuid NOT NULL UNIQUE REFERENCES twiggy.accounts ON DELETE CASCADE,
 email text,
 onboarding_complete boolean NOT NULL DEFAULT false,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(issuer, subject)
);
CREATE TABLE IF NOT EXISTS twiggy.web_sessions (
 id_digest text PRIMARY KEY,
 owner_id uuid NOT NULL REFERENCES twiggy.accounts ON DELETE CASCADE,
 issuer text NOT NULL,
 subject text NOT NULL,
 csrf_token text NOT NULL,
 expires_at timestamptz NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS web_sessions_owner ON twiggy.web_sessions(owner_id);
CREATE TABLE IF NOT EXISTS twiggy.mcp_grants (
 owner_id uuid PRIMARY KEY REFERENCES twiggy.accounts ON DELETE CASCADE,
 client_id text NOT NULL,
 resource text NOT NULL,
 scopes text[] NOT NULL DEFAULT '{}',
 encrypted_token text NOT NULL,
 expires_at timestamptz NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON twiggy.oauth_users,twiggy.web_sessions,twiggy.mcp_grants FROM PUBLIC;
ALTER TABLE twiggy.oauth_users ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS private_owner ON twiggy.oauth_users;
CREATE POLICY private_owner ON twiggy.oauth_users USING (account_id = nullif(current_setting('twiggy.owner_id',true),'')::uuid);
DO $$
DECLARE tbl text;
BEGIN
  FOREACH tbl IN ARRAY ARRAY['web_sessions','mcp_grants']
  LOOP
    EXECUTE format('ALTER TABLE twiggy.%I ENABLE ROW LEVEL SECURITY',tbl);
    EXECUTE format('DROP POLICY IF EXISTS private_owner ON twiggy.%I',tbl);
    EXECUTE format('CREATE POLICY private_owner ON twiggy.%I USING (owner_id = nullif(current_setting(''twiggy.owner_id'',true),'''')::uuid)',tbl);
  END LOOP;
END $$;
