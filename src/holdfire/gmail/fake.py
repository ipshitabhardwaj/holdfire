"""An in-memory mailbox with scripted failures. It never touches the network.

With persist_path the state is shared between processes through a locked file, for demonstrations.
"""
import functools
import os
import pickle
import threading
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from ..domain.clock import SystemClock
from .filelock import lock_file
from ..policy.classify import HEADER_DRAFT_KEY
from ..policy.model import DeliveryReport, Message
from . import port


@dataclass
class _Stored:
    message: Message
    visible_at: datetime
    hidden: bool = False


@dataclass
class _Draft:
    thread_id: str
    out: port.OutgoingMessage


@dataclass
class _State:
    messages: dict = field(default_factory=dict)
    drafts: dict = field(default_factory=dict)
    pending: list = field(default_factory=list)      # accepted by the network, not yet by Gmail
    accepted: list = field(default_factory=list)     # ids of messages Gmail really sent
    send_script: list = field(default_factory=list)
    read_script: list = field(default_factory=list)
    calls: list = field(default_factory=list)        # every send_draft call
    counter: int = 0
    revoked: bool = False
    strip_header: bool = False
    search_lag: timedelta = timedelta(0)
    hide_sent: bool = False


def _op(fn):
    @functools.wraps(fn)
    def wrapper(self, *a, **kw):
        with self._lock:
            if not self.path:
                return fn(self, *a, **kw)
            with lock_file(self.path + ".lock"):
                if os.path.exists(self.path):
                    with open(self.path, "rb") as f:
                        self.s = pickle.load(f)      # our own dev file, never outside input
                try:
                    return fn(self, *a, **kw)
                finally:
                    with open(self.path + ".tmp", "wb") as f:
                        pickle.dump(self.s, f)
                    os.replace(self.path + ".tmp", self.path)
    return wrapper


