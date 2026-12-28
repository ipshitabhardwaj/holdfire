"""The real adapter against a mocked transport. This is NOT verification against Google."""
import base64
import json

import httpx
import pytest

from holdfire.gmail import mime, port
from holdfire.gmail.real import RealGmail

MBX = port.MailboxRef("m1", "me@example.test", {"client_id": "c", "client_secret": "s", "refresh_token": "r"})


def raw(to="friend@example.test", key="k1", body="Following up."):
    data = mime.build(port.OutgoingMessage("me@example.test", to, "Re: Hi", body, key, "<a@x>"))
    return base64.urlsafe_b64encode(data).decode()


def adapter(send, to="friend@example.test", allowed=("friend@example.test",)):
    calls = []

    def handle(request):
        calls.append((request.method, request.url.path))
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if request.url.path.endswith("/drafts/send"):
            return send(request)
        if "/drafts/" in request.url.path:
            return httpx.Response(200, json={"id": "d1", "message": {
                "id": "x", "threadId": "t", "internalDate": "1800000000000", "raw": raw(to)}})
        return httpx.Response(404)
    return RealGmail(allowed, client=httpx.Client(transport=httpx.MockTransport(handle))), calls


def raising(exc):
    def send(request):
        raise exc("boom", request=request)
    return send


def status(code, reason=None):
    return lambda r: httpx.Response(code, json={"error": {"errors": [{"reason": reason}]}})


@pytest.mark.parametrize("send,outcome,reason", [
    (lambda r: httpx.Response(200, json={"id": "msg", "threadId": "t"}), "ACCEPTED", None),
    (lambda r: httpx.Response(200, text="not json"), "UNKNOWN", "JSONDecodeError"),
    (lambda r: httpx.Response(200, json={}), "UNKNOWN", "KeyError"),
    (raising(httpx.ConnectError), "NOT_SENT", "CONNECT_FAILED"),
    (raising(httpx.ReadTimeout), "UNKNOWN", "ReadTimeout"),
    (raising(httpx.RemoteProtocolError), "UNKNOWN", "RemoteProtocolError"),
    (status(401), "NOT_SENT", "AUTH"),
    (status(400), "NOT_SENT", "REJECTED"),
    (status(403, "forbidden"), "NOT_SENT", "REJECTED"),
    (status(403, "userRateLimitExceeded"), "NOT_SENT", "RATE_LIMITED"),
    (status(429), "NOT_SENT", "RATE_LIMITED"),
    (status(404), "UNKNOWN", "http_404"),
    (status(500), "UNKNOWN", "http_500"),
    (status(503), "UNKNOWN", "http_503"),
])
def test_send_outcome_table(send, outcome, reason):
    gmail, calls = adapter(send)
    result = gmail.send_draft(MBX, "d1", 30)
    assert (result.outcome, result.reason) == (outcome, reason)
    assert sum(path.endswith("/drafts/send") for _, path in calls) == 1     # never retried


def test_refuses_recipients_outside_the_allow_list():
    gmail, calls = adapter(status(200), to="stranger@example.org")
    assert gmail.send_draft(MBX, "d1", 30).outcome == "NOT_SENT"
    with pytest.raises(port.MailboxUnavailable):
        gmail.create_draft(MBX, "t", port.OutgoingMessage("me@example.test", "stranger@example.org", "s", "b", "k"))
    assert not any(path.endswith("/drafts/send") or path.endswith("/drafts") for _, path in calls)
    empty, _ = adapter(status(200), allowed=())
    assert empty.send_draft(MBX, "d1", 30).outcome == "NOT_SENT"


def test_mime_round_trip_and_delivery_report():
    from datetime import datetime, timezone
    m = mime.parse(base64.urlsafe_b64decode(raw()), message_id="1", thread_id="t", at=datetime.now(timezone.utc))
    assert m.headers["x-holdfire-draft"] == "k1" and m.sender == "me@example.test"
    assert port.body_hash(m.text) == port.body_hash("Following up.")
    bounce = (b"From: Mail Delivery Subsystem <mailer-daemon@googlemail.com>\r\nTo: me@example.test\r\n"
              b"Subject: Delivery Status Notification\r\nContent-Type: multipart/report; "
              b"report-type=delivery-status; boundary=B\r\n\r\n--B\r\nContent-Type: text/plain\r\n\r\nfailed\r\n"
              b"--B\r\nContent-Type: message/delivery-status\r\n\r\nReporting-MTA: dns; x\r\n\r\n"
              b"Final-Recipient: rfc822; gone@example.test\r\nAction: failed\r\nStatus: 5.1.1\r\n\r\n--B--\r\n")
    parsed = mime.parse(bounce, message_id="2", thread_id="t", at=datetime.now(timezone.utc))
    assert parsed.report.action == "failed" and parsed.report.status == "5.1.1"
    assert parsed.report.recipients == ("gone@example.test",)
