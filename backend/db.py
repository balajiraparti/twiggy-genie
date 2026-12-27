"""Run from the repository root with python -m backend.db init or seed."""

import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
from dotenv import load_dotenv
from psycopg import sql
from psycopg.rows import dict_row

from .check_dataset import DEFAULT, check_dataset

HERE = Path(__file__).parent
load_dotenv(HERE.parent / ".env")


def local_defaults():
    """Genie and demo accounts are on for a local run. A public address must opt in."""
    address = os.getenv("APP_ORIGIN") or os.getenv("RENDER_EXTERNAL_URL")
    if address and urlsplit(address).hostname not in ("localhost", "127.0.0.1", "::1"):
        return
    os.environ.setdefault("ENABLE_GENIE", "true")
    os.environ.setdefault("ENABLE_EVAL_TOKENS", "true")


local_defaults()


def database_url():
    url = os.getenv("DATABASE_URL") or os.getenv("SUPABASE_CONNECTION_URI")
    if url and "supabase." in url:
        params = psycopg.conninfo.conninfo_to_dict(url)
        if params.get("sslmode") not in ("verify-ca", "verify-full"):
            params["sslmode"] = "require"
        return psycopg.conninfo.make_conninfo(**params)
    return url


def connect():
    url = database_url()
    if not url:
        raise RuntimeError("Set DATABASE_URL in .env")
    return psycopg.connect(
        url, connect_timeout=6, row_factory=dict_row, prepare_threshold=None
    )


def initialize(conn):
    conn.execute("select pg_advisory_xact_lock(48149621)")
    if not conn.execute("select to_regclass('twiggy.schema_version') as v").fetchone()[
        "v"
    ]:
        conn.execute((HERE / "schema.sql").read_text(encoding="utf8"))
    if not conn.execute(
        "select 1 from twiggy.schema_version where version=1"
    ).fetchone():
        raise RuntimeError("Unsupported schema")
    if not conn.execute("select to_regclass('twiggy.conversations') as t").fetchone()[
        "t"
    ]:
        conn.execute((HERE / "genie/schema.sql").read_text(encoding="utf8"))
    if (
        conn.execute(
            "select 1 from pg_available_extensions where name='vector'"
        ).fetchone()
        and not conn.execute(
            "select 1 from information_schema.columns where table_schema='twiggy' and table_name='preference_facts' and column_name='embedding'"
        ).fetchone()
    ):
        conn.execute((HERE / "genie/vector.sql").read_text(encoding="utf8"))
    if not conn.execute("select to_regclass('twiggy.memory_jobs') as t").fetchone()[
        "t"
    ]:
        conn.execute((HERE / "genie/jobs.sql").read_text(encoding="utf8"))
    if not conn.execute("select to_regclass('twiggy.oauth_users') as t").fetchone()[
        "t"
    ]:
        conn.execute((HERE / "oauth_schema.sql").read_text(encoding="utf8"))
    conn.execute(
        """alter table twiggy.memory_settings alter column enabled set default true;
        alter table twiggy.preference_facts add column if not exists polarity text not null default 'like';
        alter table twiggy.preference_facts add column if not exists statement text"""
    )
    if not conn.execute("select to_regclass('twiggy.cart_history') as t").fetchone()[
        "t"
    ]:
        conn.execute((HERE / "cart_history_schema.sql").read_text(encoding="utf8"))


def seed(conn, folder=DEFAULT):
    check_dataset(folder)
    for table in ("restaurants", "dishes"):
        rows = json.loads((folder / (table + ".json")).read_text(encoding="utf-8-sig"))
        cols = [k for k in rows[0] if k != "description"]
        names = sql.SQL(",").join(map(sql.Identifier, cols))
        stmt = sql.SQL(
            "insert into twiggy.{} ({}) select {} from jsonb_populate_recordset(null::twiggy.{},%s::jsonb) on conflict(id) do nothing"
        ).format(sql.Identifier(table), names, names, sql.Identifier(table))
        conn.execute(stmt, (json.dumps(rows),))
        count = conn.execute(
            sql.SQL("select count(*) n from twiggy.{}").format(sql.Identifier(table))
        ).fetchone()["n"]
        if count != len(rows):
            raise ValueError("Unexpected catalogue size")
    if conn.execute(
        "select 1 from twiggy.dishes group by restaurant_id having count(*)<>25"
    ).fetchone():
        raise ValueError("Unbalanced menus")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["init", "seed"])
    args = parser.parse_args()
    with connect() as connection:
        (initialize if args.action == "init" else seed)(connection)
    print(args.action, "committed")
