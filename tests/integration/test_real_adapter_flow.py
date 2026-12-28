"""The whole system with the REAL adapter over a mocked HTTP transport (not Google)."""
import random
import re
import threading
import uuid

import httpx
import psycopg
import pytest
from cryptography.fernet import Fernet

from conftest import TABLES
from holdfire.app import Holdfire
from holdfire.config import Cipher, Settings
from holdfire.domain.clock import FakeClock
from holdfire.gmail.real import RealGmail
from holdfire.verify_gmail import verify_gmail
from holdfire.verify_reply import session, verify_reply
from holdfire.web_demo import make_server
from mock_gmail_http import MockGmail

ME, THEM = "me@example.test", "friend@example.test"
CREDS = {"client_id": "c", "client_secret": "s", "refresh_token": "r"}


@pytest.fixture
def setup(database):
    with psycopg.connect(database["owner"], autocommit=True) as c:
        c.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
    clock = FakeClock()
    server = MockGmail(clock, ME)
    gmail = RealGmail([THEM], clock=clock, client=httpx.Client(transport=httpx.MockTransport(server)))
    cipher = Cipher(Fernet.generate_key().decode())
    hf = Holdfire(database["app"], gmail, clock=clock, cipher=cipher, rng=random.Random(1))
    mailbox = hf.api.add_mailbox(ME, "tok", cipher.encrypt(CREDS))
    yield hf, server, clock, mailbox, database
    hf.close()


def create(hf, server, clock, mailbox):
    first = server.add(f"From: {ME}\r\nTo: {THEM}\r\nSubject: Hi\r\nMessage-ID: <1@x>\r\n\r\nHello\r\n".encode())
    body = hf.api.create_sequence(
        mailbox_id=mailbox, key=uuid.uuid4().hex, request_hash="h", recipient=THEM, thread_id=first["threadId"],
        initial_message_id=first["id"], initial_sent_at=clock.now(),
        steps=[{"step_no": 1, "delay_hours": 96, "body": "Following up."}])
    clock.advance(hours=97)
    return first, uuid.UUID(body["id"])


def state(hf, mailbox, seq):
    return hf.api.get_sequence(mailbox, seq)["steps"][0]["state"]


def test_send_through_real_adapter(setup):
    hf, server, clock, mailbox, _ = setup
    _, seq = create(hf, server, clock, mailbox)
    hf.sender().run_once()
    assert state(hf, mailbox, seq) == "SENT"
    assert sum(p.endswith("/drafts/send") for _, p in server.requests) == 1


def test_timeout_then_reconcile_through_real_adapter(setup):
    hf, server, clock, mailbox, _ = setup
    _, seq = create(hf, server, clock, mailbox)
    server.send_modes.append("accept_then_timeout")
    hf.sender().run_once()
    assert state(hf, mailbox, seq) == "UNKNOWN"
    clock.advance(minutes=1)
    hf.reconciler().run_once()
    assert state(hf, mailbox, seq) == "SENT"
    assert sum(p.endswith("/drafts/send") for _, p in server.requests) == 1


def test_reply_stops_through_real_adapter(setup):
    hf, server, clock, mailbox, _ = setup
    first, seq = create(hf, server, clock, mailbox)
    server.inbound(THEM, "Yes, let's talk.", first["threadId"])
    hf.sender().run_once()
    assert state(hf, mailbox, seq) == "STOPPED"


def test_verify_gmail_command_runs_against_the_mock(setup, tmp_path, monkeypatch):
    hf, server, clock, mailbox, database = setup
    settings = Settings(database["app"], database["owner"], "x", "fake", str(tmp_path / "f"), (THEM,), None)
    real_build = Settings.build

    def build(self, **kw):
        app = real_build(self, **kw)
        app.cipher = hf.cipher
        return app
    monkeypatch.setattr(Settings, "build", build)
    out = tmp_path / "findings.md"
    assert verify_gmail(settings, ME, THEM, gmail=hf.gmail, sleep=lambda s: None, out=str(out)) == 0
    assert "custom header survives drafts.send | yes" in out.read_text()
    with pytest.raises(SystemExit):
        verify_gmail(settings, ME, "stranger@example.org", gmail=hf.gmail)


@pytest.mark.parametrize("replies", [True, False])
def test_verify_reply_command_against_the_mock(setup, replies, capsys):
    hf, server, clock, mailbox, database = setup
    key = Fernet.generate_key().decode()
    hf.api.add_mailbox(ME, "tok", Cipher(key).encrypt(CREDS))
    settings = Settings(database["app"], database["owner"], "holdfire_app", "fake", "unused", (THEM,), key)

    def ask(prompt):
        if replies:
            sent = list(server.messages.values())[-1]
            clock.advance(seconds=20)
            server.inbound(THEM, "Thanks, got it.", sent["threadId"])

    code = verify_reply(settings, ME, THEM, gmail=hf.gmail, clock=clock, ask=ask,
                        sleep=lambda s: clock.advance(seconds=s))
    sends = sum(p.endswith("/drafts/send") for _, p in server.requests)
    assert (code, sends) == ((0, 1) if replies else (2, 2))
    assert ("HELD" if replies else "SENT:") in capsys.readouterr().out


def test_web_demo_holds_after_a_reply_and_refuses_outsiders(setup):
    hf, server, clock, mailbox, database = setup
    key = Fernet.generate_key().decode()
    hf.api.add_mailbox(ME, "tok", Cipher(key).encrypt(CREDS))
    settings = Settings(database["app"], database["owner"], "holdfire_app", "fake", "unused", (THEM,), key)
    with session(settings, ME, THEM, gmail=hf.gmail, clock=clock) as test:
        web = make_server(test, sleep_seconds=0)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{web.server_address[1]}"
        try:
            with httpx.Client(base_url=base, trust_env=False) as client:
                token = re.search(r'"token": "([^"]+)"', client.get("/").text)[1]
                auth = {"X-Demo-Token": token}
                assert client.post("/send").status_code == 403
                assert client.post("/send", headers={**auth, "Host": "evil.example"}).status_code == 403
                assert not server.requests
                assert client.post("/send", headers=auth).status_code == 200
                assert client.post("/send", headers=auth).status_code == 200      # starting again is fine
                clock.advance(seconds=20)
                server.inbound(THEM, "Thanks.", list(server.messages.values())[-1]["threadId"])
                result = client.post("/check", headers=auth).json()
        finally:
            web.shutdown()
            web.server_close()
    assert result["outcome"] == "HELD" and result["calls"] == 0
    assert sum(p.endswith("/drafts/send") for _, p in server.requests) == 2      # only the first emails
