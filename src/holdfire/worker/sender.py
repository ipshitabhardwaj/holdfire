"""Claim one due step and take it through draft, read, authorise, mark, send, record."""
from ..gmail import port
from ..gmail.mime import reply_subject
from ..observability import log
from ..store.evidence import find_sent
from . import mailbox_read


class Sender:
    def __init__(self, store, gmail, mailbox_ref, hooks, cfg, clock, worker_id="sender-1", recovery=None):
        self.store, self.gmail, self.mailbox_ref, self.hooks = store, gmail, mailbox_ref, hooks
        self.cfg, self.clock, self.worker_id, self.recovery = cfg, clock, worker_id, recovery

    def run_once(self) -> bool:
        claim = self.store.claim(self.worker_id)
        if claim is None:
            return False
        self.process(claim)
        return True

    def process(self, claim) -> None:
        self.hooks.at("after_claim")
        ctx = self.store.context(claim.step_id)
        mbx = self.mailbox_ref(ctx["mailbox"])
        try:
            draft_id = self._ensure_draft(claim, ctx, mbx)
            if draft_id is None:
                return
            read_at = self.clock.now()
            messages = mailbox_read.read(self.gmail, mbx, ctx["sequence"])
        except port.AuthRevoked:
            self.store.read_failed(claim, needs_auth=True, error="auth_revoked")
            return
        except port.MailboxUnavailable as e:
            self.store.read_failed(claim, retry_at=e.retry_at, block=e.retry_at is not None,
                                   error="mailbox_unavailable")
            return
        except port.NotFound:
            self.store.read_failed(claim, error="not_found")
            return
        except Exception as e:                       # an unexpected read error is still "no read"
            log.emit("read_error", step_id=claim.step_id, exception_type=type(e).__name__)
            self.store.read_failed(claim, error="read_error")
            return
        self.hooks.at("after_read")
        self.hooks.at("before_authorise")
        auth = self.store.authorise(claim, messages, read_at)
        if auth is None:
            return
        self.hooks.at("after_authorise")
        self.hooks.at("before_mark")
        if not self.store.send_mark(claim, auth.attempt_id):
            self.store.abort_unmarked(claim, auth.attempt_id)
            return
        self.hooks.at("after_mark")
        try:
            result = self.gmail.send_draft(mbx, auth.draft_id, self.cfg.api_timeout_seconds)
        except Exception as e:                       # the adapter must not raise; if it does: unknown
            result = port.SendResult(port.UNKNOWN, reason=type(e).__name__)
        self.hooks.at("after_send")
        if result.outcome == port.NOT_SENT and result.reason == port.AUTH and not self.gmail.refresh_auth(mbx):
            self.store.pause_mailbox(ctx["mailbox"]["id"])
        if self.store.record(claim, auth.attempt_id, result) and result.outcome == port.ACCEPTED:
            self._check_crossed(claim.step_id, mbx, ctx["sequence"])

    def _ensure_draft(self, claim, ctx, mbx) -> str | None:
        """Reuse the draft when it is still there; otherwise make one under a saved key."""
        step, seq, attempts = ctx["step"], ctx["sequence"], ctx["attempts"]
        wanted = port.body_hash(step["body"])
        replace = False
        if step["draft_id"]:
            info = self.gmail.get_draft(mbx, step["draft_id"])
            if info.exists and info.body_hash in (None, wanted):
                return step["draft_id"]
            replace = True                           # gone or edited: a replacement gets a new key
        key = self.store.set_draft(claim, new_key=replace)
        if key is None:
            return None
        self.hooks.at("after_draft_key")
        for draft_id in ([] if replace else self.gmail.find_drafts(mbx, key)):
            if self.gmail.get_draft(mbx, draft_id).body_hash in (None, wanted):
                return draft_id if self.store.set_draft(claim, draft_id=draft_id) else None
        initial = self.gmail.get_message(mbx, seq["initial_message_id"])
        message_id = initial.headers.get("message-id")
        references = " ".join(filter(None, [initial.headers.get("references"), message_id])) or None
        draft_id = self.gmail.create_draft(mbx, seq["thread_id"], port.OutgoingMessage(
            sender=mbx.email, to=seq["recipient_email"], subject=reply_subject(initial.subject),
            body=step["body"], draft_key=key, in_reply_to=message_id, references=references))
        self.hooks.at("after_draft_create")
        return draft_id if self.store.set_draft(claim, draft_id=draft_id) else None

    def _check_crossed(self, step_id, mbx, seq) -> None:
        """Immediately after acceptance; the reconciler looks once more a few minutes later."""
        try:
            messages = mailbox_read.read(self.gmail, mbx, seq)
        except Exception:
            return
        self.recovery.crosscheck(step_id, messages, final=False)
