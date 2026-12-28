# Architecture

One rule: **commit the intention to send before calling Gmail, and never undo it without evidence or an
explicit, recorded override.** The full specification is in [spec.md](spec.md).

## Layers

```
policy/  domain/        pure: classification, verdicts, deadlines, transition table (no DB, no Gmail)
store/                  SQL; one method = one transaction
gmail/                  port, fake adapter, real REST adapter, MIME, OAuth
worker/                 sender, reaper, reconciler, draft cleaner (orchestration; calls Gmail)
api/  cli.py            FastAPI and command line
```

## A send

```
 tx1  claim            SCHEDULED -> CLAIMED      FOR UPDATE SKIP LOCKED, lease token, version+1
 tx   save draft key
      (gmail)          create or reuse the draft
      (gmail)          complete mailbox read
 tx2  authorise        CLAIMED -> SENDING        sequence lock, then step; decide(); insert attempt
 tx3  send mark        SENDING -> SENDING        fenced; authorisation under 10 s old; send_calls+1
      (gmail)          drafts.send               once, no retry
 tx4  record           SENDING -> SENT | SCHEDULED | REVIEW | UNKNOWN
      (gmail)          crossed-reply read
```

No transaction is open during any `(gmail)` line (tested).

## What protects what

| Protection | Mechanism |
|---|---|
| One claimant | `FOR UPDATE SKIP LOCKED` |
| Stale workers | state + lease token + version on every worker write |
| One authorised attempt | partial unique index `one_live_attempt` |
| No lock-order deadlock | every writer that needs both locks takes sequence, then steps in order |
| Crash before the call | unmarked attempt = proven unsent |
| Crash after the call | marked attempt = UNKNOWN; only evidence or an override moves it |
| Honest history | events commit with the state change; the app role cannot UPDATE or DELETE them |

## States

SCHEDULED, CLAIMED, SENDING, SENT, UNKNOWN, STOPPED, REVIEW. Transitions T1 to T23 are in
`domain/states.py` and every state write goes through `store/core.move`, which checks them.

## Recovery

- **Reaper**: expired SENDING. No mark: retry. Mark: UNKNOWN.
- **Reconciler**: applies late reports, searches for our draft keys (UNKNOWN, REVIEW), checks crossed replies.
- **Cleaner**: deletes drafts of finished steps that have no unresolved attempt.
