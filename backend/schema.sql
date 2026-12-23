CREATE SCHEMA twiggy;
REVOKE ALL ON SCHEMA twiggy FROM PUBLIC;
CREATE TABLE twiggy.restaurants (
 id text PRIMARY KEY CHECK(id ~ '^R[0-9]{3}$'), name text NOT NULL,
 city text NOT NULL, cuisine text NOT NULL, lat float8 NOT NULL CHECK(lat BETWEEN -90 AND 90),
 lng float8 NOT NULL CHECK(lng BETWEEN -180 AND 180), rating float8 NOT NULL CHECK(rating BETWEEN 0 AND 5),
 open_hours text NOT NULL, is_open boolean NOT NULL, price_band smallint NOT NULL CHECK(price_band BETWEEN 1 AND 4)
);
CREATE INDEX restaurants_city ON twiggy.restaurants(city,is_open,cuisine);
CREATE TABLE twiggy.dishes (
 id text PRIMARY KEY CHECK(id ~ '^D[0-9]{4}$'), restaurant_id text NOT NULL REFERENCES twiggy.restaurants,
 name text NOT NULL, veg_type text NOT NULL CHECK(veg_type IN ('veg','egg','nonveg')),
 jain_friendly boolean NOT NULL CHECK(NOT jain_friendly OR veg_type='veg'),
 spice_level smallint NOT NULL CHECK(spice_level BETWEEN 0 AND 5),
 allergens text[] NOT NULL CHECK(allergens <@ ARRAY['peanut','tree_nut','dairy','soy','gluten','shellfish','egg']),
 price integer NOT NULL CHECK(price>0), prep_minutes integer NOT NULL CHECK(prep_minutes>0),
 rating float8 NOT NULL CHECK(rating BETWEEN 0 AND 5)
);
CREATE INDEX dishes_menu ON twiggy.dishes(restaurant_id,price);
CREATE TABLE twiggy.accounts (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), token_digest text UNIQUE NOT NULL,
 expires_at timestamptz NOT NULL, profile jsonb NOT NULL, revision integer NOT NULL DEFAULT 1 CHECK(revision>0),
 cart_id uuid UNIQUE NOT NULL DEFAULT gen_random_uuid(), version bigint NOT NULL DEFAULT 0 CHECK(version>=0),
 lines jsonb NOT NULL DEFAULT '{}', restrictions jsonb NOT NULL DEFAULT '{}', approved_budget bigint,
 offer jsonb, review jsonb, signing_key uuid NOT NULL DEFAULT gen_random_uuid(),
 CHECK(jsonb_typeof(lines)='object'), CHECK(jsonb_typeof(profile)='object')
);
CREATE INDEX accounts_expiry ON twiggy.accounts(expires_at);
CREATE TABLE twiggy.orders (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), owner_id uuid NOT NULL REFERENCES twiggy.accounts,
 cart_id uuid UNIQUE NOT NULL, restaurant_id text NOT NULL REFERENCES twiggy.restaurants,
 receipt jsonb NOT NULL, destination jsonb NOT NULL, placed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 cancelled_at timestamptz, UNIQUE(owner_id,id),
 CHECK(cancelled_at IS NULL OR cancelled_at >= placed_at AND cancelled_at < placed_at + interval '45 seconds')
);
CREATE INDEX orders_history ON twiggy.orders(owner_id,placed_at DESC,id DESC);
CREATE TABLE twiggy.operations (
 owner_id uuid NOT NULL REFERENCES twiggy.accounts, request_id text NOT NULL,
 fingerprint text NOT NULL, action text NOT NULL, result jsonb NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(owner_id,request_id)
);
CREATE TABLE twiggy.schema_version (version integer PRIMARY KEY);
INSERT INTO twiggy.schema_version VALUES(1);
REVOKE ALL ON ALL TABLES IN SCHEMA twiggy FROM PUBLIC;
