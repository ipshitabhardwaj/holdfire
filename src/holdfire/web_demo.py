"""The live reply check as a local web page: two buttons and plain-English results.

Listens on 127.0.0.1 only. Because a button sends real email, requests need the token that is in the
page, and the Host header must be the local address, so another website cannot trigger a send.
"""
import json
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files

from .lab import SCENARIOS, run_scenario
from .observability import log
from .verify_reply import FOLLOW_UP, session


def make_server(test, port: int = 0, sleep_seconds: float = 5, lab=None) -> ThreadingHTTPServer:
    token = secrets.token_urlsafe(24)
    lock = threading.Lock()                          # one action at a time
    wait = threading.Event()
    info = {"token": token, "sender": test.mailbox_email, "recipient": test.recipient, "followUp": FOLLOW_UP}
    data = json.dumps(info).replace("<", "\\u003c")
    pages = {path: files("holdfire").joinpath(name).read_text(encoding="utf-8").replace("__INFO__", data)
             for path, name in (("/", "web_demo.html"), ("/lab", "lab.html"))}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _reply(self, code: int, body: bytes, kind="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def _local(self) -> bool:
            port_ = self.server.server_address[1]
            return self.headers.get("Host") in (f"127.0.0.1:{port_}", f"localhost:{port_}")

        def do_GET(self):
            if not self._local() or self.path not in pages:
                return self._reply(404, b"{}")
            self._reply(200, pages[self.path].encode(), "text/html")

        def do_POST(self):
            if not self._local() or not secrets.compare_digest(self.headers.get("X-Demo-Token", ""), token):
                return self._reply(403, b"{}")
            if not lock.acquire(blocking=False):
                return self._reply(409, json.dumps({"error": "Still working. Please wait."}).encode())
            try:
                if self.path == "/send":
                    out = {"subject": test.send_first()}
                elif self.path == "/check" and test.sequence_id:
                    wait.wait(sleep_seconds)         # give Gmail a moment to show the reply
                    out = test.check()
                elif lab and self.path.startswith("/lab/") and self.path[5:] in SCENARIOS:
                    out = lab(self.path[5:])
                else:
                    return self._reply(404, b"{}")
                self._reply(200, json.dumps(out).encode())
            except Exception as e:                   # never put message content in the page or the log
                log.emit("web_demo_error", exception_type=type(e).__name__)
                self._reply(500, json.dumps({"error": f"It did not work ({type(e).__name__}). "
                                                      "Check the black window, then try again."}).encode())
            finally:
                lock.release()

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(settings, mailbox_email: str, recipient: str, port: int) -> int:
    with session(settings, mailbox_email, recipient) as test:
        server = make_server(test, port, lab=lambda name: run_scenario(settings, name))
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        print(f"\nDemo is ready at {url}\nKeep this window open. Press Ctrl+C here to stop.\n")
        webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
    return 0
