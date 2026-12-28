"""Deadline and retry arithmetic. Pure functions; see the Lateness section."""
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from .config import Policy


@dataclass(frozen=True)
class Timing:
    base_due_at: datetime
    policy_due_at: datetime
    deadline_at: datetime


def base_due(previous_sent_at: datetime, delay: timedelta, cfg: Policy) -> datetime:
    return previous_sent_at + max(delay, cfg.min_gap)


def timing(base_due_at: datetime, waits: list[datetime], cfg: Policy) -> Timing:
    """Recomputed from stored waits every time, never accumulated."""
    policy_due = max([base_due_at, *waits])
    return Timing(base_due_at, policy_due, policy_due + cfg.deadline_window)


def ooo_wait_until(return_date) -> datetime:
    return datetime.combine(return_date + timedelta(days=1), time(0), tzinfo=timezone.utc)


def bounce_wait_until(report_time: datetime) -> datetime:
    return report_time + timedelta(hours=24)


def backoff(failures: int, cfg: Policy, jitter: float = 0.0) -> timedelta:
    """Exponential backoff capped at cfg.backoff_cap. jitter is in [0, 1)."""
    seconds = cfg.backoff_base.total_seconds() * (2 ** max(0, min(failures - 1, 20)))
    seconds *= 1 + 0.2 * jitter
    return timedelta(seconds=min(seconds, cfg.backoff_cap.total_seconds()))
