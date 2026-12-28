# Deviations from and readings of the specification

## Additions to the schema

| Addition | Why |
|---|---|
| `steps.sent_at`, `steps.sent_message_id` | Step 2 counts from the previous actual send, and duplicate detection needs to know which message is "the" one |
| `worker_heartbeats` table | `/healthz` requires a worker heartbeat and the seven tables have nowhere to put it |
| Index `steps_crosscheck` | Finds sent steps due for the delayed crossed-reply check |
| `schema_migrations` table | Migration bookkeeping |

## Places the specification was silent or ambiguous

| Topic | What was built | Reason |
|---|---|---|
| Row 36, override before 15 minutes | The 15-minute check runs before the "is it in REVIEW" check, so an UNKNOWN step answers 422 `too_soon` | In normal flow a step only reaches REVIEW after 15 minutes, so the row is otherwise unreachable |
| `stop` by a person | Stops the whole sequence | Step 2 can only ever follow a SENT step 1; leaving it ACTIVE would strand it and block the recipient |
| Opt-out phrase inside an out-of-office style sentence, no auto header | OPT_OUT, not AUTO_REPLY_UNDATED | The most restrictive reading; the other can be dismissed and then send |
| Extra auto headers | `X-Autoreply`, `X-Autorespond`, `Precedence: auto_reply` also count | The specification calls Auto-Submitted the "main" header |
| Which inbound mail counts as a crossed reply | Human reply, opt-out, colleague, unclassified, undated auto-reply, manual follow-up; not dated auto-replies or bounces | The latter are not a person objecting |
| "Timed after the final read" | Any qualifying message the final read did not return and that is timed before ours | Also catches replies delayed by search lag |
| Late report about an old attempt while a newer worker holds the step | Attempt updated; step version **not** bumped | Bumping would fence out the newer worker and stall the step. Versions still bump for every state a person can act on |
| Running idempotent request (409) | Session advisory lock held during the request, key and sequence committed together | Gives 409 without holding a transaction across the Gmail read |
| 404 from `drafts.send` | UNKNOWN | The draft may have been consumed by an earlier call |
| Failure before the send POST (draft fetch, token) | NOT_SENT | The POST was never made |
| Recipient allow-list | The real adapter refuses to draft or send to any address not listed; empty refuses all | Safety rule for test accounts. Remove only deliberately |
| Fetch of the draft inside `send_draft` | One extra read between the mark and the POST | Needed for the allow-list; it widens the mark-to-call window by one request |
| Opt-out suppression | No separate list or table: a recipient with a recorded opt-out observation is refused at sequence creation | Gives the block without adding to the schema |
| A STOPPED step with an unresolved attempt | Corrected only by a late worker report; the mailbox is not searched for it | Reconciliation covers UNKNOWN and REVIEW |
| Follow-up whose custom header was stripped and is not yet credited | May be read as a manual follow-up and STOP the sequence | Errs toward not sending |
| First deadline already past when the sequence is registered | REVIEW | No surprise late send |
| Idempotency keys | Only successful (201) responses are stored; kept indefinitely | A failed request can be retried with the same key |
| Timeline page and video | Not built | The specification's cut order; `holdfire status` prints the timeline |
