"""The SQL report from the specification: no metrics server needed."""
QUERIES = {
    "steps_by_state": "SELECT state, count(*) AS n FROM steps GROUP BY state ORDER BY state",
    "oldest_due_seconds": "SELECT extract(epoch FROM %(now)s - min(due_at))::int AS seconds FROM steps "
                          "WHERE state = 'SCHEDULED' AND due_at <= %(now)s",
    "oldest_unknown_seconds": "SELECT extract(epoch FROM %(now)s - min(a.call_started_at))::int AS seconds "
                              "FROM steps s JOIN attempts a ON a.step_id = s.id WHERE s.state = 'UNKNOWN'",
    "review_reasons": "SELECT reason, count(*) AS n FROM steps WHERE state = 'REVIEW' GROUP BY reason ORDER BY n DESC",
    "attempt_outcomes": "SELECT coalesce(result,'IN_FLIGHT') AS result, error_class, count(*) AS n "
                        "FROM attempts GROUP BY 1,2 ORDER BY 1,2",
    "read_to_acceptance_seconds": "SELECT round(avg(extract(epoch FROM e.at - (p.payload->>'read_at')::timestamptz))"
                                  "::numeric, 3) AS average, count(*) AS n FROM events e JOIN events p "
                                  "ON p.attempt_id = e.attempt_id AND p.type = 'send_authorised' "
                                  "WHERE e.type = 'send_accepted'",
}


def report(db) -> dict:
    with db.tx() as t:
        return {name: t.all(sql, {"now": t.now} if "%(now)s" in sql else None) for name, sql in QUERIES.items()}
