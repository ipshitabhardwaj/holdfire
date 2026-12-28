"""Failure matrix row 13: two workers claim one step."""
import threading


def test(world):
    w = world
    w.create(); w.due()
    barrier, claims = threading.Barrier(2), []

    def claim(name):
        barrier.wait()
        claims.append(w.hf.store.claim(name))
    threads = [threading.Thread(target=claim, args=(n,)) for n in ("w1", "w2")]
    [t.start() for t in threads]; [t.join() for t in threads]
    won = [c for c in claims if c]
    assert len(won) == 1
    w.hf.sender(won[0].worker_id).process(won[0])
    assert (w.state(), w.sends()) == ("SENT", 1)
