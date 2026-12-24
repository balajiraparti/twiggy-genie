CREATE SCHEMA IF NOT EXISTS extensions;
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA extensions;
ALTER TABLE twiggy.preference_facts ADD COLUMN embedding extensions.vector(24)
GENERATED ALWAYS AS (features::extensions.vector(24)) STORED;
