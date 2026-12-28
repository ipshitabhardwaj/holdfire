"""Failure matrix row 34: same api key and body twice."""
from world import ME, THEM


def test(world):
    w = world
    m = w.gmail.deliver(sender=ME, to=THEM, subject="Internship", text="Hi")
    body = {"recipient_email": THEM, "thread_id": m.thread_id, "initial_message_id": m.id,
            "steps": [{"step_no": 1, "delay_hours": 96, "body": "Following up."}]}
    with w.client() as c:
        a = c.post("/v1/sequences", json=body, headers={"Idempotency-Key": "k1"})
        b = c.post("/v1/sequences", json=body, headers={"Idempotency-Key": "k1"})
    assert (a.status_code, b.status_code) == (201, 201) and a.json() == b.json()
    assert w.q("SELECT count(*) AS n FROM sequences")[0]["n"] == 1 and w.sends() == 0
