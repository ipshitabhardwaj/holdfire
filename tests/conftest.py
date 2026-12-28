"""Real PostgreSQL is required. Set HOLDFIRE_TEST_DATABASE_URL to a superuser URL."""
import os

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from holdfire.store.migrate import migrate

ADMIN = os.environ.get("HOLDFIRE_TEST_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:5432/postgres")
APP_PASSWORD = os.environ.get("HOLDFIRE_APP_PASSWORD", "holdfire_app")
TABLES = "events, observations, attempts, steps, sequences, idempotency_keys, worker_heartbeats, mailboxes"


@pytest.fixture(scope="session")
def database():
    name = f"holdfire_test_{os.getpid()}"
    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        c.execute(f"CREATE DATABASE {name}")
    owner = make_conninfo(ADMIN, dbname=name)
    migrate(owner, APP_PASSWORD)
    parts = conninfo_to_dict(owner)
    parts.update(user="holdfire_app", password=APP_PASSWORD)
    yield {"owner": owner, "app": make_conninfo(**parts)}
    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


@pytest.fixture
def world(database):
    from world import World
    with psycopg.connect(database["owner"], autocommit=True) as c:
        c.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
    w = World(database["app"])
    yield w
    w.check_invariant()
    w.close()
