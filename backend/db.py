"""Run from the repository root with python -m backend.db init or seed."""

import argparse
import json
import os
from pathlib import Path
from dotenv import load_dotenv
import psycopg
from psycopg.rows import dict_row
from psycopg import sql
from .check_dataset import DEFAULT, check_dataset

HERE = Path(__file__).parent
load_dotenv(HERE.parent / ".env")


def connect():
    url = os.environ.get("DATABASE_URL")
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