class FakeGmail:
    def __init__(self, clock=None, persist_path: str | None = None):
        self.clock = clock or SystemClock()
        self.path = persist_path
        self.s = _State()
        self._lock = threading.RLock()

    # ---- test and demo controls ------------------------------------------------
    @_op
    def script_send(self, *outcomes: str):
        """accept refused 401 400 429 500 500_accept timeout timeout_accept late unreadable crash"""
        self.s.send_script.extend(outcomes)

    @_op
    def script_read(self, *failures):
        """unavailable, rate_limit, search_page, ok; consumed one per read call"""
        self.s.read_script.extend(failures)

    @_op
    def set(self, **options):
        for k, v in options.items():
            setattr(self.s, k, v)

    def _next_id(self, prefix):
        self.s.counter += 1
        return f"{prefix}{self.s.counter:05d}"

    @_op
    def deliver(self, *, sender: str, to: str, subject: str = "", text: str = "", thread_id: str | None = None,
                headers: dict | None = None, report: DeliveryReport | None = None, at: datetime | None = None,
                readable: bool = True, hidden: bool = False, visible_after: timedelta = timedelta(0)) -> Message:
        at = at or self.clock.now()
        mid = self._next_id("msg_")
        m = Message(mid, thread_id or self._next_id("thr_"), sender.lower(), (to.lower(),), at, subject, text,
                    {"message-id": f"<{mid}@fake.test>", **{k.lower(): v for k, v in (headers or {}).items()}},
                    report, readable)
        self.s.messages[mid] = _Stored(m, at + visible_after, hidden)
        return m

    @_op
    def accepted(self) -> list[Message]:
        return [self.s.messages[i].message for i in self.s.accepted]

    @_op
    def calls(self) -> list:
        return list(self.s.calls)

    @_op
    def drafts(self) -> dict:
        return dict(self.s.drafts)

    @_op
    def reveal(self):
        for item in self.s.messages.values():
            item.hidden, item.visible_at = False, min(item.visible_at, self.clock.now())

    @_op
    def remove_draft(self, draft_id: str):
        self.s.drafts.pop(draft_id, None)

    @_op
    def deliver_pending(self) -> list[Message]:
        """A slow call finally lands, even if the draft has since been used."""
        out = [self._send(d) for d in self.s.pending]
        self.s.pending.clear()
        return out

    def _send(self, draft: _Draft) -> Message:
        o = draft.out
        mid = self._next_id("msg_")
        headers = {"message-id": f"<{mid}@fake.test>"}
        if not self.s.strip_header:
            headers[HEADER_DRAFT_KEY] = o.draft_key
        m = Message(mid, draft.thread_id, o.sender.lower(), (o.to.lower(),), self.clock.now(), o.subject,
                    o.body, headers)
        self.s.messages[mid] = _Stored(m, m.at + self.s.search_lag, self.s.hide_sent)
        self.s.accepted.append(mid)
        return m

    # ---- the port ---------------------------------------------------------------
    def _read_gate(self, *, search: bool = False):
        if self.s.revoked:
            raise port.AuthRevoked()
        if not self.s.read_script:
            return
        step = self.s.read_script[0]
        if step == "search_page" and not search:
            return
        self.s.read_script.pop(0)
        if step == "unavailable":
            raise port.MailboxUnavailable("down")
        if step == "rate_limit":
            raise port.MailboxUnavailable("rate limited", self.clock.now() + timedelta(minutes=10))
        if step == "search_page":
            raise port.MailboxUnavailable("page 2 of search failed")

    def _visible(self, item: _Stored) -> bool:
        return not item.hidden and item.visible_at <= self.clock.now()

    @_op
    def get_thread(self, mailbox, thread_id):
        self._read_gate()
        if not any(i.message.thread_id == thread_id for i in self.s.messages.values()):
            raise port.NotFound(thread_id)
        return [i.message for i in self.s.messages.values()
                if i.message.thread_id == thread_id and self._visible(i)]

    @_op
    def search_messages(self, mailbox, sender, after):
        self._read_gate(search=True)
        sender = sender.lower()
        return [i.message.id for i in self.s.messages.values()
                if self._visible(i) and i.message.at >= after and sender in i.message.sender]

    @_op
    def get_message(self, mailbox, message_id):
        self._read_gate()
        item = self.s.messages.get(message_id)
        if not item or not self._visible(item):
            raise port.NotFound(message_id)
        return item.message

    @_op
    def create_draft(self, mailbox, thread_id, message):
        self._read_gate()
        draft_id = self._next_id("drf_")
        self.s.drafts[draft_id] = _Draft(thread_id, replace(message))
        return draft_id

    @_op
    def get_draft(self, mailbox, draft_id):
        self._read_gate()
        d = self.s.drafts.get(draft_id)
        return port.DraftInfo(True, port.body_hash(d.out.body)) if d else port.DraftInfo(False)

    @_op
    def find_drafts(self, mailbox, draft_key):
        self._read_gate()
        return [i for i, d in self.s.drafts.items() if d.out.draft_key == draft_key]

    @_op
    def delete_draft(self, mailbox, draft_id):
        self.s.drafts.pop(draft_id, None)

    @_op
    def refresh_auth(self, mailbox):
        return not self.s.revoked

    @_op
    def send_draft(self, mailbox, draft_id, timeout):
        self.s.calls.append((draft_id, self.clock.now()))
        outcome = self.s.send_script.pop(0) if self.s.send_script else "accept"
        unknown = lambda why: port.SendResult(port.UNKNOWN, reason=why)
        not_sent = lambda why, at=None: port.SendResult(port.NOT_SENT, reason=why, retry_at=at)
        if outcome == "refused":
            return not_sent(port.CONNECT_FAILED)
        if outcome == "401" or self.s.revoked:
            return not_sent(port.AUTH)
        if outcome == "400":
            return not_sent(port.REJECTED)
        if outcome == "429":
            return not_sent(port.RATE_LIMITED, self.clock.now() + timedelta(minutes=10))
        if outcome in ("500", "timeout"):
            return unknown(outcome)
        draft = self.s.drafts.get(draft_id)
        if draft is None:
            return unknown("draft_not_found")
        if outcome == "late":
            self.s.pending.append(draft)
            return unknown("timeout")
        message = self._send(draft)
        del self.s.drafts[draft_id]                  # Gmail deletes a draft when it is sent
        if outcome in ("500_accept", "timeout_accept", "unreadable"):
            return unknown(outcome)
        return port.SendResult(port.ACCEPTED, message.id, message.thread_id)
