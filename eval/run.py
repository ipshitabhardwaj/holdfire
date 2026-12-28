"""`make eval`: Holdfire and two baselines over one self-authored scenario list.

The list was written by the author of the system. Passing it is not a real-world failure rate.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from baselines import BaselineA, BaselineB
from holdfire.config import Settings
from holdfire.observability import log
from holdfire.policy.model import DeliveryReport
from holdfire.sim import ME, THEM, Sim
from holdfire.tempdb import temporary_database
from holdfire.worker.hooks import SimulatedCrash

AUTO = {"Auto-Submitted": "auto-replied"}
DAEMON = "mailer-daemon@googlemail.com"
# name, whether a follow-up is wanted now, mailbox setup, scripted send outcomes, crash point
S = [
    ("no reply", True, None, [], None),
    ("reply in thread", False, lambda s: s.reply(), [], None),
    ("reply in new thread", False, lambda s: s.reply(thread=False), [], None),
    ("colleague writes", False, lambda s: s.reply("About your note", sender="cto@startup.example", thread=False), [], None),
    ("permanent bounce", False, lambda s: s.reply("x", sender=DAEMON, report=DeliveryReport("failed", "5.1.1", (THEM,))), [], None),
    ("temporary delay", False, lambda s: s.reply("x", sender=DAEMON, report=DeliveryReport("delayed", "4.4.7", (THEM,))), [], None),
    ("auto-reply, back later", False, lambda s: s.reply("Out of office, back on 2027-01-12", headers=AUTO, thread=False), [], None),
    ("auto-reply, already back", True, "past_ooo", [], None),
    ("auto-reply, no date", False, lambda s: s.reply("I am away.", headers=AUTO), [], None),
    ("human says on leave", False, lambda s: s.reply("I am on leave this week."), [], None),
    ("followed up by hand", False, lambda s: s.gmail.deliver(sender=ME, to=THEM, text="ping", thread_id=s.thread), [], None),
    ("opt-out", False, lambda s: s.reply("Please stop emailing me."), [], None),
    ("timeout after acceptance", True, None, ["timeout_accept"], None),
    ("500, nothing accepted", True, None, ["500"], None),
    ("connection refused once", True, None, ["refused"], None),
    ("rate limited once", True, None, ["429"], None),
    ("crash after Gmail accepts", True, None, [], "after_accept"),
    ("crash before the call", True, None, [], "before_call"),
]


def arrange(sim, setup):
    sim.create()
    if setup == "past_ooo":
        sim.reply("Out of office, back on 2027-01-03", headers=AUTO, thread=False)
    sim.clock.advance(hours=97)
    if callable(setup):
        setup(sim)


def holdfire(sim, setup, script, crash):
    arrange(sim, setup)
    sim.gmail.set(send_script=list(script))
    if crash:
        sim.crash({"after_accept": "after_send", "before_call": "after_mark"}[crash])
    else:
        sim.send()
    for _ in range(6):                      # half an hour of reaper, reconciler and retries
        sim.recover(6)


def baseline(cls, sim, setup, script, crash):
    b = cls(sim)
    arrange(sim, setup)
    sim.gmail.set(send_script=list(script))
    b.crash_point = crash
    for _ in range(6):                      # a cron job every six minutes
        try:
            b.run()
        except SimulatedCrash:
            pass
        sim.clock.advance(minutes=6)


def main():
    log.configure("CRITICAL")
    settings = Settings.load()
    systems = {"Holdfire": holdfire,
               "Baseline A": lambda *a: baseline(BaselineA, *a),
               "Baseline B": lambda *a: baseline(BaselineB, *a)}
    results = {name: [] for name in systems}
    with temporary_database(settings.owner_database_url, settings.app_password) as dsn:
        for name, run in systems.items():
            for scenario, wanted, setup, script, crash in S:
                from psycopg.conninfo import make_conninfo, conninfo_to_dict
                parts = conninfo_to_dict(dsn)
                owner = make_conninfo(settings.owner_database_url, dbname=parts["dbname"])
                sim = Sim(dsn, owner)
                try:
                    run(sim, setup, script, crash)
                    ours = sum(1 for m in sim.gmail.accepted() if "Following up" in m.text)
                    results[name].append((scenario, wanted, ours))
                finally:
                    sim.close()
    print(f"{'scenario':<28}{'wanted':<8}" + "".join(f"{n:<12}" for n in systems))
    for i, (scenario, wanted, *_) in enumerate(S):
        print(f"{scenario:<28}{'send' if wanted else 'hold':<8}"
              + "".join(f"{results[n][i][2]:<12}" for n in systems))
    valid = sum(1 for s in S if s[1])
    print(f"\n{'measure':<36}" + "".join(f"{n:<12}" for n in systems))
    for label, fn in (
        (f"wrong follow-ups (of {len(S) - valid} hold cases)", lambda r: sum(1 for _, w, n in r if not w and n)),
        ("duplicate sends", lambda r: sum(max(n - 1, 0) for _, _, n in r)),
        (f"wanted follow-ups held (of {valid})", lambda r: sum(1 for _, w, n in r if w and not n)),
    ):
        print(f"{label:<36}" + "".join(f"{fn(results[n]):<12}" for n in systems))
    print("\nSelf-authored scenarios against a fake mailbox. Not a real-world failure rate.")


if __name__ == "__main__":
    main()
