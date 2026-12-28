"""Connections and the transaction helper. One call to tx() is one database transaction."""
from contextlib import contextmanager

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from ..observability import log


class Tx:
    def __init__(self, conn, clock):
        self.conn, self.now = conn, clock.now()
        self._logs: list[tuple[str, dict]] = []

    def one(self, sql, params=()):
        return self.conn.execute(sql, params).fetchone()

    def all(self, sql, params=()):
        return self.conn.execute(sql, params).fetchall()

    def run(self, sql, params=()) -> int:
        return self.conn.execute(sql, params).rowcount

    def event(self, type_, *, sequence_id=None, step_id=None, attempt_id=None, actor="system", **payload):
        """Events commit with the state change they describe."""
        self.conn.execute(
            "INSERT INTO events (sequence_id, step_id, attempt_id, type, payload, actor, at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (sequence_id, step_id, attempt_id, type_, Jsonb(log.redact(payload)), actor, self.now))
        self._logs.append((type_, dict(sequence_id=sequence_id, step_id=step_id, attempt_id=attempt_id,
                                       worker_id=actor, **payload)))


class Database:
    def __init__(self, dsn: str, clock, max_size: int = 10):
        self.clock = clock
        self.pool = ConnectionPool(dsn, min_size=1, max_size=max_size, open=True,
                                   kwargs={"row_factory": dict_row, "autocommit": True, "options": "-c timezone=UTC"})

    @contextmanager
    def tx(self):
        with self.pool.connection() as conn:
            with conn.transaction():       # READ COMMITTED, explicit row locks
                t = Tx(conn, self.clock)
                yield t
        for event, fields in t._logs:      # logged only once committed
            log.emit(event, **fields)

    @contextmanager
    def advisory_lock(self, name: str):
        """Session lock: no transaction stays open. Yields False if someone else holds it."""
        with self.pool.connection() as conn:
            got = conn.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 0)) AS ok", (name,)).fetchone()["ok"]
            try:
                yield got
            finally:
                if got:
                    conn.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (name,))

    def close(self):
        self.pool.close()
