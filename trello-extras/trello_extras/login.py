import getpass
import html
import json
import os
import re
import secrets
import socketserver
import sys
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from trello_extras import settings
from trello_extras.errors import ToolError
from trello_extras.trello import Trello, parse_id

AUTHORIZE_URL = "https://trello.com/1/authorize"
EXPIRATIONS = ["1hour", "1day", "30days", "never"]
APP_KEY_PATTERN = re.compile(r"^[0-9a-f]{32}$")


class LoginFlow:
    callback_ports = [53682, 53683, 53684]

    def __init__(self, key: str | None, expiration: str, timeout_seconds: int) -> None:
        self.key = key
        self.expiration = expiration
        self.timeout_seconds = timeout_seconds
        self.nonce = secrets.token_urlsafe(32)
        self.return_url = ""
        self.token: str | None = None
        self.refusal: str | None = None
        self.answered = threading.Event()

    def token_from_browser(self, open_browser: bool) -> str:
        server = self._start_callback_server()
        try:
            origin = f"http://127.0.0.1:{server.server_port}"
            self.return_url = f"{origin}/callback"
            first_page = self.authorize_url() if self.key else f"{origin}/start"
            opened = open_browser and webbrowser.open(first_page)
            if opened:
                print("Opened the sign-in page in your browser.", file=sys.stderr, flush=True)
            else:
                print(f"Open this link to sign in: {first_page}", file=sys.stderr, flush=True)
            if not self.answered.wait(self.timeout_seconds):
                raise ToolError(
                    f"No answer from Trello within {self.timeout_seconds} seconds. Run login again, or "
                    "use --paste on a machine without a browser"
                )
        finally:
            server.shutdown()
            server.server_close()
        if self.refusal:
            raise ToolError(f"Trello didn't give a token: {self.refusal}")
        return self.token

    def token_from_paste(self) -> str:
        if not self.key:
            print("Paste your team's Trello app key, from the app's Trello Auth page.", file=sys.stderr, flush=True)
            self.key = _save_app_key(getpass.getpass("App key (hidden): "))
        print("Open this link, check it, press Allow and copy the token Trello shows:", file=sys.stderr)
        print(self.authorize_url(), file=sys.stderr, flush=True)
        token = getpass.getpass("Token (hidden): ").strip()
        if not token:
            raise ToolError("No token given")
        return token

    def authorize_url(self) -> str:
        params = {
            "expiration": self.expiration,
            "scope": "read,write",
            "response_type": "token",
            "name": "trello-extras",
            "key": self.key,
        }
        if self.return_url:
            params.update({"return_url": self.return_url, "callback_method": "fragment"})
        return f"{AUTHORIZE_URL}?{urllib.parse.urlencode(params)}"

    def receive_key(self, nonce: str, key: str) -> str:
        if self.answered.is_set() or not secrets.compare_digest(nonce.encode(), self.nonce.encode()):
            raise ToolError("This sign-in page has expired. Run login again")
        self.key = _save_app_key(key)
        return self.authorize_url()

    def accept(self, nonce: str, token: str, refusal: str) -> bool:
        if self.answered.is_set() or not secrets.compare_digest(nonce.encode(), self.nonce.encode()):
            return False
        if token:
            self.token = token
        else:
            self.refusal = refusal or "the request was denied"
        self.answered.set()
        return True

    def _start_callback_server(self) -> ThreadingHTTPServer:
        handler = type("CallbackHandler", (_CallbackHandler,), {"flow": self})
        for port in self.callback_ports:
            try:
                server = _LoopbackServer(("127.0.0.1", port), handler)
            except OSError:
                continue
            threading.Thread(target=server.serve_forever, daemon=True).start()
            return server
        ports = ", ".join(str(port) for port in self.callback_ports)
        raise ToolError(f"Ports {ports} on 127.0.0.1 are all busy. Free one, or run: trello-extras login --paste")


def login(
    new_app_key: bool,
    boards: list[str],
    upload_folders: list[str],
    paste: bool,
    open_browser: bool,
    expiration: str,
    timeout_seconds: int,
) -> dict:
    folders = [_existing_folder(folder) for folder in upload_folders]
    flow = LoginFlow(None if new_app_key else _known_app_key(), expiration, timeout_seconds)
    token = flow.token_from_paste() if paste else flow.token_from_browser(open_browser)
    trello = Trello(flow.key, token)
    me = trello.me()
    credentials = settings.save_credentials(flow.key, token)
    config = _config_with_defaults(boards, folders)
    allowed = []
    unreachable = []
    for board in config["boards"]:
        if board == "*":
            allowed.append(board)
            continue
        try:
            allowed.append(trello.find_board(board)["name"])
        except ToolError as error:
            unreachable.append(f"{board}: {error}")
    signed_in = {
        "signed_in_as": me["username"],
        "full_name": me["full_name"],
        "credentials": str(credentials),
        "config": str(settings.config_path()),
        "boards": allowed,
        "file_roots": config["file_roots"],
    }
    if unreachable:
        signed_in["unreachable_boards"] = unreachable
    return signed_in


def logout() -> dict:
    credentials = settings.load_credentials()
    trello = Trello(credentials["key"], credentials["token"])
    try:
        trello.revoke_token()
        revoked = True
    except ToolError:
        revoked = False
    forgotten = settings.forget_credentials()
    return {"token_revoked": revoked, "credentials_removed": forgotten}


