# Holdfire engineering specification

 · 

## Guarantees and limits

Until a person overrides, Holdfire’s database authorises at most one possibly-delivered attempt per follow-up. After an override that guarantee no longer applies to that step: the old and new attempts can both deliver. Holdfire never guarantees exactly-once delivery.

Scope: it manages follow-ups to an initial email that has already been sent, for one mailbox per API token.

### Guaranteed, assuming PostgreSQL behaves correctly

- Two workers cannot both authorise the same step.
- A worker with an old lease cannot change a step’s state. It can only store what Gmail told it, which the reconciler may act on.
- An attempt with an unknown outcome is never retried automatically.
- A step leaves UNKNOWN for a retry only with recorded proof that the attempt did not send.
- A stopping event visible at the final mailbox read prevents authorisation.
- Every decision and override is recorded with its inputs, actor and policy version.

Proof of non-delivery means one of two things: no call was ever marked as started, or the executing worker recorded a failure classed NOT_SENT. The second is only as good as that classification. A person’s observation, elapsed time, or a missing, deleted or replaced draft is never proof.

### What depends on people

- mark_sent is truthful. If it is wrong, the recipient never got that follow-up and may still get the next one.
- An override is a considered choice. It can produce a duplicate that Holdfire never detects.
- Dismiss is judged correctly. Dismissing a real reply that was classed COLLEAGUE, UNCLASSIFIED or AUTO_REPLY_UNDATED lets a follow-up go after it.
- Contact elsewhere is reported. The student must cancel after replies on another account or channel.
- Drafts are left alone. A manually sent or edited draft is outside Holdfire’s control.
- Someone reads REVIEW. Until then that follow-up does not go.

### Impossible with the Gmail API

| Not achievable | Why | What Holdfire does |
|---|---|---|
| Exactly-once delivery | Send has no idempotency key (developer report) | One authorised attempt; reconcile; escalate |
| Atomic “send only if no reply” | No conditional send found in the API | Final read, then detect crossed replies |
| Proof of non-delivery from a failed search | Sent mail may not be visible yet | Retry needs recorded proof or an explicit override |
| Stopping a call already in flight | Database fencing cannot reach Gmail | Send deadline, waiting period, draft reuse; an override can still duplicate |
| Proof that a sent email was delivered | A 200 response does not guarantee sending | SENT means accepted by Gmail; later bounces are recorded |
| Seeing contact outside the mailbox | Calls, LinkedIn and other accounts are invisible | Student can cancel; state the limit |
| Certain auto-reply detection | Not every responder marks its mail | Uncertain cases never send |

## Core protocol

The design rests on one rule: commit the intention to send before calling Gmail, and never undo it without evidence or an explicit, recorded override.

### Send through a draft

This refines the earlier direct-send design. Holdfire creates a Gmail draft, then calls drafts.send. Gmail deletes a draft when it is sent and returns a new message ID. The draft ID therefore gives reconciliation a second clue beside the Sent folder.

This needs the gmail.compose scope, which is restricted, as gmail.readonly already is. Whether a consumed draft can never send twice is undocumented; test it, and do not depend on it.

### 1. Concurrent authorisation

- A worker claims a step with SELECT … FOR UPDATE SKIP LOCKED, sets a random lease token and increments the version.
- Authorisation locks the sequence row, then the step row, always in that order.
- The move to SENDING succeeds only if state, token, version and lease expiry all match.
- A partial unique index allows one attempt per step that is neither proven NOT_SENT nor overridden. It is a database rule about authorisation; after an override it says nothing about delivery.

### 3. Send outcomes

Anything not listed is UNKNOWN.

| Observed | Attempt result | Counters | Next |
|---|---|---|---|
| 200 with message ID | ACCEPTED | send_calls | SENT |
| Connection never established | NOT_SENT | send_calls, send_failures | Retry, or REVIEW at 3 |
| 401 | NOT_SENT | send_calls, send_failures | Refresh and retry; pause mailbox if refresh fails |
| 400 or other definite rejection | NOT_SENT | send_calls, send_failures | REVIEW |
| 403 rate limit or 429 | NOT_SENT | send_calls, rate_limit_hits | Block mailbox until retry time |
| 500, 502, 503, 504 | UNKNOWN | send_calls | Reconcile |
| Timeout, reset, unreadable 200, unexpected error | UNKNOWN | send_calls | Reconcile |
| Worker aborts before the send mark | NOT_SENT | none | Retry with backoff |
| Lease expires in CLAIMED | no attempt | lease_expiries | Reclaim, REVIEW at 5 |
| Lease expires in SENDING, no mark | NOT_SENT | lease_expiries | Retry, REVIEW at 5 |
| Lease expires in SENDING, mark present | UNKNOWN | lease_expiries | Reconcile |
| Mailbox read or draft call fails | no attempt | read_failures | WAIT with backoff |

