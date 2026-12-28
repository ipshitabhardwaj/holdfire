"""Runs the four loops at the specified intervals."""
import os
import socket
import threading
import uuid

from ..observability import log

INTERVALS = {"sender": 5, "reaper": 30, "reconciler": 30, "cleaner": 3600}


def run(app, stop: threading.Event | None = None, intervals: dict | None = None) -> None:
    stop = stop or threading.Event()
    intervals = {**INTERVALS, **(intervals or {})}
    worker_id = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"

    def loop(name, step, every):
        while not stop.is_set():
            try:
                step()
                app.heartbeat(f"{worker_id}:{name}")
            except Exception as e:        # one bad pass must not end the loop
                log.emit("loop_error", loop=name, worker_id=worker_id, exception_type=type(e).__name__)
            stop.wait(every)

    sender = app.sender(worker_id)

    def send_all_due():
        for _ in range(100):
            if not sender.run_once():
                break

    steps = {"sender": send_all_due, "reaper": app.reaper().run_once,
             "reconciler": app.reconciler().run_once, "cleaner": app.cleaner().run_once}
    threads = [threading.Thread(target=loop, args=(n, s, intervals[n]), daemon=True) for n, s in steps.items()]
    for t in threads:
        t.start()
    app.heartbeat(worker_id)
    while not stop.is_set():
        stop.wait(1)
    for t in threads:
        t.join(timeout=40)
