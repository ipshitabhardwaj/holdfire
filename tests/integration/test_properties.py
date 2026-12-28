"""Hypothesis drives random sequences of events against the real database."""
import os

import psycopg
import pytest
from hypothesis import HealthCheck, settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule, run_state_machine_as_test

from conftest import TABLES
from holdfire.domain.errors import ApiError
from holdfire.worker.hooks import CRASH_POINTS, SimulatedCrash
from world import World

SENDS = ["accept", "refused", "401", "400", "429", "500", "500_accept", "timeout", "timeout_accept", "late"]


@pytest.mark.timeout(900)      # 150 histories; connection setup is much slower on some machines
def test_random_histories_keep_the_guarantees(database):
    class Histories(RuleBasedStateMachine):
        @initialize()
        def start(self):
            with psycopg.connect(database["owner"], autocommit=True) as c:
                c.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
            self.w = World(database["app"])
            self.w.create(steps=2)
            self.stopped_at = None

        @rule(outcome=st.sampled_from(SENDS), crash=st.one_of(st.none(), st.sampled_from(CRASH_POINTS)))
        def worker_pass(self, outcome, crash):
            w = self.w
            w.gmail.set(send_script=[outcome])
            if crash:
                w.hooks.crash_at(crash)
            try:
                w.send()
            except SimulatedCrash:
                pass
            finally:
                w.hooks.actions.clear()

        @rule(hours=st.sampled_from([0, 0.02, 0.3, 1, 24, 75, 100]))
        def time_passes(self, hours):
            self.w.clock.advance(hours=hours)

        @rule()
        def recovery(self):
            self.w.reap(); self.w.reconcile(); self.w.clean()

        @rule()
        def slow_call_lands(self):
            self.w.gmail.deliver_pending()

        @rule()
        def reply(self):
            self.w.reply()

        @rule(hide=st.booleans(), strip=st.booleans())
        def mailbox_quirks(self, hide, strip):
            self.w.gmail.set(hide_sent=hide, strip_header=strip)

        @rule()
        def reveal(self):
            self.w.gmail.reveal()

        @rule()
        def cancel(self):
            self.w.cancel()

        @rule(step=st.integers(0, 1),
              action=st.sampled_from(["mark_sent", "confirm_not_sent", "override_and_retry", "stop"]))
        def person(self, step, action):
            try:
                self.w.resolve(action, step, accept_duplicate_risk=True, note="n")
            except ApiError:
                pass

        @invariant()
        def duplicates_need_an_override(self):
            if hasattr(self, "w"):
                self.w.check_invariant()

        @invariant()
        def database_rules_hold(self):
            if not hasattr(self, "w"):
                return
            live = self.w.q("SELECT step_id FROM attempts WHERE result IS DISTINCT FROM 'NOT_SENT' "
                            "AND overridden_at IS NULL GROUP BY step_id HAVING count(*) > 1")
            assert live == []
            # Without an override, a second call on a step happens only after a proven NOT_SENT.
            for s in self.w.step_ids:
                attempts = self.w.q("SELECT * FROM attempts WHERE step_id = %s ORDER BY attempt_no", s)
                for i, a in enumerate(attempts[1:], 1):
                    assert all(p["result"] == "NOT_SENT" or p["overridden_at"] for p in attempts[:i])

        def teardown(self):
            if hasattr(self, "w"):
                self.w.close()

    run_state_machine_as_test(Histories, settings=settings(
        max_examples=int(os.environ.get("HYPOTHESIS_EXAMPLES", "150")), stateful_step_count=30, deadline=None,
        suppress_health_check=[HealthCheck.too_slow], derandomize=True, database=None))
