"""The only door to a mailbox. Real and fake adapters implement this."""
import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from ..policy.classify import strip_quoted
from ..policy.model import Message


@dataclass(frozen=True)
class MailboxRef:
    id: str
    email: str
    credentials: dict | None = None


@dataclass(frozen=True)
class OutgoingMessage:
    sender: str
    to: str
    subject: str
    body: str
    draft_key: str
    in_reply_to: str | None = None
    references: str | None = None


@dataclass(frozen=True)
class DraftInfo:
    exists: bool
    body_hash: str | None = None


# send_draft outcomes
ACCEPTED, NOT_SENT, UNKNOWN = "ACCEPTED", "NOT_SENT", "UNKNOWN"
# NOT_SENT reasons
CONNECT_FAILED, AUTH, REJECTED, RATE_LIMITED = "CONNECT_FAILED", "AUTH", "REJECTED", "RATE_LIMITED"


@dataclass(frozen=True)
class SendResult:
    outcome: str
    message_id: str | None = None
    thread_id: str | None = None
    reason: str | None = None
    retry_at: datetime | None = None


class MailboxUnavailable(Exception):
    def __init__(self, reason: str = "unavailable", retry_at: datetime | None = None):
        super().__init__(reason)
        self.retry_at = retry_at


class AuthRevoked(Exception):
    pass


class NotFound(Exception):
    pass


READ_ERRORS = (MailboxUnavailable, AuthRevoked, NotFound)


def body_hash(body: str) -> str:
    normal = " ".join(strip_quoted(body or "").split())
    return hashlib.sha256(normal.encode()).hexdigest()


class Gmail(Protocol):
    def get_thread(self, mailbox: MailboxRef, thread_id: str) -> list[Message]: ...
    def search_messages(self, mailbox: MailboxRef, sender: str, after: datetime) -> list[str]: ...
    def get_message(self, mailbox: MailboxRef, message_id: str) -> Message: ...
    def create_draft(self, mailbox: MailboxRef, thread_id: str, message: OutgoingMessage) -> str: ...
    def get_draft(self, mailbox: MailboxRef, draft_id: str) -> DraftInfo: ...
    def find_drafts(self, mailbox: MailboxRef, draft_key: str) -> list[str]: ...
    def send_draft(self, mailbox: MailboxRef, draft_id: str, timeout: float) -> SendResult: ...
    def delete_draft(self, mailbox: MailboxRef, draft_id: str) -> None: ...
    def refresh_auth(self, mailbox: MailboxRef) -> bool: ...