Send mark. Immediately before drafts.send, a fenced transaction sets call_started_at and adds 1 to send_calls. It succeeds only while the step is SENDING with the same token, the lease is live and authorisation is under 10 seconds old. If it fails, or its commit is not confirmed, the worker does not call. So send_calls counts calls that may have happened, and an unmarked attempt is proven unsent.

Counter rules. send_failures, lease_expiries and read_failures reset on a human release; the last two also reset on a normal exit. send_calls and rate_limit_hits never reset. A stale worker’s report increments nothing. The reconciler counts a late NOT_SENT only if it belongs to the step’s newest attempt. A 429 on a read counts as read_failures.

Send mark and cancellation. Every transaction that locks both rows takes the sequence first, then the step. The mark locks both, requires an ACTIVE sequence, then applies its checks. Cancel and policy stops lock the sequence, then its steps in step order.

| Order | Effect |
|---|---|
| Cancel commits first | An unmarked attempt becomes NOT_SENT (CANCELLED), the step STOPPED. The mark fails and Gmail is not called |
| Mark commits first | The step stays SENDING. Cancel stops later steps and reports this one as may_already_be_sent; the call may still happen after that response |

may_already_be_sent lists every unsent step that has any attempt with a send mark and a result other than NOT_SENT, including overridden ones.

Google advises retrying 5xx errors with backoff. For send, Holdfire deliberately does not. Treating 401, 403 and 429 as not sent is an assumption to check. Turn off automatic retries in the client library.

### 4. Crash after Gmail accepts

The step is left in SENDING with a send mark. A reaper moves it to UNKNOWN when the lease expires. The reconciler then applies this table.

| Evidence | Result |
|---|---|
| Any ACCEPTED report, or a sent message carrying one of the step’s draft keys | SENT |
| NOT_SENT report on the newest attempt, no sent message | Retry if retryable, else REVIEW |
| Neither, draft exists, under 15 minutes old | Stay UNKNOWN |
| Neither, after 15 minutes, draft exists or gone | REVIEW; not proof either way |
| Mailbox unreadable | Stay UNKNOWN; REVIEW after 24 hours |

Positive evidence beats a NOT_SENT report. REVIEW steps with an unresolved attempt are rechecked hourly for 7 days, and stored reports are applied at any time.

If Gmail strips the custom header, match on thread, recipient, time and normalised body hash. Only a single unambiguous match counts.

### 5. Stale workers

Every state update includes WHERE state, lease token and version match. Zero rows updated means the worker stops and logs stale_write_rejected.

A late worker may still know the truth. It writes one report to its own attempt row and nothing else:

```
UPDATE attempts
   SET reported_outcome = :outcome, reported_message_id = :message_id,
       reported_error_class = :error, reported_at = :now
 WHERE id = :attempt_id AND lease_token = :my_token AND reported_at IS NULL;
```

The reconciler locks the sequence, then the step, and applies the report with a state and version check. A 200 with a message ID needs no confirming read. A report sets the result of its own attempt only; what happens to the step depends on whether a newer attempt exists.

| Report | Effect on the step |
|---|---|
| Late NOT_SENT, a newer attempt exists | None. No reset, reschedule or counter change |
| Late NOT_SENT, newest attempt, UNKNOWN | SCHEDULED if retryable, else REVIEW |
| Late NOT_SENT, newest attempt, REVIEW | Stays REVIEW; confirm_not_sent works if all attempts are proven unsent |
| Late ACCEPTED, step not yet SENT, in any state | SENT at once; no further send of this step |
| Late ACCEPTED, step SENT with a different message | duplicate_detected; stop the sequence |

When late success meets a newer attempt:

- Newer attempt unmarked: set it NOT_SENT (SUPERSEDED). Its mark now fails.
- Newer attempt marked: it cannot be recalled. Record a possible duplicate and stop the sequence, so the next follow-up does not go. Its own result is recorded when it reports.
- STOPPED step: it becomes SENT because that is what happened. The sequence stays STOPPED.

If an ACCEPTED report ever hits an attempt already classed NOT_SENT, keep the attempt row, mark the step SENT, stop the sequence and record classification_violation.

Applying a report increments the version, so a person acting on an old view gets 409.

The send mark also enforces a 10-second deadline. A process paused between the mark and the call can still send late.

### 6. Reply during the send

