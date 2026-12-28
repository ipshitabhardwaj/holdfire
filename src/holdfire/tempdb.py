"""A throwaway database for demos and evaluation, so a simulated clock never touches real rows."""
import os
import uuid
from contextlib import contextmanager

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from .store.migrate import migrate


@contextmanager
def temporary_database(owner_dsn: str, app_password: str):
    name = f"holdfire_tmp_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(owner_dsn, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name}")
    try:
        migrate(make_conninfo(owner_dsn, dbname=name), app_password)
        parts = conninfo_to_dict(owner_dsn)
        parts.update(dbname=name, user="holdfire_app", password=app_password)
        yield make_conninfo(**parts)
    finally:
        with psycopg.connect(owner_dsn, autocommit=True) as c:
            c.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
