-- Additional private tables. No PostgREST grants.
CREATE TABLE twiggy.conversations (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), owner_id uuid NOT NULL REFERENCES twiggy.accounts,
 request_id text NOT NULL, state jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(), UNIQUE(owner_id,id), UNIQUE(owner_id,request_id)
);
CREATE INDEX chats_by_owner ON twiggy.conversations(owner_id,updated_at DESC,id DESC);
CREATE TABLE twiggy.turns (
 owner_id uuid NOT NULL, conversation_id uuid NOT NULL, turn_id text NOT NULL,
 seq bigint GENERATED ALWAYS AS IDENTITY, fingerprint text NOT NULL, input text NOT NULL,
 started_at timestamptz NOT NULL DEFAULT clock_timestamp(), finished_at timestamptz,
 status text NOT NULL DEFAULT 'RUNNING' CHECK(status in ('RUNNING','DONE','FAILED','STOPPED','UNKNOWN')),
 stop_requested boolean NOT NULL DEFAULT false, output jsonb, events jsonb NOT NULL DEFAULT '[]',
 operation_id text, PRIMARY KEY(owner_id,conversation_id,turn_id),
 FOREIGN KEY(owner_id,conversation_id) REFERENCES twiggy.conversations(owner_id,id) ON DELETE CASCADE
);
CREATE INDEX turns_ordered ON twiggy.turns(owner_id,conversation_id,seq DESC);
CREATE UNIQUE INDEX one_active_genie ON twiggy.turns(owner_id) WHERE status='RUNNING';
CREATE TABLE twiggy.memory_settings (
 owner_id uuid PRIMARY KEY REFERENCES twiggy.accounts, enabled boolean NOT NULL DEFAULT true,
 generation bigint NOT NULL DEFAULT 0
);
CREATE TABLE twiggy.preference_facts (
 owner_id uuid NOT NULL, conversation_id uuid NOT NULL, turn_id text NOT NULL, scope text NOT NULL,
 attribute text NOT NULL, value text NOT NULL, revision bigint NOT NULL DEFAULT 1,
 confirmed_at timestamptz NOT NULL DEFAULT clock_timestamp(), expires_at timestamptz NOT NULL,
 polarity text NOT NULL DEFAULT 'like' CHECK(polarity IN ('like','dislike')), statement text,
 model text NOT NULL, features real[] NOT NULL CHECK(cardinality(features)=24),
 PRIMARY KEY(owner_id,scope,attribute),
 FOREIGN KEY(owner_id,conversation_id,turn_id) REFERENCES twiggy.turns ON DELETE CASCADE
);
CREATE TABLE twiggy.episodes (
 owner_id uuid NOT NULL, conversation_id uuid NOT NULL, turn_id text NOT NULL, started_at timestamptz NOT NULL,
 ended_at timestamptz NOT NULL DEFAULT clock_timestamp(), summary text NOT NULL, outcome text NOT NULL, order_id uuid,
 PRIMARY KEY(owner_id,conversation_id,turn_id),
 FOREIGN KEY(owner_id,conversation_id,turn_id) REFERENCES twiggy.turns ON DELETE CASCADE,
 FOREIGN KEY(owner_id,order_id) REFERENCES twiggy.orders(owner_id,id)
);
CREATE INDEX recent_episodes ON twiggy.episodes(owner_id,ended_at DESC);
REVOKE ALL ON twiggy.conversations,twiggy.turns,twiggy.memory_settings,twiggy.preference_facts,twiggy.episodes FROM PUBLIC;

CREATE INDEX facts_source ON twiggy.preference_facts(owner_id,conversation_id,turn_id);
CREATE INDEX episodes_order ON twiggy.episodes(owner_id,order_id);
DO $$
DECLARE tbl text;
BEGIN
  FOREACH tbl IN ARRAY ARRAY['conversations','turns','memory_settings','preference_facts','episodes']
  LOOP
    EXECUTE format('ALTER TABLE twiggy.%I ENABLE ROW LEVEL SECURITY',tbl);
    EXECUTE format('CREATE POLICY private_owner ON twiggy.%I USING (owner_id = nullif(current_setting(''twiggy.owner_id'',true),'''')::uuid)',tbl);
  END LOOP;
END $$;