- Order the work so little happens after the final read: draft first, read, authorise, send.
- After acceptance, read the thread and search the sender again.
- An inbound message timed after the final read but before the sent message is a crossed reply.
- Record it, stop the sequence and alert the student. It cannot be undone.
- Check once more a few minutes later, because search results may lag.

### 7. Idempotency

| Layer | Key | Behaviour |
|---|---|---|
| API request | (mailbox, Idempotency-Key) plus request hash | Same body: replay stored response. Different body: 422. Still running: 409 |
| Business | (mailbox, thread) | One sequence per thread, even with a new key |
| Step | (sequence, step number) | One row per follow-up |
| Attempt | (step, attempt number); database only | Correlates worker reports; Gmail never sees it |

Store the request key and the new sequence in one transaction. Keep keys for at least 24 hours.

Drafts and correlation. The mail header identifies a draft, not an attempt: X-Holdfire-Draft carries a random draft_key, fixed for the life of that draft.

- Save draft_key on the step before calling create_draft. After a crash, search by that key before creating another.
- A new attempt gets a new attempt ID. It copies draft_key and reuses the draft if it still exists with the same content.
- A replacement draft gets a new key and is allowed only when every earlier attempt is proven NOT_SENT or overridden.
- A missing, deleted or replaced draft never changes an attempt’s result. After an ambiguous send the old attempt stays UNKNOWN, and without an override the step stays in REVIEW.
- Old attempts keep their keys, and every key is searched before each authorisation. A hit means SENT, never another send.
- A sent message is credited to one attempt only if that attempt reported its ID, or it is the only one on that key that could have sent.
- The cleaner never deletes a draft that has an unresolved attempt.

## A. State transitions

Only the transitions below exist. SENT is terminal. STOPPED is terminal except when proof shows the message was sent. WAIT is a return to SCHEDULED with a later due time.

| # | From → to | Trigger and guard |
|---|---|---|
| T1 | SCHEDULED → CLAIMED | Due, sequence active, mailbox not blocked |
| T2 | CLAIMED → SCHEDULED | Policy WAIT, or a read or draft failure |
| T3 | CLAIMED → STOPPED | Verdict STOP |
| T4 | CLAIMED → REVIEW | Verdict REVIEW, past deadline, or 5th consecutive expiry |
| T5 | CLAIMED → SENDING | Verdict SEND, sequence active, no sent evidence; insert attempt |
| T6 | SENDING → SENDING | Send mark: sequence active, call_started_at set, send_calls + 1 |
| T7 | CLAIMED → CLAIMED | Lease expired; another worker takes over |
| T8 | SENDING → SENT | ACCEPTED |
| T9 | SENDING → SCHEDULED | Retryable NOT_SENT, including abort or expiry with no mark |
| T10 | SENDING → REVIEW | Permanent NOT_SENT, 3 failures, or 5th expiry |
| T11 | SENDING → UNKNOWN | Ambiguous result, or marked lease expired |
| T12 | UNKNOWN → SENT | Proof of sending |
| T13 | UNKNOWN → SCHEDULED | Retryable NOT_SENT report on the newest attempt |
| T14 | UNKNOWN → REVIEW | Permanent NOT_SENT report, or no proof in time |
| T15 | SCHEDULED, CLAIMED, SENDING or REVIEW → SENT | Proof of sending, including late success from an older attempt |
| T16 | REVIEW → SENT | mark_sent by a person |
| T17 | SCHEDULED or CLAIMED → STOPPED | Cancel or sequence stop |
| T18 | SENDING → STOPPED | Cancel or stop wins before the send mark |
| T19 | REVIEW → STOPPED | stop by a person, or cancel |
| T20 | STOPPED → SENT | Proof of sending arrives afterwards |
| T21 | REVIEW → SCHEDULED | confirm_not_sent: every attempt proven NOT_SENT, or none exists |
| T22 | REVIEW → SCHEDULED | override_and_retry: duplicate risk accepted |
| T23 | REVIEW → SCHEDULED | dismiss one eligible observation; no blocking attempt |

A blocking attempt is one that is neither proven NOT_SENT nor overridden.

- All worker transitions are fenced by state, token and version. Reconciler and API transitions lock the rows and check state and version.
- If the sequence is not ACTIVE, any transition to SCHEDULED goes to STOPPED instead.
- UNKNOWN never goes to SENDING. It reaches SCHEDULED only with proof.
- Step 2 has no due time until step 1 is SENT.

## Policy: what stops a follow-up

The policy is a pure function, decide(snapshot, now), that applies every rule and takes the most restrictive verdict: STOP, then REVIEW, then WAIT, then SEND.

### 8. Message classes, in order of precedence

