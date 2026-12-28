"""Named crash points and pause points used by tests."""
import os


class SimulatedCrash(BaseException):
    """BaseException, so no ordinary handler can tidy up after a 'killed' process."""


class Hooks:
    def __init__(self):
        self.actions: dict = {}

    def on(self, name, action):
        self.actions[name] = action

    def crash_at(self, name, times: int = 1):
        remaining = [times]

        def die():
            if remaining[0] > 0:
                remaining[0] -= 1
                raise SimulatedCrash(name)
        self.actions[name] = die

    def at(self, name: str):
        if os.environ.get("HOLDFIRE_CRASHPOINT") == name:
            os._exit(137)          # a real process death, for demonstrations
        action = self.actions.get(name)
        if action:
            action()


CRASH_POINTS = ("after_claim", "after_draft_key", "after_draft_create", "after_read",
                "after_authorise", "after_mark", "after_send")
