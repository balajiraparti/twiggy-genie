ALTER TABLE twiggy.episodes ADD COLUMN personal_order_generation bigint;
-- A private work queue. Store references, never a second copy of the prompt.
CREATE TABLE twiggy.memory_jobs (
 owner_id uuid NOT NULL, conversation_id uuid NOT NULL, turn_id text NOT NULL,
 generation bigint NOT NULL, kind text NOT NULL CHECK(kind IN ('extract','episode','order')),
 due_at timestamptz NOT NULL DEFAULT clock_timestamp(), attempts int NOT NULL DEFAULT 0,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(owner_id,conversation_id,turn_id,kind),
 FOREIGN KEY(owner_id,conversation_id,turn_id) REFERENCES twiggy.turns ON DELETE CASCADE
);
CREATE INDEX memory_jobs_due ON twiggy.memory_jobs(due_at);
REVOKE ALL ON twiggy.memory_jobs FROM PUBLIC;
