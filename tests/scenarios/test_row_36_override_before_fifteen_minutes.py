"""Failure matrix row 36: override before fifteen minutes."""
def test(world):
    w = world
    w.create(); w.due(); w.gmail.script_send("500"); w.send()
    w.clock.advance(minutes=5)
    with w.client() as c:
        r = c.post(f"/v1/steps/{w.step_ids[0]}/resolve", json={
            "action": "override_and_retry", "expected_version": w.step()["version"],
            "accept_duplicate_risk": True, "note": "retry"})
    assert (r.status_code, r.json()["error"]) == (422, "too_soon") and w.sends() == 0
