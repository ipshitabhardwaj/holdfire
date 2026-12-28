"""Narrated scenarios: `holdfire demo [name]`. Fake mailbox, simulated clock, real PostgreSQL."""
import threading

from .observability import log
from .sim import Sim
from .tempdb import temporary_database
from .worker.hooks import Hooks


def show(sim, label):
    step = sim.view()["steps"][0]
    print(f"   {label:<52} state={step['state']:<9} reason={step['reason'] or '-':<20} sends={sim.sends()}")


def reply(sim):
    sim.create(); sim.clock.advance(hours=97)
    sim.reply(subject="Your note", thread=False)
    print("   The founder replied in a NEW thread.")
    sim.send(); show(sim, "worker pass")


def ambiguous(sim):
    sim.create(); sim.clock.advance(hours=97)
    sim.gmail.script_send("timeout_accept")
    sim.send(); show(sim, "Gmail accepted, but the response timed out")
    sim.send("w2"); show(sim, "another worker pass: no retry")
    sim.recover(1); show(sim, "reconciler finds our draft key in Sent")


def crash(sim):
    sim.create(); sim.clock.advance(hours=97)
    sim.crash("after_send"); show(sim, "worker killed after Gmail accepted")
    sim.recover(); show(sim, "reaper + reconciler")


def workers(sim):
    sim.create(); sim.clock.advance(hours=97)
    barrier, won = threading.Barrier(4), []

    def work(n):
        barrier.wait()
        won.append(sim.send(f"w{n}"))
    threads = [threading.Thread(target=work, args=(n,)) for n in range(4)]
    [t.start() for t in threads]; [t.join() for t in threads]
    print(f"   4 workers started together; {sum(won)} claimed the step.")
    show(sim, "result")


def cancel(sim):
    for point, label in (("before_mark", "cancel lands BEFORE the send mark"),
                         ("after_mark", "cancel lands AFTER the send mark")):
        sim.create(steps=2); sim.clock.advance(hours=97)
        answer = {}
        hooks = Hooks()
        hooks.on(point, lambda: answer.update(sim.hf.api.cancel(sim.mailbox_id, sim.seq_id)))
        before = sim.sends()
        sim.send(hooks=hooks)
        print(f"   {label}: new sends={sim.sends() - before}, "
              f"may_already_be_sent={len(answer['may_already_be_sent'])}, state={sim.state()}")


def override(sim):
    sim.create(); sim.clock.advance(hours=97)
    sim.gmail.script_send("late")
    sim.send(); show(sim, "the call is still in flight; result unknown")
    sim.recover(16); show(sim, "no evidence after 15 minutes")
    step = sim.view()["steps"][0]
    sim.hf.api.resolve(sim.mailbox_id, step["id"], action="override_and_retry", expected_version=step["version"],
                       accept_duplicate_risk=True, note="demo")
    sim.send("w2"); show(sim, "a person overrides: retried")
    sim.gmail.deliver_pending()
    sim.recover(6); show(sim, "the old call lands anyway: duplicate detected")
    print(f"   sequence is now {sim.view()['status']} ({sim.view()['stop_reason']}). "
          "Overriding gives up the one-attempt guarantee.")


DEMOS = {"reply": reply, "ambiguous": ambiguous, "crash": crash, "workers": workers, "cancel": cancel,
         "override": override}


def run_demo(settings, name: str = "all") -> int:
    if name != "all" and name not in DEMOS:
        raise SystemExit(f"Unknown demo. Choose from: all, {', '.join(DEMOS)}")
    log.configure("CRITICAL")
    for key in (DEMOS if name == "all" else [name]):
        print(f"\n== {key}")
        with temporary_database(settings.owner_database_url, settings.app_password) as dsn:
            sim = Sim(dsn)
            try:
                DEMOS[key](sim)
            finally:
                sim.close()
    return 0
