"""Failure matrix row 14: two processes force authorisation."""
import threading
import uuid

import psycopg


def test(world):
    w = world
    w.create(); w.due()
    barrier, outcomes = threading.Barrier(2), []

    def force():
        with psycopg.connect(w.dsn) as conn:
            barrier.wait()
            try:
                conn.execute("INSERT INTO attempts (id, step_id, attempt_no, lease_token, draft_key, draft_id, "
                             "body_hash, authorised_at) VALUES (%s,%s,%s,%s,'k','d','h',%s)",
                             (uuid.uuid4(), w.step_ids[0], threading.get_ident() % 100000, uuid.uuid4(), w.clock.now()))
                conn.commit()
                outcomes.append("inserted")
            except psycopg.errors.UniqueViolation as e:
                outcomes.append(e.diag.constraint_name)
    threads = [threading.Thread(target=force) for _ in range(2)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert sorted(outcomes) == ["inserted", "one_live_attempt"]
    with psycopg.connect(w.dsn) as conn:
        conn.execute("UPDATE attempts SET result = 'NOT_SENT'")
    w.send()
    assert (w.state(), w.sends()) == ("SENT", 1)