| Class | Evidence | Verdict |
|---|---|---|
| OWN | Outbound with a known draft key or message ID | Ignore |
| MANUAL_FOLLOW_UP | Other outbound to the recipient after the initial email | STOP |
| BOUNCE_PERMANENT | Delivery report with a failed action or 5.x.x status | STOP |
| BOUNCE_TRANSIENT | Delivery report with a delayed action or 4.x.x status | WAIT |
| AUTO_REPLY_DATED | Auto header plus a return date in a supported format | WAIT until the next day, then ignore |
| AUTO_REPLY_UNDATED | Auto header, or only a matching phrase | REVIEW |
| OPT_OUT | Human reply with an opt-out phrase | STOP and suppress the address |
| HUMAN_REPLY | From the recipient, or anyone else replying in the thread | STOP |
| COLLEAGUE | New thread from the same company domain | REVIEW |
| UNCLASSIFIED | Related but unreadable or unrecognised | REVIEW |

- The main auto header is Auto-Submitted with any value except “no”.
- A phrase alone never leads to an automatic send, because a person may write “I am on leave”.
- Public mail domains such as gmail.com never count as a company domain.
- A REVIEW caused by one message can be dismissed once; record that so it does not loop.
- Keep a minimum gap from the previous actual send.

### Lateness

base_due_at is the previous actual send plus the delay (never less than the minimum gap). Each WAIT observation stores a fixed wait_until taken from the message itself:

- Out-of-office with a date: 00:00 UTC on the day after the return date.
- Temporary delivery report: the report’s time plus 24 hours.

```
latest_wait   = max(wait_until) over the sequence's observations   -- NULL if none
policy_due_at = greatest(base_due_at, coalesce(latest_wait, base_due_at))
deadline_at   = policy_due_at + 48 hours
due_at        = greatest(policy_due_at, operational retry time)
```

With no wait observations, deadline_at is base_due_at + 48 hours. While base_due_at is NULL (step 2 waiting), all three due fields are NULL.

- Recompute from stored observations, never by adding to the old deadline. Reading the same auto-reply twice changes nothing.
- A later return date extends both values. An earlier one does not shorten them, and an expired one still counts.
- Backoff, rate limits and outages change due_at only.
- now > deadline_at means REVIEW. Apply new observations first, then check.
- If policy_due_at is more than 30 days after base_due_at, REVIEW.
- A human release sets base_due_at to now. This is an explicit, logged extension.

### What a release dismisses

- confirm_not_sent and override_and_retry dismiss nothing.
- dismiss names one observation_id, of class AUTO_REPLY_UNDATED, COLLEAGUE or UNCLASSIFIED.
- HUMAN_REPLY, OPT_OUT, MANUAL_FOLLOW_UP and BOUNCE_PERMANENT cannot be dismissed. WAIT observations cannot either.
- A stored stopping observation still means STOP, even if a later read no longer returns the message. Every release re-runs the policy over stored and fresh evidence.

### 9. Gmail unavailable

| Condition | Behaviour |
|---|---|
| Read fails before authorisation | WAIT, exponential backoff with jitter, capped at 1 hour |
| Rate limit with retry time | Block that mailbox until then |
| Token revoked | Mailbox needs sign-in; claim nothing for it |
| Draft creation fails | WAIT; nothing was authorised |
| Send fails | Use the outcome table |
| Outage past 48 hours | REVIEW on recovery, never a burst of late sends |

A read that is partial or fails counts as no read. Holdfire never decides from cached mailbox data.

## B. Database schema

Seven tables are enough. All times are timestamptz, IDs are UUIDs, and states are text with CHECK constraints.

| Table | Columns | Constraints |
|---|---|---|
| mailboxes | id, email, api_token_hash, status (ACTIVE, NEEDS_AUTH), blocked_until, credentials_encrypted | unique email; unique api_token_hash |
| sequences | id, mailbox_id, recipient_email, thread_id, initial_message_id, initial_sent_at, status (ACTIVE, STOPPED, COMPLETED), version, stop_reason | foreign key mailbox; unique (mailbox_id, thread_id) |
| steps | id, sequence_id, step_no, delay, body, state, base_due_at, policy_due_at, due_at, deadline_at, version, lease_token, lease_owner, lease_expires_at, draft_key, draft_id, send_calls, send_failures, rate_limit_hits, lease_expiries, read_failures, next_reconcile_at, reason | unique (sequence_id, step_no); see checks below |
| attempts | id, step_id, attempt_no, override_of_attempt_id, lease_token, draft_key, draft_id, body_hash, authorised_at, call_started_at, result (NULL, ACCEPTED, NOT_SENT, UNKNOWN), gmail_message_id, error_class, finished_at, reported_outcome, reported_message_id, reported_error_class, reported_at, report_applied_at, overridden_at, overridden_by, override_note | unique (step_id, attempt_no); unique (step_id, id); foreign key (step_id, override_of_attempt_id) to attempts(step_id, id) |
| observations | id, mailbox_id, sequence_id, gmail_message_id, class, occurred_at, wait_until, evidence jsonb, dismissed_by, dismissed_at | unique (sequence_id, gmail_message_id); see checks below |
| events | id bigint identity, sequence_id, step_id, attempt_id, type, payload jsonb, actor, at | insert only, enforced by role permissions |
| idempotency_keys | mailbox_id, key, request_hash, response_status, response_body, created_at | primary key (mailbox_id, key) |

