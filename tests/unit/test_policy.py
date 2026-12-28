from datetime import datetime, timedelta, timezone

import pytest

from holdfire.domain.config import Policy
from holdfire.domain.deadlines import backoff, base_due, timing
from holdfire.domain.states import TRANSITIONS, IllegalTransition, State, check_transition
from holdfire.policy.classify import classify, parse_return_date
from holdfire.policy.decide import decide
from holdfire.policy.model import (Message, MessageClass, Observation, Snapshot, Verdict)

T0 = datetime(2027, 1, 1, tzinfo=timezone.utc)
ME, THEM = "me@uni.example", "founder@startup.example"


def msg(text="Hello", sender=THEM, thread="t1", headers=None, subject="Re: x", to=ME, at=None, mid="m2", **kw):
    return Message(mid, thread, sender, (to,), at or T0 + timedelta(days=1), subject, text, headers or {}, **kw)


def cls(m, recipient=THEM, keys=frozenset(), ids=frozenset()):
    o = classify(m, mailbox_email=ME, recipient_email=recipient, thread_id="t1",
                 known_draft_keys=keys, known_message_ids=ids)
    return o and o.cls


@pytest.mark.parametrize("message,expected", [
    (msg("Sounds good"), MessageClass.HUMAN_REPLY),
    (msg("Looping in", sender="x@elsewhere.example"), MessageClass.HUMAN_REPLY),
    (msg("Saw your note", sender="cto@startup.example", thread="t9"), MessageClass.COLLEAGUE),
    (msg("unrelated", sender="x@elsewhere.example", thread="t9"), None),
    (msg("I am out of office", thread="t9"), MessageClass.AUTO_REPLY_UNDATED),
    (msg("back on 12 January 2027", headers={"auto-submitted": "auto-replied"}), MessageClass.AUTO_REPLY_DATED),
    (msg("Thanks", headers={"auto-submitted": "no"}), MessageClass.HUMAN_REPLY),
    (msg("Please unsubscribe me"), MessageClass.OPT_OUT),
    (msg("I'm on leave. Do not email me again."), MessageClass.OPT_OUT),
    (msg("Great, yes.\n\nOn Mon, me wrote:\n> please unsubscribe"), MessageClass.HUMAN_REPLY),
    (msg("> quoted: I am out of office\nYes, let's talk"), MessageClass.HUMAN_REPLY),
    (msg("", readable=False), MessageClass.UNCLASSIFIED),
    (msg("mine", sender=ME, to=THEM), MessageClass.MANUAL_FOLLOW_UP),
    (msg("mine", sender=ME, to="other@x.example"), None),
])
def test_classification(message, expected):
    assert cls(message) == expected


def test_public_domains_are_never_colleagues():
    m = msg("hi", sender="someone@gmail.com", thread="t9")
    assert cls(m, recipient="founder@gmail.com") is None


def test_own_messages_by_key_and_id():
    assert cls(msg(sender=ME, to=THEM, headers={"x-holdfire-draft": "k"}), keys=frozenset({"k"})) == MessageClass.OWN
    assert cls(msg(sender=ME, to=THEM), ids=frozenset({"m2"})) == MessageClass.OWN


@pytest.mark.parametrize("text,expected", [
    ("I will be back on 2027-01-10.", "2027-01-10"),
    ("Returning Monday, January 11th, 2027", "2027-01-11"),
    ("away until 15 Jan", "2027-01-15"),
    ("back on 01/02", None),
    ("away until 10 January, back on 12 January", None),
    ("back on 31 February 2027", None),
    ("I am away", None),
])
def test_return_dates(text, expected):
    got = parse_return_date(text, T0)
    assert (got and got.isoformat()) == expected


def snapshot(messages=(), stored=(), suppressed=False):
    return Snapshot(ME, THEM, "t1", "m1", T0, frozenset(), frozenset({"m1"}), tuple(messages), tuple(stored),
                    T0 + timedelta(days=4), suppressed)


def test_most_restrictive_verdict_wins():
    d = decide(snapshot([msg("out of office", mid="a"), msg("Yes please", mid="b")]), T0 + timedelta(days=4))
    assert d.verdict == Verdict.STOP and d.reason == "human_reply" and d.message_ids == ("a", "b")


def test_stored_stop_evidence_survives_an_empty_read():
    o = Observation("gone", MessageClass.HUMAN_REPLY, T0 + timedelta(days=1))
    assert decide(snapshot(stored=[o]), T0 + timedelta(days=4)).verdict == Verdict.STOP


def test_dismissed_message_is_skipped_on_reread():
    o = Observation("m2", MessageClass.UNCLASSIFIED, T0 + timedelta(days=1), dismissed=True)
    assert decide(snapshot([msg("", readable=False)], [o]), T0 + timedelta(days=4)).verdict == Verdict.SEND


def test_verdicts_by_time():
    assert decide(snapshot(), T0 + timedelta(days=3)).verdict == Verdict.WAIT
    assert decide(snapshot(), T0 + timedelta(days=4)).verdict == Verdict.SEND
    assert decide(snapshot(), T0 + timedelta(days=6, seconds=1)).verdict == Verdict.REVIEW
    assert decide(snapshot(suppressed=True), T0 + timedelta(days=4)).verdict == Verdict.STOP


def test_deadline_formula():
    cfg = Policy()
    base = T0
    assert timing(base, [], cfg).deadline_at == base + timedelta(hours=48)
    assert timing(base, [base - timedelta(days=1)], cfg).policy_due_at == base
    assert timing(base, [base + timedelta(days=3), base + timedelta(days=1)], cfg).policy_due_at == base + timedelta(days=3)
    assert base_due(T0, timedelta(hours=1), cfg) == T0 + cfg.min_gap
    assert backoff(30, cfg, 0.9) == cfg.backoff_cap


def test_transition_table():
    assert len(TRANSITIONS) == 23
    check_transition("T13", State.UNKNOWN, State.SCHEDULED)
    for pairs in TRANSITIONS.values():
        assert (State.UNKNOWN, State.SENDING) not in pairs
        assert all(source != State.SENT for source, _ in pairs)
    with pytest.raises(IllegalTransition):
        check_transition("T8", State.UNKNOWN, State.SENT)


def test_policy_and_domain_import_no_infrastructure():
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[2] / "src" / "holdfire"
    for path in [*(root / "policy").glob("*.py"), *(root / "domain").glob("*.py")]:
        imports = "\n".join(re.findall(r"^\s*(?:from|import) .*$", path.read_text(), re.M))
        assert not re.search(r"psycopg|httpx|fastapi|gmail|store|worker|\bapi\b", imports), path
