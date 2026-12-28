"""Timing and limit values from the specification, in one place."""
from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True)
class Policy:
    version: str = "1"
    min_gap: timedelta = timedelta(hours=24)
    deadline_window: timedelta = timedelta(hours=48)   # also enforced by a CHECK constraint
    max_wait_span: timedelta = timedelta(days=30)
    lease: timedelta = timedelta(seconds=120)
    api_timeout_seconds: float = 30.0
    mark_deadline: timedelta = timedelta(seconds=10)
    override_wait: timedelta = timedelta(minutes=15)
    unknown_review_after: timedelta = timedelta(minutes=15)
    unreadable_review_after: timedelta = timedelta(hours=24)
    unknown_recheck: timedelta = timedelta(seconds=30)
    review_recheck: timedelta = timedelta(hours=1)
    review_window: timedelta = timedelta(days=7)
    crosscheck_delay: timedelta = timedelta(minutes=5)
    backoff_base: timedelta = timedelta(seconds=30)
    backoff_cap: timedelta = timedelta(hours=1)
    send_failure_limit: int = 3
    lease_expiry_limit: int = 5
    default_rate_limit_block: timedelta = timedelta(seconds=60)