### Checks on steps

- state is one of the seven listed states.
- CLAIMED and SENDING require lease_token and lease_expires_at.
- SENDING requires draft_key and draft_id.
- step_no is 1 or 2. Counters are zero or more.
- base_due_at, policy_due_at and deadline_at are all NULL or all set; when set, deadline_at = policy_due_at + interval ‘48 hours’.
- On attempts: reported_message_id is present exactly when reported_outcome is ACCEPTED; the three override fields are all set or all null; override_of_attempt_id differs from id.
- After an override, every new attempt on the step points to the latest overridden one. The authorisation transaction enforces this, since a CHECK cannot read another row.
- On observations: wait_until is set exactly for AUTO_REPLY_DATED and BOUNCE_TRANSIENT; dismissal is allowed only for AUTO_REPLY_UNDATED, COLLEAGUE and UNCLASSIFIED.

A step carries duplicate risk while any overridden attempt is not proven NOT_SENT.

### Indexes

| Index | Definition | Serves |
|---|---|---|
| one_live_attempt | unique attempts(step_id) WHERE result IS DISTINCT FROM ‘NOT_SENT’ AND overridden_at IS NULL | The duplicate guard |
| one_active_recipient | unique sequences(mailbox_id, recipient_email) WHERE status = ‘ACTIVE’ | No parallel sequences to one person |
| steps_due | steps(due_at) WHERE state = ‘SCHEDULED’ | Claiming |
| steps_leased | steps(lease_expires_at) WHERE state IN (‘CLAIMED’,’SENDING’) | Recovery |
| steps_reconcile | steps(next_reconcile_at) WHERE state IN (‘UNKNOWN’,’REVIEW’) AND next_reconcile_at IS NOT NULL | Reconciliation |
| events_timeline | events(sequence_id, id) | Timeline and audit |

Add one more index, reports_unapplied: attempts(reported_at) WHERE reported_at IS NOT NULL AND report_applied_at IS NULL.

Use READ COMMITTED with explicit row locks. Never hold a transaction across a Gmail call. Store headers and classifications, not inbound bodies.

## C. API contracts

Four endpoints plus a health check, all authenticated by a bearer token that identifies one mailbox.

| Endpoint | Purpose | Responses |
|---|---|---|
| POST /v1/sequences | Register follow-ups; requires Idempotency-Key | 201, 400, 409, 422 |
| GET /v1/sequences/{id} | State, attempts and timeline | 200, 404 |
| POST /v1/sequences/{id}/cancel | Stop; safe to repeat | 200, 404 |
| POST /v1/steps/{id}/resolve | Resolve REVIEW | 200, 409, 422 |
| GET /healthz | Database and worker heartbeat | 200, 503 |

### Create

```
POST /v1/sequences
Idempotency-Key: 6f1c2a9e-create-001

{
  "recipient_email": "founder@example.test",
  "thread_id": "thr_18a",
  "initial_message_id": "msg_001",
  "steps": [
    {"step_no": 1, "delay_hours": 96, "body": "Following up on my note."},
    {"step_no": 2, "delay_hours": 72, "body": "One last note from me."}
  ]
}
```

Each delay counts from the previous actual send, giving day 4 and day 7. The server reads the initial message to confirm the thread, recipient and send time.

```
201 Created
{
  "id": "seq_01",
  "status": "ACTIVE",
  "steps": [
    {"id": "stp_1", "state": "SCHEDULED", "due_at": "2027-01-05T10:00:00Z"},
    {"id": "stp_2", "state": "SCHEDULED", "due_at": null}
  ]
}
```

### Read

```
200 OK
{
  "id": "seq_01",
  "status": "ACTIVE",
  "steps": [{"id": "stp_1", "state": "REVIEW", "reason": "outcome_unresolved", "version": 7}],
  "timeline": [
    {"type": "send_authorised", "at": "2027-01-05T10:00:02Z", "attempt_id": "att_1"},
    {"type": "outcome_unknown", "at": "2027-01-05T10:00:32Z", "attempt_id": "att_1"}
  ]
}
```

