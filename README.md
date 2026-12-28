# Holdfire

Sends follow-ups to an email you already sent, and holds fire when it should not: a reply (anywhere), an
out-of-office, a bounce, a manual follow-up, or an unknown send outcome.

## See it

**Something goes wrong while sending.** How many copies does the recipient get? (Simulation: fake mailbox and
simulated clock. The "simple sender" is a small retrying program written for this comparison.)

![Break it page: the simple sender delivers 2 copies, Holdfire 1](docs/images/break-it.gif)

**The recipient has already answered**, so the follow-up is held. (Screenshot taken with a mock mailbox and example
addresses.)

<img src="docs/images/held.png" alt="Demo page showing Follow-up held" width="480">

## What it guarantees

**It does not deliver exactly once.** Until a person overrides, the database authorises at most one
possibly-delivered attempt per follow-up. After an override, the old and new attempts can both arrive.

**Partly verified against real Gmail.** One run confirmed sending, that the draft header survives, and that a
second send of the same draft returns 404. `verify-reply` runs held the follow-up after a real reply and after a new email from the recipient. Auto-replies, bounces and error statuses have only
been tested with a fake mailbox. See [docs/gmail-findings.md](docs/gmail-findings.md).

## Quick start (fake mailbox)

Needs Python 3.11+ and PostgreSQL 16 (Docker Compose provides it). The tests pass on Linux and on Windows
(Python 3.13, Command Prompt). The Docker Compose stack has been run on Windows. On Windows without `make`, use
the commands further below.

```bash
python3 -m venv .venv && source .venv/bin/activate
make setup          # pip install -e ".[test]"
make db             # PostgreSQL in Docker on 127.0.0.1:5432
make migrate
make test           # all tests, real PostgreSQL
make demo           # reply, ambiguous send, crash, competing workers, cancel race, override
make eval           # Holdfire against two baseline senders
```

Demos, tests and evaluation create throwaway databases and drop them.

Windows PowerShell, without `make`:

```powershell
py -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -e ".[test]"
docker compose up -d --wait db
$env:HOLDFIRE_DATABASE_URL="postgresql://holdfire_app:holdfire_app@127.0.0.1:5432/holdfire"
$env:HOLDFIRE_OWNER_DATABASE_URL="postgresql://postgres:postgres@127.0.0.1:5432/holdfire"
$env:HOLDFIRE_TEST_DATABASE_URL="postgresql://postgres:postgres@127.0.0.1:5432/postgres"
python -m holdfire.cli migrate
python -m pytest
python -m holdfire.cli demo
python eval/run.py
```

## Run the service

```bash
make up                                                  # db, migrate, api on :8000, worker
docker compose exec api holdfire add-fake-mailbox me@fake.test
```

Without Docker: `holdfire migrate && holdfire serve --with-worker`, and `holdfire add-fake-mailbox me@fake.test`
in a second terminal. With the fake mailbox the API also exposes `/_fake/*` (unauthenticated, local only):

```bash
TOKEN=...   # printed by add-fake-mailbox
curl -s -X POST localhost:8000/_fake/initial -H 'content-type: application/json' \
     -d '{"recipient":"founder@startup.example","age_hours":25}'
curl -s -X POST localhost:8000/v1/sequences -H "authorization: Bearer $TOKEN" \
     -H 'idempotency-key: k1' -H 'content-type: application/json' -d '{
  "recipient_email":"founder@startup.example","thread_id":"<thread_id>","initial_message_id":"<id>",
  "steps":[{"step_no":1,"delay_hours":24,"body":"Following up."}]}'
curl -s localhost:8000/v1/sequences/<id> -H "authorization: Bearer $TOKEN"
```

`age_hours` backdates the fake initial email so the follow-up is due now (the minimum gap is 24 hours);
the worker sends it within a few seconds.

## API

| Endpoint | Purpose |
|---|---|
| `POST /v1/sequences` | Register 1 or 2 follow-ups. Needs `Idempotency-Key` |
| `GET /v1/sequences/{id}` | States, attempts, observations, timeline |
| `POST /v1/sequences/{id}/cancel` | Stop. Read `may_already_be_sent` |
| `POST /v1/steps/{id}/resolve` | `mark_sent`, `confirm_not_sent`, `override_and_retry`, `stop`, `dismiss` |
| `GET /healthz` | Database and worker heartbeat (no auth) |

Errors: `{"error": "<code>", "message": "..."}`.

## Real Gmail

Only between your own test accounts. Follow [docs/gmail-findings.md](docs/gmail-findings.md). Settings:
`HOLDFIRE_GMAIL=real`, `HOLDFIRE_SECRET_KEY`, `HOLDFIRE_ALLOWED_RECIPIENTS`.

Check that a real reply holds the follow-up (after `holdfire auth`, with PostgreSQL running):

```
holdfire verify-reply --mailbox <sender> --recipient <other test account>
```

It emails the recipient, waits for you to reply and press Enter, then runs the worker once. It uses a
throwaway database and shortens the 24-hour minimum gap to one second. Press Enter without replying to see
the follow-up go out instead.

## Web demo

The live reply check as a web page: two buttons and plain-English results. On Windows, save your settings once
(outside the repository), then double-click `start-demo.bat`:

```bat
(echo set "HOLDFIRE_SECRET_KEY=%HOLDFIRE_SECRET_KEY%"& echo set "HOLDFIRE_ALLOWED_RECIPIENTS=<other test account>"& echo set "HOLDFIRE_DEMO_MAILBOX=<sender>") > "%USERPROFILE%\.holdfire-env.bat"
```

It needs Docker Desktop running and a connected mailbox (`holdfire auth`). Elsewhere, run `holdfire web-demo`.
It sends real email and listens on 127.0.0.1 only.

The page links to **Break it** (`/lab`): a simple retrying sender and Holdfire go through a lost response, a crash
and two workers at once, and the page counts the copies received. It is a simulation with a fake mailbox.

## What depends on you

Reading REVIEW; marking sent truthfully; thinking before override or dismiss; cancelling after contact on
another channel or account; leaving Holdfire's drafts alone.

## Known limitations

- Gmail has no idempotent or conditional send: a reply can cross a send; an override can duplicate.
- A duplicate that lands after the 5-minute check is only noticed if a later step of the sequence reads the mailbox.
- Phrase lists and date formats are English only and narrow. Unrecognised cases tend to REVIEW or STOP.
- A reply from a new address at a public domain (for example the founder's personal Gmail) is invisible.
- Reading uses one request per message; fine for a personal mailbox, slow for a busy correspondent.
- `find_drafts` scans all drafts.
- One process-local token cache; no multi-tenant hardening, TLS, rate limiting or token rotation for the API.
- Credentials are encrypted with a key from the environment; protect that key.

## Layout and documents

[Architecture](docs/architecture.md) · [Specification](docs/spec.md) · [Deviations](docs/deviations.md) ·
[Gmail findings](docs/gmail-findings.md)
