"""The normalised snapshot the policy sees. It never sees Gmail objects."""
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class Verdict(StrEnum):
    SEND = "SEND"
    WAIT = "WAIT"
    REVIEW = "REVIEW"
    STOP = "STOP"

    @property
    def rank(self) -> int:
        return {"SEND": 0, "WAIT": 1, "REVIEW": 2, "STOP": 3}[self.value]


class MessageClass(StrEnum):
    OWN = "OWN"
    MANUAL_FOLLOW_UP = "MANUAL_FOLLOW_UP"
    BOUNCE_PERMANENT = "BOUNCE_PERMANENT"
    BOUNCE_TRANSIENT = "BOUNCE_TRANSIENT"
    AUTO_REPLY_DATED = "AUTO_REPLY_DATED"
    AUTO_REPLY_UNDATED = "AUTO_REPLY_UNDATED"
    OPT_OUT = "OPT_OUT"
    HUMAN_REPLY = "HUMAN_REPLY"
    COLLEAGUE = "COLLEAGUE"
    UNCLASSIFIED = "UNCLASSIFIED"


STOP_CLASSES = frozenset({MessageClass.MANUAL_FOLLOW_UP, MessageClass.BOUNCE_PERMANENT,
                          MessageClass.OPT_OUT, MessageClass.HUMAN_REPLY})
DISMISSABLE = frozenset({MessageClass.AUTO_REPLY_UNDATED, MessageClass.COLLEAGUE,
                         MessageClass.UNCLASSIFIED})
WAIT_CLASSES = frozenset({MessageClass.AUTO_REPLY_DATED, MessageClass.BOUNCE_TRANSIENT})


@dataclass(frozen=True)
class DeliveryReport:
    action: str | None = None          # "failed", "delayed", ...
    status: str | None = None          # "5.1.1", "4.4.7", ...
    recipients: tuple[str, ...] = ()


@dataclass(frozen=True)
class Message:
    id: str
    thread_id: str
    sender: str                        # bare lower-case address
    recipients: tuple[str, ...]        # To + Cc + Bcc, bare lower-case
    at: datetime
    subject: str = ""
    text: str = ""                     # used for classification only, never stored
    headers: dict = field(default_factory=dict)   # lower-cased names
    report: DeliveryReport | None = None
    readable: bool = True


@dataclass(frozen=True)
class Observation:
    message_id: str
    cls: MessageClass
    occurred_at: datetime
    wait_until: datetime | None = None
    sender: str = ""
    dismissed: bool = False
    id: str | None = None              # database id, when stored


@dataclass(frozen=True)
class Snapshot:
    mailbox_email: str
    recipient_email: str
    thread_id: str
    initial_message_id: str
    initial_sent_at: datetime
    known_draft_keys: frozenset[str]
    known_message_ids: frozenset[str]
    messages: tuple[Message, ...]
    stored: tuple[Observation, ...]
    base_due_at: datetime
    suppressed: bool = False


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    rules: tuple[str, ...]
    message_ids: tuple[str, ...]
    new_observations: tuple[Observation, ...]
    base_due_at: datetime
    policy_due_at: datetime
    deadline_at: datetime
    reason: str | None = None