### Cancel

```
200 OK
{"status": "STOPPED", "stopped_steps": ["stp_2"], "may_already_be_sent": ["stp_1"]}
```

Repeating the call recomputes the same lists from current evidence.

### Resolve

```
POST /v1/steps/stp_1/resolve
{"action": "confirm_not_sent", "expected_version": 7}

POST /v1/steps/stp_1/resolve
{"action": "override_and_retry", "expected_version": 7,
 "accept_duplicate_risk": true, "note": "Not in Sent; I accept a possible duplicate"}

200 OK
{"state": "SCHEDULED", "version": 8, "overridden_attempts": ["att_1"]}
```

Actions are mark_sent, confirm_not_sent, override_and_retry, stop and dismiss (which requires observation_id; 422 for a class that cannot be dismissed).

- confirm_not_sent works only if the server already holds proof for every attempt. The caller cannot supply it. Otherwise 422 no_proof_of_non_delivery.
- override_and_retry needs an unresolved attempt, an active sequence, accept_duplicate_risk true, a note, and 15 minutes since the last send mark. It sets overridden_at, keeps the result UNKNOWN and writes an override_authorised event. All policy checks run again.
- The 15 minutes lets slow calls and search catch up. It proves nothing.
- A wrong expected_version returns 409.

### Errors

```
422 Unprocessable Entity
{"error": "idempotency_key_reused", "message": "This key was used with a different request."}
```

## D. Worker lifecycle and recovery

A worker uses four short transactions: claim, authorise, mark the call, record the result. Every Gmail call happens outside them. The diagram’s step 5 begins with the send mark; a definite NOT_SENT follows T9 or T10.



### Loops

| Loop | Every | Action |
|---|---|---|
| Sender | 5 s | Claim one due step and run the path above |
| Reaper | 30 s | Expired SENDING: no send mark, retry; marked, UNKNOWN |
| Reconciler | 30 s | Apply stored reports; check UNKNOWN and REVIEW evidence |
| Draft cleaner | 1 h | Delete drafts of STOPPED or SENT steps with no unresolved attempt |

Lease length is 120 seconds. Each Gmail call times out after 30. There is no heartbeat: an expired CLAIMED step is safe to reclaim. All loops are safe to run in several processes.

### Crash points

| Worker dies | State left | Recovery |
|---|---|---|
| After claim | CLAIMED | Reclaim |
| After draft creation, before saving its ID | CLAIMED, draft_key saved | Reclaim; find the draft by key |
| After mailbox read | CLAIMED | Reclaim and read again |
| After authorising, before the send mark | SENDING, unmarked | Proven unsent; retry |
| After the mark, before or during the call | SENDING, marked | UNKNOWN, then proof or REVIEW |
| After acceptance, before recording | SENDING, marked | UNKNOWN, key found, SENT |

## E. Gmail adapter and observability

All mailbox side effects pass through one interface with two implementations, real and fake.

| Method | Input | Returns |
|---|---|---|
| get_thread | mailbox, thread_id | Messages with headers, labels, time and text |
| search_messages | mailbox, from address or domain, after | Message references, all pages |
| get_message | mailbox, message_id | One message |
| create_draft | mailbox, thread_id, message | draft_id |
| get_draft | mailbox, draft_id | EXISTS or MISSING |
| find_drafts | mailbox, draft_key | draft_ids |
| send_draft | mailbox, draft_id, timeout | ACCEPTED(message_id, thread_id), NOT_SENT(reason, retry_at) or UNKNOWN(reason) |
| delete_draft | mailbox, draft_id | Done, also when already missing |

- Reads raise only MailboxUnavailable(retry_at), AuthRevoked or NotFound.
- send_draft never raises and never retries internally. Unexpected exceptions become UNKNOWN.
- A follow-up sets the thread ID, reply headers and a matching subject, as Gmail threading requires.
- The policy never sees Gmail objects, only the normalised snapshot.

### Observability

State changes and their event rows commit in the same transaction. JSON logs carry sequence_id, step_id, attempt_id and worker_id.

Events: step_claimed, decision_made, send_authorised, send_accepted, send_not_sent, outcome_unknown, reconciled, review_required, stale_write_rejected, crossed_reply, sequence_stopped, manual_resolution, call_started, late_report_stored, late_report_applied, override_authorised, duplicate_detected.

decision_made stores the verdict, matched rules, message IDs, policy version and the time used. That is enough to replay the decision.

Report from SQL: steps by state, age of the oldest due and UNKNOWN steps, REVIEW reasons, attempt outcomes and time from final read to acceptance. No metrics server is needed.

