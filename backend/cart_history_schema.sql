-- One row per dish whose quantity a committed cart edit changed. Rows are only ever added.
CREATE TABLE twiggy.cart_history (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 owner_id uuid NOT NULL REFERENCES twiggy.accounts ON DELETE CASCADE,
 cart_id uuid NOT NULL, dish_id text NOT NULL, dish_name text NOT NULL, unit_price integer NOT NULL,
 operation text NOT NULL, quantity_before integer NOT NULL, quantity_after integer NOT NULL,
 changed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX cart_history_owner ON twiggy.cart_history(owner_id,id);
REVOKE ALL ON twiggy.cart_history FROM PUBLIC;
ALTER TABLE twiggy.cart_history ENABLE ROW LEVEL SECURITY;
CREATE POLICY private_owner ON twiggy.cart_history USING (owner_id = nullif(current_setting('twiggy.owner_id',true),'')::uuid);
