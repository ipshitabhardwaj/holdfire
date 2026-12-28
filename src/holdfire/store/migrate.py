"""Applies migrations/*.sql once each, as the database owner, and creates the app role."""
import os
from pathlib import Path

import psycopg
from psycopg import sql

APP_ROLE = "holdfire_app"


def migrations_dir() -> Path:
    env = os.environ.get("HOLDFIRE_MIGRATIONS")
    return Path(env) if env else Path(__file__).resolve().parents[3] / "migrations"


def migrate(owner_dsn: str, app_password: str) -> list[str]:
    applied = []
    with psycopg.connect(owner_dsn, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(hashtext('holdfire-migrate'))")
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (APP_ROLE,)).fetchone()
        verb = "ALTER" if exists else "CREATE"
        conn.execute(sql.SQL(verb + " ROLE {} LOGIN PASSWORD {}").format(
            sql.Identifier(APP_ROLE), sql.Literal(app_password)))
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY)")
        done = {r[0] for r in conn.execute("SELECT name FROM schema_migrations")}
        for path in sorted(migrations_dir().glob("*.sql")):
            if path.name in done:
                continue
            with conn.transaction():
                conn.execute(path.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schema_migrations VALUES (%s)", (path.name,))
            applied.append(path.name)
    return applied