## F. Deterministic testing and failure matrix

Tests control time, mailbox behaviour and interleaving, and never use sleep.

- Clock: injected everywhere, including every SQL time comparison.
- Fake Gmail: scripted outcomes, its own message IDs, optional header stripping, search lag and late acceptance.
- Crash points: named hooks raise a simulated kill, then a fresh worker starts.
- Interleaving: barriers pause workers at chosen lines, with separate real PostgreSQL connections.
- Properties: Hypothesis generates event sequences. Accepted messages per step never exceed 1 plus the number of overrides, given that the NOT_SENT classification is correct in the fake.

“Sends” counts messages the fake Gmail accepted.

| # | Injected condition | Expected result | Sends |
|---|---|---|---|
| 1 | No replies, step due | SENT | 1 |
| 2 | Human reply in thread | STOPPED | 0 |
| 3 | Reply from recipient in a new thread | STOPPED | 0 |
| 4 | Colleague writes in a new thread | REVIEW | 0 |
| 5 | Permanent bounce | STOPPED | 0 |
| 6 | Temporary delay report | SCHEDULED, later | 0 |
| 7 | Auto-reply with return date | SCHEDULED after date | 0 |
| 8 | Same auto-reply, date passed | SENT | 1 |
| 9 | Auto-reply without date | REVIEW | 0 |
| 10 | Human writes an out-of-office phrase | REVIEW | 0 |
| 11 | Student followed up by hand | STOPPED | 0 |
| 12 | Opt-out reply | STOPPED, address suppressed | 0 |
| 13 | Two workers claim one step | One claim | 1 |
| 14 | Two processes force authorisation | Index rejects one | 1 |
| 15 | Lease expires before authorisation | Old worker rejected | 1 |
| 16 | Old worker reports late success | Fact kept; reconciler sets SENT | 1 |
| 17 | Worker pauses past send deadline | Abort before call, retry; send_calls 1 | 1 |
| 18 | Crash after claim | Reclaimed, SENT | 1 |
| 19 | Crash after draft creation | SENT, orphan cleaned | 1 |
| 20 | Crash after authorising, before send mark | Retried, SENT | 1 |
| 21 | Crash after Gmail accepts | SENT by reconciliation | 1 |
| 22 | Timeout after acceptance | UNKNOWN, then SENT | 1 |
| 23 | 500 with no acceptance | REVIEW | 0 |
| 24 | Accepted, header stripped, one match | SENT | 1 |
| 25 | Draft missing, no sent message | REVIEW | 0 |
| 26 | Connection refused once | Retry, SENT | 1 |
| 27 | 429 with retry time | Mailbox blocked, then SENT | 1 |
| 28 | Token revoked | Mailbox needs sign-in | 0 |
| 29 | Read fails on page two of search | SCHEDULED, no decision to send | 0 |
| 30 | Gmail down for three days | REVIEW on recovery | 0 |
| 31 | Reply arrives after final read | SENT, crossed_reply, sequence stopped | 1 |
| 32 | Cancel races authorisation, cancel wins | STOPPED | 0 |
| 33 | Cancel arrives during send | Later step stopped, warning returned | 1 |
| 34 | Same API key and body twice | Same response, one sequence | 0 |
| 35 | Same API key, different body | 422 | 0 |
| 36 | override_and_retry before 15 minutes | 422 | 0 |

### Added cases

