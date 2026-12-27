"""Use only a disposable server with CREATE DATABASE privileges."""

import os
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from backend.db import connect, initialize, seed
from backend.main import app

# Every restaurant in the dataset is inside its hours at 19:00, whenever the tests run.
os.environ.setdefault("RESTAURANT_CLOCK", "19:00")
# Tests never call the public map service.
os.environ["GEOCODE_ADDRESSES"] = "false"
# Tests keep checkpoints in their own database, never in the MongoDB named in .env.
os.environ["MONGODB_URI"] = ""
# Tests never write to the real Pinecone or Neo4j.
os.environ["MEM0_ENABLED"] = ""
# A backup key in .env must not reach the tests' stand-in models.
os.environ["GEMINI_API_KEY_BACKUP"] = os.environ["GOOGLE_API_KEY_BACKUP"] = ""


@pytest.fixture(scope="module")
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


@pytest.fixture(scope="module")
def client(isolated):
    with pytest.MonkeyPatch.context() as env:
        env.setenv("DATABASE_URL", isolated)
        env.setenv("ENABLE_EVAL_TOKENS", "true")
        with connect() as db:
            initialize(db)
            seed(db)
        with TestClient(app) as c:
            yield c
