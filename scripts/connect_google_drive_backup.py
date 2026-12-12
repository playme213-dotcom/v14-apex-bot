#!/usr/bin/env python3
"""Authorize the operator's Drive and securely provision the Vultr bot."""
from __future__ import annotations

import base64
import getpass
import http.server
import json
import os
import secrets
import socket
import threading
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

SCOPE = "https://www.googleapis.com/auth/drive.file"
CONFIG_PATH = Path.home() / ".config/v14-apex/google-oauth-client.json"
RECOVERY_KEY_PATH = Path.home() / ".config/v14-apex/copier-backup.key"


class OAuthCallback(http.server.BaseHTTPRequestHandler):
    expected_state = ""
    code = ""
    error = ""
    done = threading.Event()

    def log_message(self, _format, *_args):
        return

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        if parsed.path != "/oauth2callback" or query.get("state", [""])[0] != self.expected_state:
            self.send_error(400)
            return
        self.code = query.get("code", [""])[0]
        self.error = query.get("error", [""])[0]
        message = ("Google authorization received. Close this tab and return to the terminal."
                   if self.code else "Google authorization was not completed. Return to the terminal.")
        body = ("<!doctype html><meta charset=utf-8><title>V14Apex Drive setup</title>"
                "<p style='font:18px system-ui;margin:48px'>" + message + "</p>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.done.set()


def _recovery_key() -> bytes:
    RECOVERY_KEY_PATH.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if RECOVERY_KEY_PATH.exists():
        key = RECOVERY_KEY_PATH.read_bytes()
        if len(key) != 32:
            raise RuntimeError("Existing recovery key has invalid length; refusing to replace it.")
        os.chmod(RECOVERY_KEY_PATH, 0o600)
        return key
    key = secrets.token_bytes(32)
    fd = os.open(RECOVERY_KEY_PATH, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(key)
        stream.flush()
        os.fsync(stream.fileno())
    return key


def _post_form(url: str, values: dict) -> dict:
    request = urllib.request.Request(
        url, data=urllib.parse.urlencode(values).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.loads(response.read())
    except Exception as exc:
        raise RuntimeError("Google token exchange failed; no setup data was sent to the bot.") from exc
    if not isinstance(result, dict):
        raise RuntimeError("Google returned an invalid authorization response.")
    return result


def main() -> int:
    client_path = Path(os.environ.get("GOOGLE_OAUTH_CLIENT_FILE", CONFIG_PATH))
    try:
        client = json.loads(client_path.read_text(encoding="utf-8"))["installed"]
        client_id, client_secret = client["client_id"], client["client_secret"]
        auth_uri, token_uri = client["auth_uri"], client["token_uri"]
    except Exception as exc:
        raise SystemExit(f"OAuth client file is unreadable or is not an installed-app client: {client_path}") from exc

    setup_link = getpass.getpass(
        "Paste the one-time /drive_setup link from your admin Telegram (input hidden): ").strip()
    parsed = urllib.parse.urlparse(setup_link)
    setup_token = urllib.parse.parse_qs(parsed.fragment).get("token", [""])[0]
    if parsed.scheme != "https" or not parsed.hostname or not setup_token:
        raise SystemExit("That setup link is invalid. Request a fresh /drive_setup link from the bot.")
    setup_url = urllib.parse.urlunparse(
        (parsed.scheme, parsed.netloc, "/drive-configure", "", "", ""))

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    redirect_uri = f"http://127.0.0.1:{port}/oauth2callback"
    server = http.server.HTTPServer(("127.0.0.1", port), OAuthCallback)
    server.timeout = 1
    OAuthCallback.expected_state = secrets.token_urlsafe(32)
    OAuthCallback.code = ""
    OAuthCallback.error = ""
    OAuthCallback.done = threading.Event()
    params = {"client_id": client_id, "redirect_uri": redirect_uri,
              "response_type": "code", "scope": SCOPE,
              "access_type": "offline", "prompt": "consent",
              "state": OAuthCallback.expected_state}
    auth_url = auth_uri + "?" + urllib.parse.urlencode(params)
    print("Opening Google sign-in. Approve the requested Drive file access.")
    if not webbrowser.open(auth_url):
        print("Open this authorization URL in your browser:\n" + auth_url)
    try:
        for _ in range(300):
            if OAuthCallback.done.is_set():
                break
            server.handle_request()
        else:
            raise SystemExit("Google authorization timed out; no setup data was sent to the bot.")
    finally:
        server.server_close()
    if OAuthCallback.error or not OAuthCallback.code:
        raise SystemExit("Google authorization was cancelled or denied.")

    tokens = _post_form(token_uri, {
        "code": OAuthCallback.code, "client_id": client_id,
        "client_secret": client_secret, "redirect_uri": redirect_uri,
        "grant_type": "authorization_code"})
    refresh_token = tokens.get("refresh_token")
    if not isinstance(refresh_token, str) or not refresh_token:
        raise SystemExit("Google did not issue a refresh token. No setup data was sent; request a new /drive_setup link and retry consent.")

    key = _recovery_key()
    config = {"token": setup_token, "client_id": client_id,
              "client_secret": client_secret, "refresh_token": refresh_token,
              "backup_key": base64.b64encode(key).decode("ascii")}
    body = json.dumps(config).encode()
    request = urllib.request.Request(
        setup_url, data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "Origin": f"{parsed.scheme}://{parsed.netloc}"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            result = json.loads(response.read())
    except Exception as exc:
        raise SystemExit("Secure setup upload failed. No OAuth token was printed. Request a new /drive_setup link and retry.") from exc
    print(str(result.get("message", "Drive setup finished.")))
    print(f"Offline recovery key saved at: {RECOVERY_KEY_PATH}")
    print("Keep a separate copy of that key. It is required to decrypt wallet backups after server loss.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
