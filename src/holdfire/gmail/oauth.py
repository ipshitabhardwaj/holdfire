"""Installed-app OAuth (loopback redirect with PKCE) for your own test accounts."""
import base64
import hashlib
import http.server
import json
import secrets
import urllib.parse
import webbrowser

import httpx

from .real import API, SCOPES, TOKEN_URL


def authorise(client_secrets_path: str, port_no: int = 8765, open_browser: bool = True) -> tuple[str, dict]:
    """Returns (email, credentials). Nothing is printed except the consent URL."""
    with open(client_secrets_path, encoding="utf-8") as f:
        data = json.load(f)
    client = data.get("installed") or data.get("web")
    if not client:
        raise SystemExit("That file is not an OAuth client secrets file.")
    redirect = f"http://127.0.0.1:{port_no}/"
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code",
        "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})
    result: dict = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
            if query.get("state") == state:
                result.update(query)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"You can close this tab and return to the terminal.")

        def log_message(self, *a):          # the URL carries the authorisation code
            pass

    with http.server.HTTPServer(("127.0.0.1", port_no), Handler) as server:
        print("Open this URL and sign in with one of YOUR OWN test accounts:\n\n" + url + "\n")
        if open_browser:
            webbrowser.open(url)
        while not result:
            server.handle_request()
    if "code" not in result:
        raise SystemExit("Consent was not granted.")
    r = httpx.post(TOKEN_URL, data={
        "grant_type": "authorization_code", "code": result["code"], "client_id": client["client_id"],
        "client_secret": client["client_secret"], "redirect_uri": redirect, "code_verifier": verifier})
    if r.status_code != 200 or "refresh_token" not in r.json():
        raise SystemExit(f"Token exchange failed (HTTP {r.status_code}).")
    tokens = r.json()
    profile = httpx.get(API + "/profile", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    profile.raise_for_status()
    return profile.json()["emailAddress"].lower(), {
        "client_id": client["client_id"], "client_secret": client["client_secret"],
        "refresh_token": tokens["refresh_token"]}