def _known_app_key() -> str | None:
    shared_key = os.environ.get("TRELLO_EXTRAS_APP_KEY", "").strip()
    if shared_key and not APP_KEY_PATTERN.match(shared_key):
        raise ToolError("TRELLO_EXTRAS_APP_KEY isn't a Trello app key: 32 hexadecimal characters")
    return shared_key or settings.saved_app_key()


def _save_app_key(key: str) -> str:
    key = key.strip()
    if not APP_KEY_PATTERN.match(key):
        raise ToolError("That doesn't look like a Trello app key: 32 hexadecimal characters")
    config = settings.config()
    config["app_key"] = key
    settings.save_config(config)
    return key


def _existing_folder(folder: str) -> str:
    resolved = Path(folder).expanduser().resolve()
    if not resolved.is_dir():
        raise ToolError(f"No such folder: {folder}")
    return str(resolved)


def _config_with_defaults(boards: list[str], upload_folders: list[str]) -> dict:
    config = settings.config()
    existing = config.get("boards") or []
    for board in boards:
        normalized = board if board == "*" else parse_id(board, "board")
        if normalized not in existing:
            existing.append(normalized)
    config["boards"] = existing
    roots = config["file_roots"] if "file_roots" in config else settings.default_file_roots()
    for folder in upload_folders:
        if folder not in roots:
            roots.append(folder)
    config["file_roots"] = roots
    settings.save_config(config)
    if not existing:
        raise ToolError("Signed in, but no board is allowed yet. Run: trello-extras login --board BOARD")
    return config


class _LoopbackServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class _CallbackHandler(BaseHTTPRequestHandler):
    flow: LoginFlow
    max_body_bytes = 4096

    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        if path == "/start":
            return self._page(200, _key_page(self.flow.nonce, ""))
        if path == "/callback":
            return self._page(200, _callback_page(self.flow.nonce))
        self._reply(404, "text/plain", b"Not found")

    def do_POST(self) -> None:
        if self.headers.get("Origin") != f"http://127.0.0.1:{self.server.server_port}":
            return self._reply(403, "text/plain", b"Forbidden")
        if self.path == "/key":
            return self._receive_key()
        if self.path == "/token":
            return self._receive_token()
        self._reply(404, "text/plain", b"Not found")

    def _receive_key(self) -> None:
        form = urllib.parse.parse_qs(self._body().decode("utf-8", "replace"))
        try:
            authorize_url = self.flow.receive_key(form.get("nonce", [""])[0], form.get("key", [""])[0])
        except ToolError as error:
            return self._page(400, _key_page(self.flow.nonce, str(error)))
        self.send_response(303)
        self.send_header("Location", authorize_url)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "same-origin")
        self.end_headers()

    def _receive_token(self) -> None:
        try:
            answer = json.loads(self._body())
            accepted = self.flow.accept(
                str(answer["nonce"]), str(answer.get("token") or ""), str(answer.get("error") or "")
            )
        except (ValueError, KeyError, TypeError):
            accepted = False
        self._reply(204 if accepted else 400, "text/plain", b"")

    def _body(self) -> bytes:
        length = min(int(self.headers.get("Content-Length") or 0), self.max_body_bytes)
        return self.rfile.read(length)

    def _page(self, code: int, page: str) -> None:
        self._reply(code, "text/html; charset=utf-8", page.encode())

    def _reply(self, code: int, content_type: str, body: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; "
            "form-action 'self' https://trello.com",
        )
        self.end_headers()
        self.wfile.write(body)


PAGE_STYLE = "font-family: sans-serif; margin: 3em; max-width: 36em"


def _key_page(nonce: str, problem: str) -> str:
    problem_line = f'<p style="color: #b00">{html.escape(problem)}</p>' if problem else ""
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>trello-extras sign-in</title></head>
<body style="{PAGE_STYLE}">
<h2>Sign in to trello-extras</h2>
<p>Paste your team's Trello app key. It's on the app's Trello Auth page at trello.com/power-ups/admin; whoever
manages the app can share it. It's saved on this computer for later sign-ins.</p>
{problem_line}
<form method="post" action="/key">
<input type="hidden" name="nonce" value="{html.escape(nonce)}">
<input type="password" name="key" autocomplete="off" autofocus size="40" placeholder="App key">
<button type="submit">Continue to Trello</button>
</form>
</body></html>
"""


def _callback_page(nonce: str) -> str:
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>trello-extras sign-in</title></head>
<body style="{PAGE_STYLE}">
<p id="status">Finishing sign-in...</p>
<script>
const answer = new URLSearchParams(location.hash.slice(1));
history.replaceState(null, "", location.pathname);
fetch("/token", {{
  method: "POST",
  headers: {{"Content-Type": "application/json"}},
  body: JSON.stringify({{nonce: {json.dumps(nonce)}, token: answer.get("token") || "",
                         error: answer.get("error") || ""}}),
}}).then(response => {{
  document.getElementById("status").textContent = response.ok && answer.get("token")
    ? "Signed in to trello-extras. You can close this tab."
    : "Sign-in didn't finish. Go back to Claude or the terminal for details.";
}});
</script>
</body></html>
"""
