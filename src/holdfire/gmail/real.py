"""Gmail REST adapter over httpx. No client library, so there are no hidden retries.

Safety: drafts are only created or sent for addresses on the allow-list. An empty list refuses all.
Error text from Google is never logged or stored: only status codes and reason codes.
"""
import base64
from datetime import datetime, timedelta, timezone

import httpx

from ..domain.clock import SystemClock
from . import mime, port

API = "https://gmail.googleapis.com/gmail/v1/users/me"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPES = ("https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.compose")
RATE_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "dailyLimitExceeded", "quotaExceeded",
                "RATE_LIMIT_EXCEEDED"}


def _reasons(response: httpx.Response) -> set[str]:
    try:
        error = response.json()["error"]
        return {e.get("reason", "") for e in error.get("errors", [])} \
            | {d.get("reason", "") for d in error.get("details", [])}
    except (ValueError, KeyError, TypeError, AttributeError):
        return set()


def _is_rate_limit(response) -> bool:
    return response.status_code == 429 or (response.status_code == 403 and bool(_reasons(response) & RATE_REASONS))


class RealGmail:
    def __init__(self, allowed_recipients, clock=None, client: httpx.Client | None = None, timeout: float = 30.0):
        self.allowed = {a.strip().lower() for a in allowed_recipients if a.strip()}
        self.clock = clock or SystemClock()
        self.http = client or httpx.Client(timeout=timeout)      # httpx does not retry by default
        self._tokens: dict[str, tuple[str, datetime]] = {}

    # ---- authentication -------------------------------------------------------
    def _token(self, mbx: port.MailboxRef) -> str:
        cached = self._tokens.get(mbx.id)
        if cached and cached[1] > self.clock.now():
            return cached[0]
        if not mbx.credentials:
            raise port.AuthRevoked("no credentials stored")
        try:
            r = self.http.post(TOKEN_URL, data={"grant_type": "refresh_token", **{
                k: mbx.credentials[k] for k in ("client_id", "client_secret", "refresh_token")}})
        except httpx.HTTPError:
            raise port.MailboxUnavailable("token endpoint unreachable") from None
        if r.status_code in (400, 401):
            raise port.AuthRevoked("refresh token rejected")
        try:
            body = r.raise_for_status().json()
            token, life = body["access_token"], int(body.get("expires_in", 3600))
        except (httpx.HTTPError, ValueError, KeyError):
            raise port.MailboxUnavailable("token endpoint error") from None
        self._tokens[mbx.id] = (token, self.clock.now() + timedelta(seconds=max(life - 60, 0)))
        return token

    def refresh_auth(self, mailbox) -> bool:
        self._tokens.pop(mailbox.id, None)
        try:
            self._token(mailbox)
            return True
        except port.AuthRevoked:
            return False
        except port.MailboxUnavailable:
            return True             # cannot tell; do not pause the mailbox

    # ---- reads ----------------------------------------------------------------
    def _request(self, mbx, method, path, *, retried=False, **kw):
        headers = {"Authorization": f"Bearer {self._token(mbx)}"}
        try:
            r = self.http.request(method, API + path, headers=headers, **kw)
        except httpx.HTTPError as e:
            raise port.MailboxUnavailable(type(e).__name__) from None
        if r.status_code == 401:
            self._tokens.pop(mbx.id, None)
            if not retried:
                return self._request(mbx, method, path, retried=True, **kw)
            raise port.AuthRevoked("unauthorized")
        if r.status_code == 404:
            raise port.NotFound(path.split("?")[0])
        if _is_rate_limit(r):
            raise port.MailboxUnavailable("rate limited", self._retry_at(r))
        if r.status_code >= 300:
            raise port.MailboxUnavailable(f"http {r.status_code}")
        if r.status_code == 204 or not r.content:
            return {}
        try:
            return r.json()
        except ValueError:
            raise port.MailboxUnavailable("unreadable response") from None

    def _retry_at(self, response) -> datetime:
        value = response.headers.get("retry-after", "")
        seconds = int(value) if value.isdigit() else 60
        return self.clock.now() + timedelta(seconds=seconds)

    @staticmethod
    def _parse(data: dict) -> "mime.Message":
        try:
            raw = base64.urlsafe_b64decode(data["raw"] + "=" * (-len(data["raw"]) % 4))
            at = datetime.fromtimestamp(int(data["internalDate"]) / 1000, timezone.utc)
            return mime.parse(raw, message_id=data["id"], thread_id=data["threadId"], at=at)
        except (KeyError, ValueError, TypeError):
            raise port.MailboxUnavailable("malformed message") from None

    def get_message(self, mailbox, message_id):
        data = self._request(mailbox, "GET", f"/messages/{message_id}", params={"format": "raw"})
        return self._parse(data)

    def get_thread(self, mailbox, thread_id):
        data = self._request(mailbox, "GET", f"/threads/{thread_id}", params={"format": "minimal"})
        return [self.get_message(mailbox, m["id"]) for m in data.get("messages", [])
                if "DRAFT" not in m.get("labelIds", [])]

    def _pages(self, mailbox, path, key, params):
        token = None
        while True:
            data = self._request(mailbox, "GET", path,
                                 params={**params, **({"pageToken": token} if token else {})})
            yield from data.get(key, [])
            token = data.get("nextPageToken")
            if not token:
                return

    def search_messages(self, mailbox, sender, after):
        if any(c in sender for c in ' "(){}') :
            sender = f'"{sender.replace(chr(34), "")}"'
        query = f"from:{sender.lstrip('@')} after:{int(after.timestamp())} -in:draft"
        return [m["id"] for m in self._pages(mailbox, "/messages", "messages",
                                             {"q": query, "includeSpamTrash": "true", "maxResults": 500})]

    # ---- drafts and sending ----------------------------------------------------
    def _check_recipients(self, recipients) -> bool:
        return bool(recipients) and all(a.lower() in self.allowed for a in recipients)

    def create_draft(self, mailbox, thread_id, message):
        if not self._check_recipients([message.to]):
            raise port.MailboxUnavailable("recipient is not on HOLDFIRE_ALLOWED_RECIPIENTS")
        raw = base64.urlsafe_b64encode(mime.build(message)).decode()
        data = self._request(mailbox, "POST", "/drafts", json={"message": {"threadId": thread_id, "raw": raw}})
        return data["id"]

    def _draft_message(self, mailbox, draft_id):
        data = self._request(mailbox, "GET", f"/drafts/{draft_id}", params={"format": "raw"})
        return self._parse(data["message"])

    def get_draft(self, mailbox, draft_id):
        try:
            message = self._draft_message(mailbox, draft_id)
        except port.NotFound:
            return port.DraftInfo(False)
        return port.DraftInfo(True, port.body_hash(message.text))

    def find_drafts(self, mailbox, draft_key):
        found = []
        for d in self._pages(mailbox, "/drafts", "drafts", {"maxResults": 500}):
            try:
                if self._draft_message(mailbox, d["id"]).headers.get("x-holdfire-draft") == draft_key:
                    found.append(d["id"])
            except port.NotFound:
                continue
        return found

    def delete_draft(self, mailbox, draft_id):
        try:
            self._request(mailbox, "DELETE", f"/drafts/{draft_id}")
        except port.NotFound:
            pass

    def send_draft(self, mailbox, draft_id, timeout):
        """Never raises and never retries. Anything not proven unsent is UNKNOWN."""
        def not_sent(reason, retry_at=None):
            return port.SendResult(port.NOT_SENT, reason=reason, retry_at=retry_at)

        def unknown(reason):
            return port.SendResult(port.UNKNOWN, reason=reason)

        # Everything before the POST cannot have sent anything.
        try:
            draft = self._draft_message(mailbox, draft_id)
            if not self._check_recipients(draft.recipients):
                return not_sent(port.REJECTED)
            token = self._token(mailbox)
        except port.AuthRevoked:
            return not_sent(port.AUTH)
        except port.NotFound:
            return unknown("draft_not_found")       # it may have been consumed by an earlier call
        except Exception:
            return not_sent(port.CONNECT_FAILED)
        try:
            r = self.http.post(f"{API}/drafts/send", json={"id": draft_id},
                               headers={"Authorization": f"Bearer {token}"}, timeout=timeout)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            return not_sent(port.CONNECT_FAILED)
        except Exception as e:
            return unknown(type(e).__name__)
        try:
            if r.status_code == 200:
                data = r.json()
                return port.SendResult(port.ACCEPTED, data["id"], data.get("threadId"))
            if _is_rate_limit(r):
                return not_sent(port.RATE_LIMITED, self._retry_at(r))
            if r.status_code == 401:
                self._tokens.pop(mailbox.id, None)
                return not_sent(port.AUTH)
            if r.status_code in (400, 403, 413):
                return not_sent(port.REJECTED)
            return unknown(f"http_{r.status_code}")     # 404, 5xx and anything unlisted
        except Exception as e:
            return unknown(type(e).__name__)
