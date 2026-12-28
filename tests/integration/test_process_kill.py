"""A real process death (os._exit) at each crash point, then recovery by a new process."""
import subprocess
import sys
from pathlib import Path

import pytest

from holdfire.domain.clock import SystemClock
from holdfire.gmail.fake import FakeGmail
from holdfire.app import Holdfire
from holdfire.worker.hooks import CRASH_POINTS

SRC = str(Path(__file__).resolve().parents[2] / "src")
CHILD = """
import sys
from holdfire.app import Holdfire
from holdfire.gmail.fake import FakeGmail
from holdfire.domain.config import Policy
from datetime import timedelta
hf = Holdfire(sys.argv[1], FakeGmail(persist_path=sys.argv[2]), cfg=Policy(lease=timedelta(seconds=1)))
hf.sender("doomed").run_once()
"""


@pytest.mark.parametrize("point", CRASH_POINTS)
def test_killed_process_never_causes_a_second_send(database, tmp_path, point):
    import os
    import time
    import uuid
    from datetime import timedelta

    import psycopg

    from conftest import TABLES
    with psycopg.connect(database["owner"], autocommit=True) as c:
        c.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
    state = str(tmp_path / "gmail.pickle")
    gmail = FakeGmail(persist_path=state)
    hf = Holdfire(database["app"], gmail)
    try:
        mailbox = hf.api.add_mailbox("student@fake.test", "tok")
        sent_at = SystemClock().now() - timedelta(hours=97)
        first = gmail.deliver(sender="student@fake.test", to="founder@startup.example", subject="s",
                              text="t", at=sent_at)
        body = hf.api.create_sequence(
            mailbox_id=mailbox, key=uuid.uuid4().hex, request_hash="h", recipient="founder@startup.example",
            thread_id=first.thread_id, initial_message_id=first.id, initial_sent_at=sent_at,
            steps=[{"step_no": 1, "delay_hours": 96, "body": "Following up."}])
        child = subprocess.run([sys.executable, "-c", CHILD, database["app"], state],
                               env={**os.environ, "PYTHONPATH": SRC, "HOLDFIRE_CRASHPOINT": point},
                               capture_output=True, timeout=60)
        assert child.returncode == 137, child.stderr[-500:]
        time.sleep(1.1)        # a real lease must really expire here
        for _ in range(3):
            hf.reaper().run_once()
            hf.reconciler().run_once()
            hf.sender("survivor").run_once()
        step = hf.api.get_sequence(mailbox, uuid.UUID(body["id"]))["steps"][0]
        sends = len(gmail.accepted())
        if point == "after_mark":          # marked but never called: unprovable, so it is not retried
            assert (step["state"], sends) == ("UNKNOWN", 0)
        else:
            assert (step["state"], sends) == ("SENT", 1)
    finally:
        hf.close()
