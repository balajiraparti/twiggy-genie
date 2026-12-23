"""Use only a disposable server with CREATE DATABASE privileges."""

import os
import json
from uuid import uuid4
from pathlib import Path
import shutil
import psycopg
from psycopg.conninfo import make_conninfo
from psycopg import sql
import pytest
from backend.db import initialize, seed, connect, DEFAULT
from backend.main import app
from fastapi.testclient import TestClient


@pytest.fixture(scope="session")
def isolated():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL required")
    name = "test_" + uuid4().hex
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("create database {}").format(sql.Identifier(name)))
        try:
            yield make_conninfo(url, dbname=name)
        finally:
            admin.execute(sql.SQL("drop database {}").format(sql.Identifier(name)))


def test_storage(isolated, monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", isolated)
    with TestClient(app) as c:
        assert c.get("/readyz").status_code == 503
        with connect() as db:
            initialize(db)
        assert c.get("/readyz").status_code == 503
        folder = tmp_path / "snapshot"
        shutil.copytree(DEFAULT, folder)
        dishes = json.loads((folder / "dishes.json").read_text())
        dishes[0]["price"] = 0
        (folder / "dishes.json").write_text(json.dumps(dishes))
        import csv

        with (folder / "dishes.csv").open("w", newline="", encoding="utf8") as stream:
            writer = csv.DictWriter(stream, fieldnames=dishes[0])
            writer.writeheader()
            for row in dishes:
                writer.writerow({**row, "allergens": ";".join(row["allergens"])})
        with pytest.raises(psycopg.errors.CheckViolation):
            with connect() as db:
                seed(db, folder)
        with connect() as db:
            assert (
                db.execute("select count(*) n from twiggy.restaurants").fetchone()["n"]
                == 0
            )
            initialize(db)
            seed(db)
            seed(db)
        assert c.get("/readyz").status_code == 200
