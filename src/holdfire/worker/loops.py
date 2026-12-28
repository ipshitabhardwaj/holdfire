"""Reaper, reconciler and draft cleaner. All are safe to run in several processes."""
from ..domain.states import Result
from ..gmail import port
from ..observability import log
from . import mailbox_read


class Reaper:
    def __init__(self, recovery):
        self.recovery = recovery

    def run_once(self) -> int:
        return sum(1 for step_id in self.recovery.expired_sends() if self.recovery.reap(step_id))


class Reconciler:
    def __init__(self, recovery, store, gmail, mailbox_ref):
        self.recovery, self.store, self.gmail, self.mailbox_ref = recovery, store, gmail, mailbox_ref

    def _read(self, step_id):
        ctx = self.store.context(step_id)
        if ctx["mailbox"]["status"] != "ACTIVE":
            return None
        try:
            return mailbox_read.read(self.gmail, self.mailbox_ref(ctx["mailbox"]), ctx["sequence"],
                                     need_thread=True)
        except port.AuthRevoked:
            self.store.pause_mailbox(ctx["mailbox"]["id"])
        except Exception as e:
            log.emit("read_error", step_id=step_id, exception_type=type(e).__name__)
        return None

    def apply_reports(self) -> int:
        applied = 0
        for r in self.recovery.unapplied_reports():
            messages = self._read(r["step_id"]) if r["reported_outcome"] == Result.NOT_SENT else None
            applied += self.recovery.apply_report(r["id"], r["step_id"], messages)
        return applied

    def run_once(self) -> int:
        done = self.apply_reports()
        for row in self.recovery.due_reconciliations():
            done += self.recovery.reconcile(row["id"], row["version"], self._read(row["id"])) is not None
        for step_id in self.recovery.due_crosschecks():
            self.recovery.crosscheck(step_id, self._read(step_id), final=True)
        return done


class DraftCleaner:
    def __init__(self, recovery, store, gmail, mailbox_ref):
        self.recovery, self.store, self.gmail, self.mailbox_ref = recovery, store, gmail, mailbox_ref

    def run_once(self) -> int:
        removed = 0
        for row in self.recovery.cleanable():
            mbx = self.mailbox_ref(self.store.context(row["id"])["mailbox"])
            try:
                for key in {row["draft_key"], *row["keys"]}:
                    for draft_id in self.gmail.find_drafts(mbx, key):
                        self.gmail.delete_draft(mbx, draft_id)
                        removed += 1
            except Exception as e:
                log.emit("cleaner_error", step_id=row["id"], exception_type=type(e).__name__)
                continue
            self.recovery.cleaned(row["id"], row["draft_key"])
        return removed
