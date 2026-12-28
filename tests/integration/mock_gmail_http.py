"""A small stateful imitation of the Gmail REST routes the adapter uses.

It encodes OUR ASSUMPTIONS about Gmail. Passing against it verifies nothing about Google.
"""
import base64
import json
import re
from email import policy
from email.parser import BytesParser

import httpx


class MockGmail:
    def __init__(self, clock, me):
        self.clock, self.me, self.n = clock, me, 0
        self.messages, self.drafts, self.send_modes, self.requests = {}, {}, [], []

    def _id(self, prefix):
        self.n += 1
        return f"{prefix}{self.n}"

    def add(self, raw: bytes, thread_id=None, labels=("SENT",)):
        mid = self._id("m")
        self.messages[mid] = {"id": mid, "threadId": thread_id or self._id("t"), "labelIds": list(labels),
                              "internalDate": str(int(self.clock.now().timestamp() * 1000)),
                              "raw": base64.urlsafe_b64encode(raw).decode()}
        return self.messages[mid]

    def inbound(self, sender, text, thread_id=None):
        return self.add(f"From: {sender}\r\nTo: {self.me}\r\nSubject: Re\r\n\r\n{text}\r\n".encode(),
                        thread_id, ("INBOX",))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, method, q = request.url.path, request.method, request.url.params
        self.requests.append((method, path))
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "mock", "expires_in": 3600})
        path = path.removeprefix("/gmail/v1/users/me")
        if path == "/messages":
            sender = re.search(r"from:(\S+)", q["q"])[1].strip('"')
            after = int(re.search(r"after:(\d+)", q["q"])[1])
            hits = [{"id": m["id"]} for m in self.messages.values()
                    if int(m["internalDate"]) // 1000 >= after and sender in self._from(m["raw"])]
            return httpx.Response(200, json={"messages": hits})
        if path.startswith("/messages/"):
            m = self.messages.get(path.split("/")[2])
            return httpx.Response(200, json=m) if m else httpx.Response(404)
        if path.startswith("/threads/"):
            ms = [m for m in self.messages.values() if m["threadId"] == path.split("/")[2]]
            return httpx.Response(200, json={"messages": ms}) if ms else httpx.Response(404)
        if path == "/drafts/send":
            mode = self.send_modes.pop(0) if self.send_modes else "ok"
            d = self.drafts.pop(json.loads(request.content)["id"], None)
            if not d:
                return httpx.Response(404)
            m = self.add(base64.urlsafe_b64decode(d["raw"]), d.get("threadId"))
            if mode == "accept_then_timeout":
                raise httpx.ReadTimeout("mock", request=request)
            return httpx.Response(200, json={"id": m["id"], "threadId": m["threadId"]})
        if path == "/drafts" and method == "POST":
            did = self._id("d")
            self.drafts[did] = json.loads(request.content)["message"]
            return httpx.Response(200, json={"id": did})
        if path == "/drafts":
            return httpx.Response(200, json={"drafts": [{"id": i} for i in self.drafts]})
        if path.startswith("/drafts/"):
            did = path.split("/")[2]
            if did not in self.drafts:
                return httpx.Response(404)
            if method == "DELETE":
                del self.drafts[did]
                return httpx.Response(204)
            d = self.drafts[did]
            return httpx.Response(200, json={"id": did, "message": {
                "id": "x" + did, "threadId": d.get("threadId", "t0"), "raw": d["raw"],
                "internalDate": str(int(self.clock.now().timestamp() * 1000))}})
        return httpx.Response(404)

    @staticmethod
    def _from(raw):
        return str(BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw))["From"]).lower()
