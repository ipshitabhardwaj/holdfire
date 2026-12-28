# Gmail findings report

**Status: partly verified.** One `verify-gmail` run on 2026-12-29 between two personal test accounts
(raw answers in [gmail-findings-run.md](gmail-findings-run.md)). Both sends were accepted. Threading at the
recipient, auto-replies, bounces, token expiry and error statuses are still unverified.

**Reply detection:** `verify-reply` runs on 2026-12-29. In each, Holdfire classified the recipient's message
`HUMAN_REPLY`, stopped the sequence (`human_reply`) and made no follow-up send call. This covered an ordinary reply
and, in one run, a new email with a different subject written with Compose (as reported by the person running it;
the output does not record which conversation it arrived in). Runs used a one-second minimum gap in a temporary
database. Not covered: a reply from another address, or one that arrives while the follow-up is being sent.

## Day-0 questions

| # | Question | What the code assumes | Verified? | What happens if the assumption is wrong |
|---|---|---|---|---|
| 1 | Does `X-Holdfire-Draft` survive `drafts.send`? | Yes | Yes, in one run | Falls back to thread + recipient + time + body hash; only a single match counts, otherwise REVIEW. A later follow-up may see the unmatched message as a manual follow-up and STOP |
| 2 | Does the draft disappear, and what does a second send return? | It disappears; a second send fails | Yes, in one run: draft gone, second send returned 404 | No guarantee depends on it. A 404 on send is treated as UNKNOWN |
| 3 | Does the follow-up thread correctly for the recipient? | Yes, with threadId, In-Reply-To, References and a matching subject | No | Cosmetic for safety, important for the product. Check by eye |
| 4 | Which headers do real auto-replies and bounces carry? | `Auto-Submitted`; `multipart/report` with Action and Status | No | An unmarked auto-reply reads as a human reply (STOP) or, with an out-of-office phrase, REVIEW. It never causes a send |
| 5 | How soon do messages appear in reads and search? | Possibly delayed | Seen in search 3.0 s and in the thread 4.3 s after the send began (one run) | Longer lag makes more REVIEWs and can make the crossed-reply check miss |
| 6 | How long do test tokens last in OAuth testing mode? | They expire (Google documents 7 days for apps in testing) | No | Mailbox goes to NEEDS_AUTH; run `holdfire auth` again |

Also unverified: that 401, 403 and 429 from `drafts.send` mean nothing was sent. If any of them can follow an
accepted send, a retry could duplicate. This is the assumption to test first.

## How to run it (your own two accounts only)

1. In Google Cloud Console: create a project, enable the **Gmail API**, configure the OAuth consent screen as
   *External / Testing*, add your sending test account as a test user.
2. Create an OAuth client of type **Desktop app** and download the JSON. Keep it out of git.
3. Then:

```bash
export HOLDFIRE_GMAIL=real
export HOLDFIRE_SECRET_KEY=$(holdfire keygen)          # keep this; it decrypts the stored token
export HOLDFIRE_ALLOWED_RECIPIENTS=your-second-account@gmail.com
holdfire migrate
holdfire auth --client-secrets /path/to/client_secret.json
holdfire verify-gmail --mailbox your-first-account@gmail.com --recipient your-second-account@gmail.com
```

In PowerShell use `$env:HOLDFIRE_GMAIL="real"` and so on in place of `export`; set `HOLDFIRE_SECRET_KEY` to the
output of `holdfire keygen`.

`verify-gmail` sends two short test messages and writes `docs/gmail-findings-run.md` (answers only, no content).

## Still manual

- Open the second account and check the two messages sit in one thread (question 3).
- Turn on the vacation responder there, send again, and inspect the headers of the auto-reply (question 4).
- Send to a non-existent address on a domain you control, or an invalid Gmail address after adding it to the
  allow-list, to see a real bounce (question 4).
- Note when the token stops working (question 6).