| # | Injected condition | Expected result | Sends |
|---|---|---|---|
| 37 | Late success arrives after REVIEW | SENT, step 2 scheduled | 1 |
| 38 | Late success applied, then override with old version | 409 | 1 |
| 39 | Override committed, late success before new authorisation | SENT | 1 |
| 40 | Override; old call delivers after the new one | SENT, duplicate_detected, sequence stopped | 2 |
| 41 | Ambiguous, never accepted, override | SENT; attempt 1 stays UNKNOWN, overridden | 1 |
| 42 | Ambiguous, accepted, visible at read after override | SENT without sending again | 1 |
| 43 | Accepted, never reported, hidden from search, override | SENT; duplicate may go undetected | 2 |
| 44 | confirm_not_sent on an unresolved attempt | 422 | 0 |
| 45a | Late NOT_SENT after REVIEW | Attempt NOT_SENT; step stays REVIEW | 0 |
| 45b | Then confirm_not_sent, all attempts proven unsent | SCHEDULED | 0 |
| 45c | Then a later attempt is accepted | SENT | 1 |
| 46a | Retryable late NOT_SENT, newest attempt, UNKNOWN | Attempt NOT_SENT; SCHEDULED | 0 |
| 46b | Then a later attempt is accepted | SENT | 1 |
| 47 | Crash after send mark, before call | REVIEW | 0 |
| 48 | Reaper wins the race against the send mark | Mark rejected; a later attempt is accepted | 1 |
| 49 | Out-of-office to D1, later one to D2 | Deadline is D2 + 1 day + 48 h; SENT | 1 |
| 50 | Same out-of-office read on many wakeups | Deadline unchanged | 0 |
| 51 | Earlier return date arrives after a later one | Deadline unchanged | 0 |
| 52 | Out-of-office, then a 3-day outage after policy_due_at | REVIEW | 0 |
| 53 | Repeated 429 past deadline | REVIEW; send_failures 0 | 0 |
| 54 | Out-of-office waits beyond 30 days | REVIEW | 0 |
| 55 | Retry reuses draft: two attempts, one key | SENT | 1 |
| 56 | Draft deleted after ambiguous send, then override | New key; attempt 1 stays UNKNOWN; SENT | 1 |
| 57 | Three definite connection failures | REVIEW; send_calls 3, send_failures 3 | 0 |
| 58 | Cancel after mark, call then returns 429 | STOPPED | 0 |
| 59 | Cancel commits before the send mark | Mark fails, no call, STOPPED, not listed as maybe sent | 0 |
| 60 | Mark commits before cancel; accepted | Listed as may_already_be_sent; SENT, step 2 stopped | 1 |
| 61 | Late success, newer attempt unmarked | SENT; newer SUPERSEDED, no call | 1 |
| 62 | Late success, newer attempt marked and accepted | SENT, duplicate_detected, sequence stopped | 2 |
| 63 | Late NOT_SENT on old, newer UNKNOWN | Old NOT_SENT; step and counters unchanged | 0 |
| 64 | Draft missing after ambiguous send, no override | REVIEW, attempt UNKNOWN, no replacement | 0 |
| 65 | No wait observations | deadline_at = base_due_at + 48 h | 0 |
| 66 | Override with a stored HUMAN_REPLY | STOPPED | 0 |
| 67 | dismiss on a stopping observation | 422 | 0 |
| 68 | Late success after STOPPED | SENT; sequence stays STOPPED | 1 |

Run the earlier two baseline senders against the scenarios they can express. State that the list is your own, so passing it is not a real-world failure rate.

## G. Project structure

The policy and state rules import nothing from the database or Gmail.

```
holdfire/
  pyproject.toml
  docker-compose.yml
  Makefile                 # test, eval, demo
  README.md
  docs/
    spec.md
    gmail-findings.md      # day 0 results
  migrations/
  src/holdfire/
    domain/                # states, transitions, clock
    policy/                # classify, decide
    store/                 # SQL, one function per transition
    gmail/                 # port, fake, real, mime
    worker/                # sender, reaper, reconciler, cleaner
    api/                   # routes, auth, idempotency
    observability/         # events, logging
    cli.py
  tests/
    unit/
    integration/           # real PostgreSQL
    scenarios/             # one file per matrix row
    fixtures/              # synthetic or scrubbed mail
  eval/
    baselines.py
    run.py
```

## H. Day-by-day plan

The six build days are tight; a day slipping is likely, so cut in the order below.

| Day | Build | Exit criterion |
|---|---|---|
| 0 | Gmail experiments | Findings written; protocol confirmed or changed |
| 1 | Domain, policy, classification | Rows 1–12 pass in memory |
| 2 | Schema, claiming, authorisation, fencing | Rows 13–16, 32, 48 and 59–60 pass on PostgreSQL |
| 3 | Fake Gmail, worker, reaper, reconciler | Rows 17–31, 33, 37, 39–40, 42–43, 46–47, 49–55, 57–58, 61–65 and 68 pass |
| 4 | Real adapter | Live send, reply, bounce and auto-reply work |
| 5 | API, idempotency, evaluation command | Rows 34–36, 38, 41, 44–45, 56 and 66–67 pass; results table generated |
| 6 | Timeline view, README, video | Clean clone runs with one command |

### Day 0 questions

- Does a custom header survive drafts.send?
- Does the draft disappear, and what does a second send return?
- Does the follow-up thread correctly in the recipient’s mailbox?
- Which headers do real auto-replies and bounces carry?
- How soon do sent and received messages appear in reads and search?
- How long do your test tokens last in OAuth testing mode?

Use only your own two accounts.

### Cut order

- Timeline page: keep the CLI.
- Opt-out suppression list: still STOP.
- Second baseline.
- Draft cleaner: document orphans.

Do not cut fencing, reconciliation, the crash tests or the live adapter.
