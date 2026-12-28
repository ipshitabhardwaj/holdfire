-- Holdfire schema (specification section B). Run as the database owner.
-- Additions beyond the specification are marked ADDED; see docs/deviations.md.

CREATE TABLE mailboxes (
    id                    uuid PRIMARY KEY,
    email                 text NOT NULL UNIQUE,
    api_token_hash        text NOT NULL UNIQUE,
    status                text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','NEEDS_AUTH')),
    blocked_until         timestamptz,
    credentials_encrypted bytea
);

CREATE TABLE sequences (
    id                 uuid PRIMARY KEY,
    mailbox_id         uuid NOT NULL REFERENCES mailboxes(id),
    recipient_email    text NOT NULL,
    thread_id          text NOT NULL,
    initial_message_id text NOT NULL,
    initial_sent_at    timestamptz NOT NULL,
    status             text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','STOPPED','COMPLETED')),
    version            integer NOT NULL DEFAULT 1,
    stop_reason        text,
    UNIQUE (mailbox_id, thread_id)
);

CREATE TABLE steps (
    id               uuid PRIMARY KEY,
    sequence_id      uuid NOT NULL REFERENCES sequences(id),
    step_no          integer NOT NULL CHECK (step_no IN (1,2)),
    delay            interval NOT NULL CHECK (delay >= interval '0'),
    body             text NOT NULL,
    state            text NOT NULL CHECK (state IN
                       ('SCHEDULED','CLAIMED','SENDING','SENT','UNKNOWN','STOPPED','REVIEW')),
    base_due_at      timestamptz,
    policy_due_at    timestamptz,
    due_at           timestamptz,
    deadline_at      timestamptz,
    version          integer NOT NULL DEFAULT 1,
    lease_token      uuid,
    lease_owner      text,
    lease_expires_at timestamptz,
    draft_key        text,
    draft_id         text,
    send_calls       integer NOT NULL DEFAULT 0 CHECK (send_calls >= 0),
    send_failures    integer NOT NULL DEFAULT 0 CHECK (send_failures >= 0),
    rate_limit_hits  integer NOT NULL DEFAULT 0 CHECK (rate_limit_hits >= 0),
    lease_expiries   integer NOT NULL DEFAULT 0 CHECK (lease_expiries >= 0),
    read_failures    integer NOT NULL DEFAULT 0 CHECK (read_failures >= 0),
    next_reconcile_at timestamptz,
    reason           text,
    sent_at          timestamptz,   -- ADDED: needed to schedule step 2 from the actual send
    sent_message_id  text,          -- ADDED: identifies the delivered message for duplicate detection
    UNIQUE (sequence_id, step_no),
    CHECK (state NOT IN ('CLAIMED','SENDING') OR (lease_token IS NOT NULL AND lease_expires_at IS NOT NULL)),
    CHECK (state <> 'SENDING' OR (draft_key IS NOT NULL AND draft_id IS NOT NULL)),
    CHECK ((base_due_at IS NULL AND policy_due_at IS NULL AND deadline_at IS NULL)
        OR (base_due_at IS NOT NULL AND policy_due_at IS NOT NULL AND deadline_at IS NOT NULL
            AND deadline_at = policy_due_at + interval '48 hours'))
);

CREATE TABLE attempts (
    id                     uuid PRIMARY KEY,
    step_id                uuid NOT NULL REFERENCES steps(id),
    attempt_no             integer NOT NULL,
    override_of_attempt_id uuid,
    lease_token            uuid NOT NULL,
    draft_key              text NOT NULL,
    draft_id               text NOT NULL,
    body_hash              text NOT NULL,
    authorised_at          timestamptz NOT NULL,
    call_started_at        timestamptz,
    result                 text CHECK (result IN ('ACCEPTED','NOT_SENT','UNKNOWN')),
    gmail_message_id       text,
    error_class            text,
    finished_at            timestamptz,
    reported_outcome       text CHECK (reported_outcome IN ('ACCEPTED','NOT_SENT','UNKNOWN')),
    reported_message_id    text,
    reported_error_class   text,
    reported_at            timestamptz,
    report_applied_at      timestamptz,
    overridden_at          timestamptz,
    overridden_by          text,
    override_note          text,
    UNIQUE (step_id, attempt_no),
    UNIQUE (step_id, id),
    FOREIGN KEY (step_id, override_of_attempt_id) REFERENCES attempts(step_id, id),
    CHECK ((reported_message_id IS NOT NULL) = (reported_outcome IS NOT DISTINCT FROM 'ACCEPTED')),
    CHECK (num_nulls(overridden_at, overridden_by, override_note) IN (0,3)),
    CHECK (override_of_attempt_id <> id)
);

