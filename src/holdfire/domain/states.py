"""Step states and the only transitions that exist (specification section A)."""
from enum import StrEnum


class State(StrEnum):
    SCHEDULED = "SCHEDULED"
    CLAIMED = "CLAIMED"
    SENDING = "SENDING"
    SENT = "SENT"
    UNKNOWN = "UNKNOWN"
    STOPPED = "STOPPED"
    REVIEW = "REVIEW"


class Result(StrEnum):
    ACCEPTED = "ACCEPTED"
    NOT_SENT = "NOT_SENT"
    UNKNOWN = "UNKNOWN"


_S, _C, _G, _T, _U, _X, _R = (State.SCHEDULED, State.CLAIMED, State.SENDING, State.SENT,
                              State.UNKNOWN, State.STOPPED, State.REVIEW)

TRANSITIONS: dict[str, frozenset[tuple[State, State]]] = {
    "T1": frozenset({(_S, _C)}), "T2": frozenset({(_C, _S)}), "T3": frozenset({(_C, _X)}),
    "T4": frozenset({(_C, _R)}), "T5": frozenset({(_C, _G)}), "T6": frozenset({(_G, _G)}),
    "T7": frozenset({(_C, _C)}), "T8": frozenset({(_G, _T)}), "T9": frozenset({(_G, _S)}),
    "T10": frozenset({(_G, _R)}), "T11": frozenset({(_G, _U)}), "T12": frozenset({(_U, _T)}),
    "T13": frozenset({(_U, _S)}), "T14": frozenset({(_U, _R)}),
    "T15": frozenset({(_S, _T), (_C, _T), (_G, _T), (_R, _T)}),
    "T16": frozenset({(_R, _T)}), "T17": frozenset({(_S, _X), (_C, _X)}),
    "T18": frozenset({(_G, _X)}), "T19": frozenset({(_R, _X)}), "T20": frozenset({(_X, _T)}),
    "T21": frozenset({(_R, _S)}), "T22": frozenset({(_R, _S)}), "T23": frozenset({(_R, _S)}),
}


class IllegalTransition(Exception):
    pass


def check_transition(label: str, source: str, target: str) -> None:
    if (State(source), State(target)) not in TRANSITIONS[label]:
        raise IllegalTransition(f"{label} does not allow {source} -> {target}")


def is_blocking(result: str | None, overridden: bool) -> bool:
    """An attempt blocks a new one unless it is proven NOT_SENT or overridden."""
    return result != Result.NOT_SENT and not overridden
