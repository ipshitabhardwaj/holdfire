import threading
import uuid

import psycopg
import pytest

from holdfire.domain.errors import ApiError
from holdfire.observability import log
from world import ME, THEM, World


def test_app_role_cannot_rewrite_events(world):
    world.create()
    with psycopg.connect(world.dsn) as c:
        for sql in ("UPDATE events SET type = 'x'", "DELETE FROM events", "TRUNCATE events"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(sql)
            c.rollback()


@pytest.mark.parametrize("sql,error", [
    ("UPDATE steps SET state = 'SENDING', lease_token = gen_random_uuid(), lease_expires_at = now()",
     psycopg.errors.CheckViolation),
    ("UPDATE steps SET state = 'CLAIMED'", psycopg.errors.CheckViolation),
    ("UPDATE steps SET deadline_at = deadline_at + interval '1 hour'", psycopg.errors.CheckViolation),
    ("UPDATE steps SET send_calls = -1", psycopg.errors.CheckViolation),
    ("UPDATE steps SET step_no = 3", psycopg.errors.CheckViolation),
])
def test_constraints(world, sql, error):
    world.create()
    with psycopg.connect(world.dsn) as c, pytest.raises(error):
        c.execute(sql)


def test_one_sequence_per_thread_and_one_active_per_recipient(world):
    world.create()
    with pytest.raises(ApiError) as e:
        world.create()
    assert e.value.code == "recipient_active"


def test_twenty_steps_eight_workers_send_each_once(world):
    for i in range(20):
        world.create(recipient=f"person{i}@c{i}.example")
    world.due()
    apps = [world.hf, world.new_app()]
    errors = []

    def work(n):
        try:
            while apps[n % 2].sender(f"w{n}").run_once():
                pass
        except BaseException as e:
            errors.append(e)
    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert not errors
    assert world.sends() == 20 and len({m.recipients for m in world.gmail.accepted()}) == 20
    assert world.q("SELECT count(*) AS n FROM attempts")[0]["n"] == 20


def test_cancel_racing_workers_never_deadlocks_or_lies(world):
    """Free-running cancel against send, 40 times. Whatever wins, the answer must be truthful."""
    for i in range(40):
        world.create(recipient=f"race{i}@r{i}.example")
        world.clock.advance(hours=97)
        sent_before, answer, errors = world.sends(), [], []
        barrier = threading.Barrier(2)

        def run(fn):
            try:
                barrier.wait()
                fn()
            except BaseException as e:
                errors.append(e)
        a = threading.Thread(target=run, args=(lambda: world.send(),))
        b = threading.Thread(target=run, args=(lambda: answer.append(world.cancel()),))
        a.start(); b.start(); a.join(); b.join()
        assert not errors, errors
        if world.sends() > sent_before:      # it went: cancel must have warned, or seen it already SENT
            assert answer[0]["may_already_be_sent"] or world.state() == "SENT"
            assert answer[0]["stopped_steps"] == []
        else:
            assert world.state() == "STOPPED"


def test_concurrent_idempotent_create_over_the_api(world):
    m = world.gmail.deliver(sender=ME, to=THEM, subject="s", text="t")
    body = {"recipient_email": THEM, "thread_id": m.thread_id, "initial_message_id": m.id,
            "steps": [{"step_no": 1, "delay_hours": 96, "body": "b"}]}
    inside, release = threading.Event(), threading.Event()
    real = world.gmail.get_message

    def slow(*a):
        inside.set()
        release.wait(20)
        return real(*a)
    world.gmail.get_message = slow
    first = []
    with world.client() as c:
        t = threading.Thread(target=lambda: first.append(
            c.post("/v1/sequences", json=body, headers={"Idempotency-Key": "k"})))
        t.start()
        assert inside.wait(20)
        idle = world.q("SELECT count(*) AS n FROM pg_stat_activity WHERE datname = current_database() "
                       "AND state = 'idle in transaction'")[0]["n"]
        second = c.post("/v1/sequences", json=body, headers={"Idempotency-Key": "k"})
        release.set(); t.join()
    assert (second.status_code, second.json()["error"]) == (409, "request_in_progress")
    assert first[0].status_code == 201 and idle == 0


def test_no_transaction_is_open_while_gmail_is_called(world):
    world.create(); world.due()
    seen = []

    def check():
        seen.append(world.q("SELECT count(*) AS n FROM pg_stat_activity WHERE datname = current_database() "
                            "AND state = 'idle in transaction'")[0]["n"])
    for name in ("get_thread", "search_messages", "get_message", "create_draft", "send_draft"):
        real = getattr(world.gmail, name)
        setattr(world.gmail, name, lambda *a, _r=real: (check(), _r(*a))[1])
    world.send()
    assert world.sends() == 1 and seen and set(seen) == {0}


def test_api_errors_and_auth(world):
    world.create()
    other = uuid.uuid4()
    with world.client() as c:
        assert c.get(f"/v1/sequences/{world.seq_id}").status_code == 200
        assert c.get(f"/v1/sequences/{other}").status_code == 404
        assert c.get("/v1/sequences/nonsense").status_code == 404
        assert c.post("/v1/sequences", json={}, headers={"Idempotency-Key": "z"}).status_code == 400
        bad = c.post(f"/v1/steps/{world.step_ids[0]}/resolve", json={"action": "stop", "expected_version": 99})
        assert (bad.status_code, bad.json()["error"]) == (409, "version_conflict")
        assert c.get(f"/v1/sequences/{world.seq_id}", headers={"Authorization": "Bearer wrong"}).status_code == 401
        world.hf.api.add_mailbox("other@fake.test", "other-token")
        stranger = {"Authorization": "Bearer other-token"}
        for method, url in (("get", f"/v1/sequences/{world.seq_id}"), ("post", f"/v1/sequences/{world.seq_id}/cancel")):
            assert getattr(c, method)(url, headers=stranger).status_code == 404
        assert c.get("/healthz").status_code == 503
        world.hf.heartbeat("w")
        assert c.get("/healthz").status_code == 200
        world.clock.advance(minutes=5)
        assert c.get("/healthz").status_code == 503


def test_person_actions(world):
    world.create(steps=2); world.due(); world.reply("", readable=False); world.send()
    assert world.state() == "REVIEW"
    seq = world.hf.api.get_sequence(world.mailbox_id, world.seq_id)
    world.resolve("dismiss", observation_id=seq["observations"][0]["id"])
    world.send()
    assert (world.state(), world.sends()) == ("SENT", 1)


def test_mark_sent_schedules_the_next_step(world):
    world.create(steps=2); world.due(); world.gmail.script_send("500"); world.send()
    world.clock.advance(minutes=16); world.reconcile()
    world.resolve("mark_sent")
    assert world.state() == "SENT" and world.step(1)["due_at"] is not None


def test_logs_never_carry_bodies_or_secrets(world, caplog):
    handler_output = []

    class Capture(__import__("logging").Handler):
        def emit(self, record):
            handler_output.append(log.JsonFormatter().format(record))
    handler = Capture()
    log.logger.addHandler(handler); log.logger.setLevel("DEBUG")
    try:
        world.create(); world.due(); world.reply("SECRET-REPLY-TEXT"); world.send()
    finally:
        log.logger.removeHandler(handler)
    text = "\n".join(handler_output) + str(world.q("SELECT payload FROM events")) \
        + str(world.q("SELECT evidence FROM observations"))
    assert handler_output
    for secret in ("SECRET-REPLY-TEXT", "Following up", world.token, "My first note"):
        assert secret not in text


def test_slow_report_about_old_attempt_does_not_fence_the_new_worker(world):
    world.create(); world.due(); world.gmail.script_send("refused")
    old = world.pause("w1", "after_send")
    world.to_review_while_in_flight(); world.override()
    new = world.pause("w2", "before_mark")
    old.finish(); world.hf.reconciler().apply_reports()
    new.finish()
    assert (world.state(), world.sends()) == ("SENT", 1)


def test_late_duplicate_is_caught_when_the_next_step_reads(world):
    world.create(steps=2); world.due(); world.gmail.script_send("late"); world.send()
    world.clock.advance(minutes=16); world.reconcile(); world.override(); world.send("w2")
    world.clock.advance(minutes=6); world.reconcile()
    world.gmail.deliver_pending()
    world.clock.advance(hours=73); world.send()
    assert world.events("duplicate_detected") and world.sequence()["status"] == "STOPPED"
    assert world.state(1) == "STOPPED" and world.sends() == 2


def test_unexpected_api_errors_say_nothing_private(world, capsys):
    def boom(*a):
        raise RuntimeError("PRIVATE-DETAIL")
    world.create()
    world.hf.api.get_sequence = boom
    with world.client() as c:
        r = c.get(f"/v1/sequences/{world.seq_id}")
    out = capsys.readouterr()
    assert r.status_code == 500 and "PRIVATE-DETAIL" not in r.text + out.out + out.err