CREATE TABLE observations (
    id               uuid PRIMARY KEY,
    mailbox_id       uuid NOT NULL REFERENCES mailboxes(id),
    sequence_id      uuid NOT NULL REFERENCES sequences(id),
    gmail_message_id text NOT NULL,
    class            text NOT NULL CHECK (class IN ('MANUAL_FOLLOW_UP','BOUNCE_PERMANENT',
                       'BOUNCE_TRANSIENT','AUTO_REPLY_DATED','AUTO_REPLY_UNDATED','OPT_OUT',
                       'HUMAN_REPLY','COLLEAGUE','UNCLASSIFIED')),
    occurred_at      timestamptz NOT NULL,
    wait_until       timestamptz,
    evidence         jsonb NOT NULL DEFAULT '{}',
    dismissed_by     text,
    dismissed_at     timestamptz,
    UNIQUE (sequence_id, gmail_message_id),
    CHECK ((wait_until IS NOT NULL) = (class IN ('AUTO_REPLY_DATED','BOUNCE_TRANSIENT'))),
    CHECK (dismissed_at IS NULL OR class IN ('AUTO_REPLY_UNDATED','COLLEAGUE','UNCLASSIFIED'))
);

CREATE TABLE events (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sequence_id uuid,
    step_id     uuid,
    attempt_id  uuid,
    type        text NOT NULL,
    payload     jsonb NOT NULL DEFAULT '{}',
    actor       text NOT NULL,
    at          timestamptz NOT NULL
);

CREATE TABLE idempotency_keys (
    mailbox_id      uuid NOT NULL REFERENCES mailboxes(id),
    key             text NOT NULL,
    request_hash    text NOT NULL,
    response_status integer,
    response_body   jsonb,
    created_at      timestamptz NOT NULL,
    PRIMARY KEY (mailbox_id, key)
);

-- ADDED: /healthz needs a place for the worker heartbeat.
CREATE TABLE worker_heartbeats (
    worker_id text PRIMARY KEY,
    seen_at   timestamptz NOT NULL
);

CREATE UNIQUE INDEX one_live_attempt ON attempts(step_id)
    WHERE result IS DISTINCT FROM 'NOT_SENT' AND overridden_at IS NULL;
CREATE UNIQUE INDEX one_active_recipient ON sequences(mailbox_id, recipient_email)
    WHERE status = 'ACTIVE';
CREATE INDEX steps_due ON steps(due_at) WHERE state = 'SCHEDULED';
CREATE INDEX steps_leased ON steps(lease_expires_at) WHERE state IN ('CLAIMED','SENDING');
CREATE INDEX steps_reconcile ON steps(next_reconcile_at)
    WHERE state IN ('UNKNOWN','REVIEW') AND next_reconcile_at IS NOT NULL;
CREATE INDEX events_timeline ON events(sequence_id, id);
CREATE INDEX reports_unapplied ON attempts(reported_at)
    WHERE reported_at IS NOT NULL AND report_applied_at IS NULL;
-- ADDED: the delayed crossed-reply check on sent steps.
CREATE INDEX steps_crosscheck ON steps(next_reconcile_at)
    WHERE state = 'SENT' AND next_reconcile_at IS NOT NULL;

-- The application role cannot rewrite history. The migration runner creates the role.
GRANT USAGE ON SCHEMA public TO holdfire_app;
GRANT SELECT, INSERT, UPDATE ON mailboxes, sequences, steps, attempts, observations,
      idempotency_keys, worker_heartbeats TO holdfire_app;
GRANT SELECT, INSERT ON events TO holdfire_app;
