"""Wires the pieces together. Everything is injected: clock, mailbox adapter, hooks, randomness."""
import random

from .domain.clock import SystemClock
from .domain.config import Policy
from .gmail.port import MailboxRef
from .store.api_tx import ApiStore
from .store.db import Database
from .store.recovery_tx import RecoveryStore
from .store.worker_tx import WorkerStore
from .worker.hooks import Hooks
from .worker.loops import DraftCleaner, Reaper, Reconciler
from .worker.sender import Sender


class Holdfire:
    def __init__(self, dsn: str, gmail, *, clock=None, cfg: Policy | None = None, hooks: Hooks | None = None,
                 cipher=None, rng: random.Random | None = None, pool_size: int = 10):
        self.clock = clock or SystemClock()
        self.cfg = cfg or Policy()
        self.gmail, self.cipher = gmail, cipher
        self.hooks = hooks or Hooks()
        self.db = Database(dsn, self.clock, max_size=pool_size)
        self.api = ApiStore(self.db, self.cfg)
        self.store = WorkerStore(self.db, self.cfg, rng or random.Random())
        self.recovery = RecoveryStore(self.db, self.cfg)

    def mailbox_ref(self, row: dict) -> MailboxRef:
        creds = None
        if row.get("credentials_encrypted") and self.cipher:
            creds = self.cipher.decrypt(bytes(row["credentials_encrypted"]))
        return MailboxRef(str(row["id"]), row["email"], creds)

    def sender(self, worker_id="sender-1", hooks=None) -> Sender:
        return Sender(self.store, self.gmail, self.mailbox_ref, hooks or self.hooks, self.cfg, self.clock,
                      worker_id, self.recovery)

    def reaper(self) -> Reaper:
        return Reaper(self.recovery)

    def reconciler(self) -> Reconciler:
        return Reconciler(self.recovery, self.store, self.gmail, self.mailbox_ref)

    def cleaner(self) -> DraftCleaner:
        return DraftCleaner(self.recovery, self.store, self.gmail, self.mailbox_ref)

    def heartbeat(self, worker_id: str) -> None:
        with self.db.tx() as t:
            t.run("INSERT INTO worker_heartbeats VALUES (%s,%s) ON CONFLICT (worker_id) "
                  "DO UPDATE SET seen_at = excluded.seen_at", (worker_id, t.now))

    def close(self):
        self.db.close()
