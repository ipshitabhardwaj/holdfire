"""Failure matrix row 35: same api key different body."""
from world import ME, THEM


def test(world):
    w = world
    m = w.gmail.deliver(sender=ME, to=THEM, subject="Internship", text="Hi")
    body = {"recipient_email": THEM, "thread_id": m.thread_id, "initial_message_id": m.id,
            "steps": [{"step_no": 1, "delay_hours": 96, "body": "Following up."}]}
    with w.client() as c:
        c.post("/v1/sequences", json=body, headers={"Idempotency-Key": "k1"})
        body["steps"][0]["body"] = "Something else."
        r = c.post("/v1/sequences", json=body, headers={"Idempotency-Key": "k1"})
    assert (r.status_code, r.json()["error"]) == (422, "idempotency_key_reused") and w.sends() == 0
