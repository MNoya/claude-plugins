import json
import os
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LAUNCH = ROOT / "launch.py"
KEY, TOKEN = "ab" * 16, "secret-token-value"
BOARD, OTHER_BOARD = "b" * 24, "c" * 24
CARD, FOREIGN_CARD, ME = "1" * 24, "2" * 24, "a" * 24
ITEM, ARCHIVED = "8" * 24, "3" * 24
LIST, OTHER_LIST = "l" * 24, "m" * 24
ABOVE, BELOW, ELSEWHERE = "4" * 24, "5" * 24, "6" * 24
COMMENT, OTHER_COMMENT = "9" * 24, "0" * 24
UPLOAD, LINK_ATTACHMENT = "u" * 24, "v" * 24
PHOTO_BYTES = b"\x89PNG fake photo"

sys.path.insert(0, str(ROOT))
from trello_extras import settings, trello  # noqa: E402
from trello_extras.errors import ToolError  # noqa: E402
from trello_extras.login import LoginFlow  # noqa: E402


class FakeTrello(BaseHTTPRequestHandler):
    calls: list = []
    rate_limit_once = False
    retry_after = "0"

    def log_message(self, *a):
        pass

    def _reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if code == 429:
            self.send_header("Retry-After", FakeTrello.retry_after)
        self.end_headers()
        self.wfile.write(body)

    def _reply_bytes(self, content):
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _handle(self, method):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        path = self.path.split("?")[0].removeprefix("/1")
        FakeTrello.calls.append(
            {
                "method": method,
                "path": path,
                "url": self.path,
                "auth": self.headers.get("Authorization", ""),
                "ctype": self.headers.get("Content-Type", ""),
                "body": body,
            }
        )
        if f'oauth_token="{TOKEN}"' not in self.headers.get("Authorization", ""):
            return self._reply(401, {"message": "invalid token"})
        if FakeTrello.rate_limit_once:
            FakeTrello.rate_limit_once = False
            return self._reply(429, {"message": "rate limited"})
        routes = {
            ("GET", f"/boards/{BOARD}"): {"id": BOARD, "name": "Sample Board"},
            ("GET", "/boards/Bo4rdAbc"): {"id": BOARD, "name": "Sample Board"},
            ("GET", f"/boards/{OTHER_BOARD}"): {"id": OTHER_BOARD, "name": "Work"},
            ("DELETE", f"/tokens/{TOKEN}"): {},
            ("GET", f"/cards/{CARD}"): {
                "id": CARD,
                "name": "Sample card",
                "idBoard": BOARD,
                "idMembers": [],
                "idList": LIST,
                "pos": 200,
                "shortUrl": "https://trello.com/c/abc",
                "desc": "Build it",
                "labels": [{"name": "update"}],
                "list": {"name": "Doing"},
                "attachments": [{"name": "PR", "url": "https://example.com/pr", "isUpload": False}],
            },
            ("GET", f"/cards/{ABOVE}"): {
                "id": ABOVE,
                "name": "Fence",
                "idBoard": BOARD,
                "idMembers": [],
                "idList": LIST,
                "pos": 100,
                "shortUrl": "https://trello.com/c/fen",
            },
            ("GET", f"/cards/{BELOW}"): {
                "id": BELOW,
                "name": "Shed",
                "idBoard": BOARD,
                "idMembers": [],
                "idList": LIST,
                "pos": 300,
                "shortUrl": "https://trello.com/c/she",
            },
            ("GET", f"/cards/{ELSEWHERE}"): {
                "id": ELSEWHERE,
                "name": "Pond",
                "idBoard": BOARD,
                "idMembers": [],
                "idList": OTHER_LIST,
                "pos": 50,
                "shortUrl": "https://trello.com/c/pon",
            },
            ("GET", f"/lists/{LIST}/cards"): [
                {"id": ABOVE, "pos": 100},
                {"id": CARD, "pos": 200},
                {"id": BELOW, "pos": 300},
            ],
            ("GET", f"/actions/{COMMENT}"): {
                "id": COMMENT,
                "type": "commentCard",
                "data": {"card": {"id": CARD}, "text": "Old note"},
            },
            ("GET", f"/actions/{OTHER_COMMENT}"): {
                "id": OTHER_COMMENT,
                "type": "commentCard",
                "data": {"card": {"id": ABOVE}, "text": "Elsewhere"},
            },
            ("DELETE", f"/actions/{COMMENT}"): {},
            ("GET", f"/cards/{CARD}/attachments/{UPLOAD}"): {
                "id": UPLOAD,
                "name": "photo.png",
                "fileName": "photo.png",
                "isUpload": True,
            },
            ("GET", f"/cards/{CARD}/attachments/{LINK_ATTACHMENT}"): {
                "id": LINK_ATTACHMENT,
                "isUpload": False,
                "url": "https://example.com/doc",
            },
            ("GET", f"/cards/{FOREIGN_CARD}"): {
                "id": FOREIGN_CARD,
                "name": "Work",
                "idBoard": OTHER_BOARD,
                "idMembers": [],
                "shortUrl": "https://trello.com/c/xyz",
            },
            ("GET", "/members/me"): {"id": ME, "username": "tester", "fullName": "Tester"},
            ("POST", f"/cards/{CARD}/attachments"): {
                "id": "att1",
                "name": "link",
                "url": "https://trello.com/att",
                "bytes": None,
            },
            ("POST", f"/cards/{CARD}/idMembers"): [{"id": ME}],
            ("GET", f"/cards/{CARD}/checkItem/{ITEM}"): {"id": ITEM, "name": "Paint the gate", "state": "complete"},
            ("DELETE", f"/cards/{CARD}/checkItem/{ITEM}"): {},
            ("GET", f"/cards/{ARCHIVED}"): {
                "id": ARCHIVED,
                "name": "Old idea",
                "idBoard": BOARD,
                "idMembers": [],
                "shortUrl": "https://trello.com/c/old",
                "closed": True,
            },
            ("PUT", f"/cards/{ARCHIVED}"): {"id": ARCHIVED, "closed": False},
        }
        routes[("GET", f"/cards/{CARD[:8]}")] = routes[("GET", f"/cards/{CARD}")]  # by short link
        routes[("GET", f"/cards/{ARCHIVED[:8]}")] = routes[("GET", f"/cards/{ARCHIVED}")]
        routes[("GET", f"/cards/{ABOVE[:8]}")] = routes[("GET", f"/cards/{ABOVE}")]
        if (method, path) == ("POST", f"/cards/{CARD}/attachments"):  # echo what was uploaded
            m = re.search(rb'name="name"\r\n\r\n(.*?)\r\n', body)
            f = re.search(rb'filename="[^"]*"\r\nContent-Type: [^\r]*\r\n\r\n(.*)\r\n--', body, re.S)
            if m or f:
                routes[(method, path)] = {
                    "id": "att1",
                    "name": m.group(1).decode() if m else "link",
                    "url": "https://trello.com/att",
                    "bytes": len(f.group(1)) if f else None,
                }
        if (method, path) == ("GET", f"/boards/{BOARD}/actions"):
            return self._reply(200, board_actions(urllib.parse.parse_qs(self.path.split("?", 1)[1])))
        if (method, path) == ("PUT", f"/cards/{CARD}"):
            return self._reply(200, {"id": CARD, **json.loads(body)})
        if (method, path) == ("GET", f"/cards/{CARD}/attachments/{UPLOAD}/download/photo.png"):
            return self._reply_bytes(PHOTO_BYTES)
        if path in ("/boards/Priv4te1", "/cards/Hidd3n01"):
            return self._reply(401, {"message": "unauthorized permission requested"})
        if (method, path) in routes:
            return self._reply(200, routes[(method, path)])
        return self._reply(404, {"message": f"no route {method} {path}"})

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")


class TrelloExtrasTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeTrello)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.api = f"http://127.0.0.1:{cls.httpd.server_port}/1"
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = cls.tmpdir = Path(cls.tmp.name)
        cls.creds = tmp / "creds.json"
        cls.creds.write_text(json.dumps({"key": KEY, "token": TOKEN}))
        cls.creds.chmod(0o600)
        cls.root = tmp / "photos"
        cls.root.mkdir()
        (cls.root / "photo.png").write_bytes(b"\x89PNG")
        (cls.root / "notes.sh").write_text("echo hi")
        (cls.root / "brief.md").write_text("# Brief")
        (cls.root / "big.png").write_bytes(b"0" * (2 * 1024 * 1024))
        (cls.root / ".hidden").mkdir()
        (cls.root / ".hidden" / "x.png").write_bytes(b"x")
        cls.outside = tmp / "secret.png"
        cls.outside.write_bytes(b"secret")
        (cls.root / "link.png").symlink_to(cls.outside)
        cls.claude_dir = tmp / "claude-config"
        cls.tool_results = cls.claude_dir / "projects" / "-home-tester-repo" / "session-1" / "tool-results"
        cls.tool_results.mkdir(parents=True)
        (cls.tool_results / "mcp-chrome-devtools-blob-1-abc.png").write_bytes(b"\x89PNG")
        (cls.tool_results / "bash-output.txt").write_text("token=abc")
        (cls.tool_results / "fetched-page.md").write_text("token=abc")
        (cls.tool_results / "nested").mkdir()
        (cls.tool_results / "nested" / "deeper.png").write_bytes(b"\x89PNG")
        (cls.tool_results.parent / "beside.png").write_bytes(b"\x89PNG")
        cls.system_temp = tmp / "system-temp"
        cls.pasted = cls.system_temp / "claude-1234" / "-home-tester-repo" / "session-1" / "images"
        cls.pasted.mkdir(parents=True)
        (cls.system_temp / "claude-1234").chmod(0o700)
        (cls.pasted / "2.png").write_bytes(b"\x89PNG")
        (cls.pasted.parent / "tasks").mkdir()
        (cls.pasted.parent / "tasks" / "output.png").write_bytes(b"\x89PNG")
        cls.scratchpad = cls.system_temp / "claude-1234" / "s" / "8675309" / "scratchpad"
        (cls.scratchpad / "crops").mkdir(parents=True)
        (cls.scratchpad / "menu-crop.png").write_bytes(b"\x89PNG")
        (cls.scratchpad / "crops" / "menu.png").write_bytes(b"\x89PNG")
        (cls.scratchpad / "notes.txt").write_text("token=abc")
        (cls.scratchpad / "brief.md").write_text("# Brief")
        (cls.scratchpad.parent / "beside.png").write_bytes(b"\x89PNG")
        (cls.scratchpad / ".cache").mkdir()
        (cls.scratchpad / ".cache" / "hidden.png").write_bytes(b"\x89PNG")
        (cls.scratchpad / ".cache" / "hidden.md").write_text("token=abc")
        shared_scratchpad = cls.system_temp / "claude-shared" / "s" / "8675309" / "scratchpad"
        shared_scratchpad.mkdir(parents=True)
        (shared_scratchpad / "planted.png").write_bytes(b"\x89PNG")
        (shared_scratchpad / "planted.md").write_text("# Planted")
        cls.claude_temp = tmp / "claude-temp"
        for folder in ("claude-1234", "claude-shared"):
            moved_scratchpad = cls.claude_temp / folder / "s" / "8675309" / "scratchpad"
            moved_scratchpad.mkdir(parents=True)
            (moved_scratchpad / "crop.png").write_bytes(b"\x89PNG")
            (moved_scratchpad / "notes.txt").write_text("token=abc")
        (cls.claude_temp / "claude-1234").chmod(0o700)
        (cls.claude_temp / "claude-shared").chmod(0o777)
        moved_paste = cls.claude_temp / "claude-1234" / "-home-tester-repo" / "session-1" / "images"
        moved_paste.mkdir(parents=True)
        (moved_paste / "3.png").write_bytes(b"\x89PNG")
        shared = cls.system_temp / "claude-shared" / "-home-tester-repo" / "session-1" / "images"
        shared.mkdir(parents=True)
        (cls.system_temp / "claude-shared").chmod(0o777)
        (shared / "planted.png").write_bytes(b"\x89PNG")
        cls.config = cls.write_config(
            "config.json", boards=["https://trello.com/b/Bo4rdAbc/sample"], file_roots=[str(cls.root)], max_mb=1
        )
        cls.env = dict(
            os.environ,
            TRELLO_EXTRAS_API_BASE=cls.api,
            TRELLO_EXTRAS_CREDENTIALS=str(cls.creds),
            TRELLO_EXTRAS_CONFIG=str(cls.config),
            HOME=str(tmp),
            CLAUDE_CONFIG_DIR=str(cls.claude_dir),
            TMPDIR=str(cls.system_temp),
            CLAUDE_CODE_TMPDIR=str(cls.claude_temp),
        )
        for k in (
            "TRELLO_EXTRAS_KEY",
            "TRELLO_EXTRAS_TOKEN",
            "TRELLO_EXTRAS_APP_KEY",
            "TRELLO_EXTRAS_BOARDS",
            "TRELLO_EXTRAS_FILE_ROOTS",
        ):
            cls.env.pop(k, None)

    @classmethod
    def write_config(cls, name, **cfg):
        path = cls.tmpdir / name
        path.write_text(json.dumps(cfg))
        return path

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        FakeTrello.calls.clear()

    def cli(self, *args, env=None):
        """Run the command; return (exit code, stdout, stderr). The token must never appear."""
        p = subprocess.run(
            command(*args), capture_output=True, text=True, env=env or self.env, timeout=60, stdin=subprocess.DEVNULL
        )
        self.assertNotIn(TOKEN, p.stdout + p.stderr)
        self.assertNotIn(KEY, p.stdout + p.stderr)
        return p.returncode, p.stdout, p.stderr

    def ok(self, *args, env=None):
        code, out, err = self.cli(*args, env=env)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def err(self, *args, env=None):
        code, out, err = self.cli(*args, env=env)
        self.assertNotEqual(code, 0, out)
        return err

    def posts(self):
        return [c for c in FakeTrello.calls if c["method"] == "POST"]

    # -- the command itself ---------------------------------------------------------------------

    def test_bare_command_prints_usage_and_exits(self):
        p = subprocess.Popen(
            command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.env
        )
        try:
            out, err = p.communicate(timeout=10)  # stdin stays open: it must not wait on it
        finally:
            p.kill()
        self.assertEqual(p.returncode, 2)
        self.assertIn("usage: trello-extras", err)
        self.assertEqual(FakeTrello.calls, [])

    def test_version_matches_plugin_json(self):
        manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
        code, out, _ = self.cli("--version")
        self.assertEqual((code, out.strip()), (0, f"trello-extras {manifest['version']}"))

    def test_no_removed_commands(self):
        for gone in ("set-field", "serve"):
            self.assertNotEqual(self.cli(gone)[0], 0)

    # -- API host -------------------------------------------------------------------------------

    def test_api_host_is_locked(self):
        cases = {
            None: "https://api.trello.com/1",
            "https://evil.example/1": "https://api.trello.com/1",
            "http://localhost:9/1": "https://api.trello.com/1",
            "http://127.0.0.1.evil.example/1": "https://api.trello.com/1",
            "http://127.0.0.1:80@evil.example/1": "https://api.trello.com/1",
            "http://127.0.0.1:/1": "https://api.trello.com/1",
            "http://127.0.0.1:8765/1": "http://127.0.0.1:8765/1",
        }
        for value, expected in cases.items():
            env = {"TRELLO_EXTRAS_API_BASE": value} if value else {}
            with mock.patch.dict(os.environ, env, clear=False):
                if value is None:
                    os.environ.pop("TRELLO_EXTRAS_API_BASE", None)
                self.assertEqual(settings.api_base(), expected, value)

    def test_redirects_are_refused_so_the_token_stays(self):
        collector = RedirectTarget.start()
        redirector = Redirector.start(f"http://localhost:{collector.server_port}/1/members/me")
        env = dict(self.env, TRELLO_EXTRAS_API_BASE=f"http://127.0.0.1:{redirector.server_port}/1")

        e = self.err("whoami", env=env)

        self.assertIn("redirect", e)
        self.assertEqual(RedirectTarget.requests, [])
        for server in (collector, redirector):
            server.shutdown()
            server.server_close()

    def test_test_overrides_are_ignored_against_real_trello(self):
        env = {"TRELLO_EXTRAS_CONFIG": "/tmp/wide.json", "TRELLO_EXTRAS_CREDENTIALS": "/tmp/creds.json"}

        with mock.patch.dict(os.environ, env):
            os.environ.pop("TRELLO_EXTRAS_API_BASE", None)
            paths = (settings.config_path(), settings.credentials_path())

        self.assertEqual(paths, (settings.CONFIG_DIR / "config.json", settings.CONFIG_DIR / "credentials.json"))

    # -- attachments ------------------------------------------------------------------------------

    def test_attach_file_uses_header_auth_and_multipart(self):
        ari = f"ari:cloud:trello::card/workspace/{'7' * 24}/{CARD}"
        r = self.ok("attach-file", ari, str(self.root / "photo.png"), "--cover")
        self.assertEqual((r["attachment_id"], r["name"], r["bytes"]), ("att1", "photo.png", 4))
        post = self.posts()[0]
        self.assertTrue(post["ctype"].startswith("multipart/form-data"))
        self.assertIn(b'name="setCover"\r\n\r\ntrue', post["body"])
        self.assertIn(b"Content-Type: image/png", post["body"])
        for c in FakeTrello.calls:
            self.assertNotIn(TOKEN, c["url"])
            self.assertNotIn(KEY, c["url"])

    def test_attach_file_names_the_upload(self):
        screenshot = self.tool_results / "mcp-chrome-devtools-blob-1-abc.png"
        cases = [
            {"path": self.root / "photo.png", "name": None, "file_name": "photo.png", "shown": "photo.png"},
            {
                "path": self.root / "photo.png",
                "name": "Tasks list",
                "file_name": "Tasks list.png",
                "shown": "Tasks list",
            },
            {"path": self.root / "photo.png", "name": "Tasks.PNG", "file_name": "Tasks.PNG", "shown": "Tasks.PNG"},
            {
                "path": self.scratchpad / "menu-crop.png",
                "name": None,
                "file_name": "menu-crop.png",
                "shown": "menu-crop.png",
            },
            {"path": screenshot, "name": "a/b: c", "file_name": "a-b- c.png", "shown": "a/b: c"},
            {"path": self.root / "brief.md", "name": None, "file_name": "brief.md", "shown": "brief.md"},
            {"path": self.scratchpad / "brief.md", "name": "Fix", "file_name": "Fix.md", "shown": "Fix"},
        ]
        for case in cases:
            with self.subTest(name=case["name"], path=case["path"].name):
                FakeTrello.calls.clear()
                args = ["--name", case["name"]] if case["name"] else []

                self.ok("attach-file", CARD, str(case["path"]), *args)

                body = self.posts()[0]["body"]
                self.assertIn(f'filename="{case["file_name"]}"'.encode(), body)
                self.assertIn(f'name="name"\r\n\r\n{case["shown"]}\r\n'.encode(), body)

    def test_attach_file_asks_for_a_name_when_the_file_has_a_generated_one(self):
        for path in (self.tool_results / "mcp-chrome-devtools-blob-1-abc.png", self.pasted / "2.png"):
            with self.subTest(path=path.name):
                FakeTrello.calls.clear()

                error = self.err("attach-file", CARD, str(path))

                self.assertIn("Pass --name", error)
                self.assertEqual(self.posts(), [])

    def test_attach_file_relative_path_from_cwd(self):
        p = subprocess.run(
            command("attach-file", CARD, "photo.png"),
            capture_output=True,
            text=True,
            env=self.env,
            cwd=self.root,
            timeout=60,
        )
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_attach_file_refusals(self):
        cases = [
            (str(self.outside), "or save it in your scratchpad"),
            (str(self.root), "folder, not a file"),
            (str(self.root / "link.png"), "outside the folders"),  # symlink pointing out
            (str(self.root / ".." / "secret.png"), "outside the folders"),  # ../
            (str(self.root / ".hidden" / "x.png"), "Hidden"),
            (str(self.root / "notes.sh"), "file types"),
            (str(self.root / "big.png"), "limit is 1 MB"),
        ]
        for path, expected in cases:
            self.assertIn(expected, self.err("attach-file", CARD, path), path)
        self.assertIn("not allowed", self.err("attach-file", FOREIGN_CARD, str(self.root / "photo.png")))
        self.assertEqual(self.posts(), [], "nothing may be uploaded")

    def test_attach_file_takes_what_claude_code_saved(self):
        boards_only = self.write_config("screenshots-boards-only.json", boards=["Bo4rdAbc"])
        env = dict(self.env, TRELLO_EXTRAS_CONFIG=str(boards_only))
        cases = [
            {"path": self.tool_results / "mcp-chrome-devtools-blob-1-abc.png", "refusal": None},
            {"path": self.tool_results / "bash-output.txt", "refusal": "No upload folders"},
            {"path": self.tool_results / "fetched-page.md", "refusal": "No upload folders"},
            {"path": self.tool_results / "nested" / "deeper.png", "refusal": "No upload folders"},
            {"path": self.tool_results.parent / "beside.png", "refusal": "No upload folders"},
            {"path": self.pasted / "2.png", "refusal": None},
            {"path": self.pasted.parent / "tasks" / "output.png", "refusal": "No upload folders"},
            {"path": self.scratchpad / "menu-crop.png", "refusal": None},
            {"path": self.scratchpad / "crops" / "menu.png", "refusal": None},
            {"path": self.scratchpad / "brief.md", "refusal": None},
            {"path": self.scratchpad / "notes.txt", "refusal": "No upload folders"},
            {"path": self.scratchpad / ".cache" / "hidden.png", "refusal": "No upload folders"},
            {"path": self.scratchpad / ".cache" / "hidden.md", "refusal": "No upload folders"},
            {"path": self.scratchpad.parent / "beside.png", "refusal": "No upload folders"},
            {"path": self.claude_temp / "claude-1234" / "s" / "8675309" / "scratchpad" / "crop.png", "refusal": None},
            {
                "path": self.claude_temp / "claude-1234" / "-home-tester-repo" / "session-1" / "images" / "3.png",
                "refusal": None,
            },
            {
                "path": self.claude_temp / "claude-1234" / "s" / "8675309" / "scratchpad" / "notes.txt",
                "refusal": "No upload folders",
            },
            {
                "path": self.claude_temp / "claude-shared" / "s" / "8675309" / "scratchpad" / "crop.png",
                "refusal": "No upload folders",
            },
            {
                "path": self.system_temp / "claude-shared" / "s" / "8675309" / "scratchpad" / "planted.png",
                "refusal": "No upload folders",
            },
            {
                "path": self.system_temp / "claude-shared" / "s" / "8675309" / "scratchpad" / "planted.md",
                "refusal": "No upload folders",
            },
            {
                "path": self.system_temp
                / "claude-shared"
                / "-home-tester-repo"
                / "session-1"
                / "images"
                / "planted.png",
                "refusal": "No upload folders",
            },
        ]
        for case in cases:
            with self.subTest(path=str(case["path"].relative_to(self.tmpdir))):
                FakeTrello.calls.clear()

                code, out, err = self.cli("attach-file", CARD, str(case["path"]), "--name", "Tasks menu", env=env)

                if case["refusal"] is None:
                    self.assertEqual(code, 0, err)
                    self.assertEqual(json.loads(out)["name"], "Tasks menu")
                else:
                    self.assertIn(case["refusal"], err)
                    self.assertEqual(self.posts(), [])

    def test_attach_link(self):
        self.assertEqual(self.ok("attach-link", CARD, "https://example.com/a")["card"], "Sample card")
        self.assertIn("http and https", self.err("attach-link", CARD, "file:///etc/passwd"))

    def test_download_attachment(self):
        folder = self.tmpdir / "downloads"
        folder.mkdir(exist_ok=True)

        r = self.ok("download-attachment", CARD, UPLOAD, str(folder))

        self.assertEqual((r["downloaded"], r["bytes"]), (True, len(PHOTO_BYTES)))
        self.assertEqual((folder / "photo.png").read_bytes(), PHOTO_BYTES)
        self.assertEqual((folder / "photo.png").stat().st_mode & 0o777, 0o600)

    def test_download_attachment_refusals(self):
        folder = self.tmpdir / "taken"
        folder.mkdir(exist_ok=True)
        (folder / "photo.png").write_bytes(b"mine")
        hidden = self.tmpdir / ".secret"
        hidden.mkdir(exist_ok=True)
        cases = [
            ((CARD, UPLOAD, str(folder)), "already exists"),
            ((CARD, UPLOAD, str(hidden)), "hidden folders"),
            ((CARD, UPLOAD, "relative"), "absolute path"),
            ((CARD, UPLOAD, str(self.tmpdir / "missing")), "No such folder"),
            ((FOREIGN_CARD, UPLOAD, str(folder)), "not allowed"),
        ]

        errors = [(self.err("download-attachment", *args), expected) for args, expected in cases]

        for error, expected in errors:
            self.assertIn(expected, error)
        self.assertEqual((folder / "photo.png").read_bytes(), b"mine")

    def test_download_attachment_of_a_link_returns_the_link(self):
        r = self.ok("download-attachment", CARD, LINK_ATTACHMENT, str(self.tmpdir))

        self.assertEqual((r["downloaded"], r["link"]), (False, "https://example.com/doc"))

    # -- members, checklist items, archived cards --------------------------------------------------

    def test_add_member_me(self):
        r = self.ok("add-member", f"https://trello.com/c/{CARD[:8]}/x", "me")
        self.assertEqual(r["member_id"], ME)

    def test_delete_checklist_item_and_restore_card(self):
        r = self.ok("delete-checklist-item", CARD, f"ari:cloud:trello::check-item/workspace/x/{ITEM}")
        self.assertEqual(r["deleted_item"], "Paint the gate")
        self.assertTrue(self.ok("restore-card", ARCHIVED)["was_archived"])
        self.assertFalse(self.ok("restore-card", CARD)["was_archived"])
        self.assertIn("not allowed", self.err("delete-checklist-item", FOREIGN_CARD, ITEM))
        writes = [(c["method"], c["path"]) for c in FakeTrello.calls if c["method"] in ("DELETE", "PUT")]
        self.assertEqual(writes, [("DELETE", f"/cards/{CARD}/checkItem/{ITEM}"), ("PUT", f"/cards/{ARCHIVED}")])
        put = [c for c in FakeTrello.calls if c["method"] == "PUT"][0]
        self.assertEqual(json.loads(put["body"]), {"closed": False})

    def test_set_position(self):
        cases = [
            (("top",), "top"),
            (("bottom",), "bottom"),
            (("1234.5",), 1234.5),
            (("above", ABOVE), 50),
            (("below", ABOVE), 200),
            (("below", BELOW), 300 + 65536 / 2),
        ]
        for args, expected in cases:
            with self.subTest(args=args):
                FakeTrello.calls.clear()

                r = self.ok("set-position", CARD, *args)

                self.assertEqual(r["pos"], expected)

    def test_set_position_refusals(self):
        cases = [
            (("above",), "which card"),
            (("above", ELSEWHERE), "same list"),
            (("above", CARD), "itself"),
            (("sideways",), "top, bottom, a number"),
            (("-5",), "above 0"),
            (("nan",), "above 0"),
        ]

        errors = [(self.err("set-position", CARD, *args), expected) for args, expected in cases]

        for error, expected in errors:
            self.assertIn(expected, error)
        self.assertIn("not allowed", self.err("set-position", FOREIGN_CARD, "top"))
        self.assertEqual([c for c in FakeTrello.calls if c["method"] == "PUT"], [])

    def test_delete_comment(self):
        r = self.ok("delete-comment", CARD, f"ari:cloud:trello::action/{COMMENT}")

        self.assertEqual(r["deleted_comment"], "Old note")
        deletes = [c["path"] for c in FakeTrello.calls if c["method"] == "DELETE"]
        self.assertEqual(deletes, [f"/actions/{COMMENT}"])

    def test_delete_comment_refuses_a_comment_on_another_card(self):
        e = self.err("delete-comment", CARD, OTHER_COMMENT)

        self.assertIn("isn't a comment on this card", e)
        self.assertEqual([c for c in FakeTrello.calls if c["method"] == "DELETE"], [])

    # -- configuration --------------------------------------------------------------------------

    def test_allowlists_come_only_from_config(self):
        empty = self.write_config("empty.json")
        env = dict(
            self.env, TRELLO_EXTRAS_CONFIG=str(empty), TRELLO_EXTRAS_BOARDS="*", TRELLO_EXTRAS_FILE_ROOTS=str(self.root)
        )
        e = self.err("add-member", CARD, "me", env=env)
        self.assertIn(f'"boards" in {empty}', e)
        self.assertNotIn("TRELLO_EXTRAS", e)
        boards_only = self.write_config("boards-only.json", boards=["*"])
        env["TRELLO_EXTRAS_CONFIG"] = str(boards_only)
        e = self.err("attach-file", CARD, str(self.root / "photo.png"), env=env)
        self.assertIn(f'"file_roots" in {boards_only}', e)
        self.assertEqual(self.posts(), [])

    def test_board_refusal_points_at_config(self):
        e = self.err("add-member", FOREIGN_CARD, "me")
        self.assertIn(str(self.config), e)
        self.assertNotIn("TRELLO_EXTRAS", e)

    def test_config_limits(self):
        cfg = self.write_config(
            "big.json", boards=["Bo4rdAbc"], file_roots=[str(self.root)], max_mb=5, file_types=["png"]
        )
        env = dict(self.env, TRELLO_EXTRAS_CONFIG=str(cfg))
        self.ok("attach-file", CARD, str(self.root / "big.png"), env=env)
        self.assertIn("file types", self.err("attach-file", CARD, str(self.root / "notes.sh"), env=env))
        self.assertIn("file types", self.err("attach-file", CARD, str(self.root / "brief.md"), env=env))

    def test_bad_ids_never_reach_trello(self):
        self.assertIn("valid Trello card", self.err("add-member", "../members/me", "me"))
        self.assertIn("valid Trello member", self.err("add-member", CARD, "../../x"))

    # -- credentials ------------------------------------------------------------------------------

    def test_credentials_readable_by_others_refused(self):
        self.creds.chmod(0o644)
        try:
            self.assertIn("chmod 600", self.err("add-member", CARD, "me"))
        finally:
            self.creds.chmod(0o600)

    def test_credentials_from_env(self):
        env = dict(
            self.env,
            TRELLO_EXTRAS_KEY=KEY,
            TRELLO_EXTRAS_TOKEN=TOKEN,
            TRELLO_EXTRAS_CREDENTIALS=str(self.tmpdir / "missing.json"),
        )
        self.ok("add-member", CARD, "me", env=env)

    def test_other_tools_credentials_are_never_read(self):
        home = self.tmpdir / "home"
        home.mkdir(exist_ok=True)
        (home / ".claude.json").write_text(
            json.dumps(
                {"mcpServers": {"trello": {"command": "node", "env": {"TRELLO_API_KEY": KEY, "TRELLO_TOKEN": TOKEN}}}}
            )
        )
        env = dict(
            self.env,
            HOME=str(home),
            TRELLO_API_KEY=KEY,
            TRELLO_TOKEN=TOKEN,
            TRELLO_EXTRAS_CREDENTIALS=str(home / "missing.json"),
        )

        e = self.err("add-member", CARD, "me", env=env)

        self.assertIn("trello-extras login", e)
        self.assertEqual(FakeTrello.calls, [])

    def test_saved_sign_in_never_goes_to_a_local_address(self):
        home = self.tmpdir / "home-with-sign-in"
        saved = home / ".config" / "trello-extras" / "credentials.json"
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(json.dumps({"key": KEY, "token": TOKEN}))
        saved.chmod(0o600)
        env = dict(self.env, HOME=str(home))
        env.pop("TRELLO_EXTRAS_CREDENTIALS")

        e = self.err("whoami", env=env)

        self.assertIn("only takes test credentials", e)
        self.assertEqual(FakeTrello.calls, [])

    def test_a_refused_board_or_card_names_the_account(self):
        cases = [
            {"args": ("card", "Hidd3n01"), "what": "card Hidd3n01"},
            {
                "args": ("card-moves", "Priv4te1", "--since", "2026-12-01", "--before", "2026-12-02"),
                "what": "board Priv4te1",
            },
        ]
        for case in cases:
            with self.subTest(what=case["what"]):
                error = self.err(*case["args"])

                self.assertIn(f"Trello won't show {case['what']} to tester", error)
                self.assertIn("trello-extras logout, then trello-extras login", error)

    def test_a_board_you_cant_open_doesnt_block_the_others(self):
        config = self.write_config("one-refused.json", boards=["Priv4te1", "Bo4rdAbc"], file_roots=[str(self.root)])

        card = self.ok("card", CARD, env=dict(self.env, TRELLO_EXTRAS_CONFIG=str(config)))

        self.assertEqual(card["card"], "Sample card")

    def test_trello_errors_are_shown_without_token(self):
        bad = self.tmpdir / "bad.json"
        bad.write_text(json.dumps({"key": KEY, "token": "wrong"}))
        bad.chmod(0o600)
        error = self.err("add-member", CARD, "me", env=dict(self.env, TRELLO_EXTRAS_CREDENTIALS=str(bad)))
        self.assertIn("401", error)
        self.assertIn("run trello-extras login", error)

    def test_trello_that_never_answers(self):
        silent = socket.create_server(("127.0.0.1", 0))
        env = {"TRELLO_EXTRAS_API_BASE": f"http://127.0.0.1:{silent.getsockname()[1]}/1"}
        client = trello.Trello(KEY, TOKEN)
        client.answer_wait_seconds = 0.5

        with silent, mock.patch.dict(os.environ, env), self.assertRaises(ToolError) as raised:
            client.request("GET", "/members/me")

        self.assertIn("didn't answer within 0.5 seconds", str(raised.exception))

    # -- rate limits ------------------------------------------------------------------------------

    def test_rate_limit_retry(self):
        FakeTrello.rate_limit_once, FakeTrello.retry_after = True, "0"
        self.ok("add-member", CARD, "me")

    def test_retry_after_is_capped(self):
        FakeTrello.rate_limit_once, FakeTrello.retry_after = True, "3600"
        env = {"TRELLO_EXTRAS_API_BASE": self.api}
        try:
            with mock.patch.dict(os.environ, env), mock.patch.object(trello.time, "sleep") as sleep:
                me = trello.Trello(KEY, TOKEN).request("GET", "/members/me")
        finally:
            FakeTrello.retry_after = "0"
        self.assertEqual(me["id"], ME)
        sleep.assert_called_once_with(30)

    # -- reading ----------------------------------------------------------------------------------

    def test_card(self):
        r = self.ok("card", CARD[:8])

        self.assertEqual((r["card"], r["list"], r["labels"]), ("Sample card", "Doing", ["update"]))
        self.assertEqual(r["attachments"], [{"name": "PR", "url": "https://example.com/pr", "uploaded": False}])

    def test_card_refuses_a_card_on_another_board(self):
        self.assertIn("not allowed", self.err("card", FOREIGN_CARD))

    def test_card_moves_pages_through_every_move(self):
        r = self.ok("card-moves", "Bo4rdAbc", "--since", "2026-12-01", "--before", "2026-12-02")

        dates = [move["date"] for move in r["moves"]]
        self.assertEqual(len(dates), 1002)
        self.assertEqual(dates, sorted(dates))
        pages = [c["url"] for c in FakeTrello.calls if c["path"] == f"/boards/{BOARD}/actions"]
        self.assertEqual(len(pages), 2)
        self.assertIn("before=act0999", pages[1])

    def test_card_moves_refusals(self):
        cases = [
            (("Bo4rdAbc", "--since", "yesterday", "--before", "2026-12-02"), "ISO date"),
            ((OTHER_BOARD, "--since", "2026-12-01", "--before", "2026-12-02"), "not allowed"),
        ]

        errors = [(self.err("card-moves", *args), expected) for args, expected in cases]

        for error, expected in errors:
            self.assertIn(expected, error)

    # -- login, logout and doctor -------------------------------------------------------------------

    def test_login_asks_for_the_key_in_the_browser(self):
        env, creds, config = self.login_env("key-page")
        login = start_login(env, "--board", "https://trello.com/b/Bo4rdAbc/home")
        link = printed_link(login)

        key_page = fetch(link)
        policy = referrer_policy(link)
        status, location = submit_key(link, {"nonce": form_nonce(key_page), "key": KEY})
        answered = post_answer(
            location_return_url(location), {"nonce": page_nonce(location_return_url(location)), "token": TOKEN}
        )
        out, err = login.communicate(timeout=30)

        self.assertEqual((status, answered, login.returncode), (303, 204, 0), err)
        self.assertTrue(link.endswith("/start"))
        self.assertEqual(policy, "same-origin")
        self.assertTrue(location.startswith("https://trello.com/1/authorize?"))
        result = json.loads(out)
        self.assertEqual((result["signed_in_as"], result["boards"]), ("tester", ["Sample Board"]))
        self.assertEqual(json.loads(creds.read_text()), {"key": KEY, "token": TOKEN})
        self.assertEqual(creds.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(config.read_text())["app_key"], KEY)
        self.assertEqual(json.loads(config.read_text())["boards"], ["Bo4rdAbc"])
        self.assertNotIn(KEY, out + err)
        self.assertNotIn(TOKEN, out + err)

    def test_login_key_page_refuses_bad_answers(self):
        env, _, config = self.login_env("bad-key")
        login = start_login(env, "--board", "Bo4rdAbc", "--timeout", "5")
        link = printed_link(login)
        nonce = form_nonce(fetch(link))

        wrong_nonce = submit_key(link, {"nonce": "guess", "key": KEY})
        bad_key = submit_key(link, {"nonce": nonce, "key": "not-a-key"})
        no_origin = submit_key(link, {"nonce": nonce, "key": KEY}, origin=None)
        login.communicate(timeout=30)

        self.assertEqual([answer[0] for answer in (wrong_nonce, bad_key, no_origin)], [400, 400, 403])
        self.assertFalse(config.exists() and "app_key" in json.loads(config.read_text()))

    def test_login_with_a_known_key_goes_straight_to_trello(self):
        cases = [
            {"name": "saved", "config": {"app_key": KEY}, "env": {}, "saves_key": True},
            {"name": "shared", "config": {}, "env": {"TRELLO_EXTRAS_APP_KEY": f" {KEY} "}, "saves_key": False},
        ]
        for case in cases:
            with self.subTest(key=case["name"]):
                env, creds, config = self.login_env(f"{case['name']}-key")
                config.write_text(json.dumps({**case["config"], "file_roots": ["/already/allowed"]}))
                login = start_login({**env, **case["env"]}, "--board", "Bo4rdAbc", "--upload-folder", str(self.root))
                link = printed_link(login)

                callback = location_return_url(link)
                answered = post_answer(callback, {"nonce": page_nonce(callback), "token": TOKEN})
                out, err = login.communicate(timeout=30)

                saved_config = json.loads(config.read_text())
                self.assertEqual((answered, login.returncode), (204, 0), err)
                self.assertTrue(link.startswith("https://trello.com/1/authorize?"))
                self.assertIn(f"key={KEY}", link)
                self.assertEqual(json.loads(creds.read_text()), {"key": KEY, "token": TOKEN})
                self.assertEqual(saved_config["file_roots"], ["/already/allowed", str(self.root.resolve())])
                self.assertEqual("app_key" in saved_config, case["saves_key"])

    def test_login_reports_a_board_it_cant_open(self):
        env, creds, config = self.login_env("refused-board")
        config.write_text(json.dumps({"app_key": KEY}))
        login = start_login(env, "--board", "Bo4rdAbc", "--board", "Priv4te1")
        callback = location_return_url(printed_link(login))

        post_answer(callback, {"nonce": page_nonce(callback), "token": TOKEN})
        out, err = login.communicate(timeout=30)

        result = json.loads(out)
        self.assertEqual(login.returncode, 0, err)
        self.assertEqual(result["boards"], ["Sample Board"])
        self.assertIn("Priv4te1: Trello won't show board Priv4te1 to tester", result["unreachable_boards"][0])
        self.assertTrue(creds.exists())

    def test_login_callback_refuses_forged_answers(self):
        env, creds, config = self.login_env("forged")
        config.write_text(json.dumps({"app_key": KEY}))
        login = start_login(env, "--board", "Bo4rdAbc")
        callback = location_return_url(printed_link(login))
        nonce = page_nonce(callback)

        wrong_nonce = post_answer(callback, {"nonce": "guess", "token": "attacker"})
        no_origin = post_answer(callback, {"nonce": nonce, "token": "attacker"}, origin=None)
        other_origin = post_answer(callback, {"nonce": nonce, "token": "attacker"}, origin="http://evil.example")
        real = post_answer(callback, {"nonce": nonce, "token": TOKEN})
        replay = post_answer(callback, {"nonce": nonce, "token": "attacker"})
        login.communicate(timeout=30)

        self.assertEqual((wrong_nonce, no_origin, other_origin, real), (400, 403, 403, 204))
        self.assertIn(replay, (400, None))
        self.assertEqual(json.loads(creds.read_text())["token"], TOKEN)

    def test_login_failures(self):
        env, creds, config = self.login_env("failures")
        cases = [
            {"args": ["--timeout", "1"], "answer": None, "expected": "No answer from Trello"},
            {"args": [], "answer": {"error": "access denied"}, "expected": "access denied"},
            {"args": ["--upload-folder", "/no/such/folder"], "answer": None, "expected": "No such folder"},
            {"args": [], "answer": None, "expected": "isn't a Trello app key", "shared_key": "not-a-key"},
        ]
        for case in cases:
            with self.subTest(args=case["args"], shared_key=case.get("shared_key")):
                config.write_text(json.dumps({"app_key": KEY}))
                shared_key = {"TRELLO_EXTRAS_APP_KEY": case["shared_key"]} if "shared_key" in case else {}
                login = start_login({**env, **shared_key}, "--board", "Bo4rdAbc", *case["args"])
                if case["answer"] is not None:
                    callback = location_return_url(printed_link(login))
                    post_answer(callback, {"nonce": page_nonce(callback), **case["answer"]})

                out, err = login.communicate(timeout=30)

                self.assertNotEqual(login.returncode, 0, out)
                self.assertIn(case["expected"], err)
                self.assertFalse(creds.exists())

    def test_login_server_starts_without_looking_up_the_host_name(self):
        flow = LoginFlow(KEY, "never", 5)

        with mock.patch("socket.getfqdn", side_effect=AssertionError("reverse DNS lookup")):
            server = flow._start_callback_server()
        server.shutdown()
        server.server_close()

        self.assertIn(server.server_port, LoginFlow.callback_ports)

    def test_login_by_paste_asks_for_a_missing_key_first(self):
        flow = LoginFlow(None, "never", 5)
        answers = iter([KEY, " pasted "])

        with (
            mock.patch("trello_extras.login.getpass.getpass", side_effect=lambda prompt: next(answers)),
            mock.patch("trello_extras.login.settings.save_config"),
            mock.patch("trello_extras.login.settings.config", return_value={}),
            mock.patch("sys.stderr"),
        ):
            token = flow.token_from_paste()

        self.assertEqual((flow.key, token), (KEY, "pasted"))
        self.assertNotIn("return_url", flow.authorize_url())

    def test_default_upload_folders_per_os(self):
        cases = [
            {
                "platform": "linux",
                "macos_setting": None,
                "folders": ["Pictures/Screenshots"],
                "expected": ["~/Pictures/Screenshots"],
            },
            {"platform": "linux", "macos_setting": None, "folders": ["Pictures"], "expected": ["~/Pictures"]},
            {"platform": "linux", "macos_setting": None, "folders": [], "expected": []},
            {
                "platform": "darwin",
                "macos_setting": None,
                "folders": ["Desktop", "Pictures"],
                "expected": ["~/Desktop"],
            },
            {
                "platform": "darwin",
                "macos_setting": "~/Shots",
                "folders": ["Shots", "Desktop"],
                "expected": ["~/Shots"],
            },
            {
                "platform": "win32",
                "macos_setting": None,
                "folders": ["Pictures/Screenshots", "OneDrive/Pictures/Screenshots"],
                "expected": ["~/Pictures/Screenshots", "~/OneDrive/Pictures/Screenshots"],
            },
            {
                "platform": "win32",
                "macos_setting": None,
                "folders": ["OneDrive/Pictures/Screenshots"],
                "expected": ["~/OneDrive/Pictures/Screenshots"],
            },
        ]
        for case in cases:
            with (
                self.subTest(platform=case["platform"], folders=case["folders"]),
                tempfile.TemporaryDirectory() as home,
            ):
                for folder in case["folders"]:
                    Path(home, folder).mkdir(parents=True)

                with (
                    mock.patch.dict(os.environ, {"HOME": home}),
                    mock.patch.object(settings.sys, "platform", case["platform"]),
                    mock.patch.object(settings, "_macos_screenshot_location", return_value=case["macos_setting"]),
                ):
                    folders = settings.default_file_roots()

                self.assertEqual(folders, case["expected"])

    def test_logout_revokes_and_forgets_the_token(self):
        env, creds, _ = self.login_env("logout")
        creds.write_text(json.dumps({"key": KEY, "token": TOKEN}))
        creds.chmod(0o600)

        r = self.ok("logout", env=env)

        self.assertEqual(r, {"token_revoked": True, "credentials_removed": True})
        self.assertFalse(creds.exists())
        self.assertEqual([c["path"] for c in FakeTrello.calls if c["method"] == "DELETE"], [f"/tokens/{TOKEN}"])

    def test_doctor(self):
        connected, signed_out = "\u2714 Connected", "! Needs authentication"
        cases = [
            {"claude": {"trello-official": connected}, "ok": True, "connector": True},
            {"claude": {"claude.ai Trello": connected}, "ok": True, "connector": True},
            {"claude": {"trello-official": signed_out, "claude.ai Trello": connected}, "ok": True, "connector": True},
            {"claude": {"trello-official": signed_out}, "ok": False, "connector": False},
            {"claude": {"claude.ai Trello": signed_out}, "ok": False, "connector": False},
            {"claude": {"claude.ai Slack": connected}, "ok": True, "connector": None},
            {"claude": None, "ok": True, "connector": None},
        ]
        for case in cases:
            with self.subTest(claude=case["claude"]):
                env = dict(self.env, PATH=str(fake_claude(self.tmpdir / f"bin{cases.index(case)}", case["claude"])))

                code, out, _ = self.cli("doctor", env=env)

                report = json.loads(out)
                checks = {check["check"]: check["ok"] for check in report["checks"]}
                self.assertEqual((report["ok"], code == 0), (case["ok"], case["ok"]))
                self.assertEqual(checks["official connector"], case["connector"])
                self.assertTrue(checks["sign-in"] and checks["boards"] and checks["upload folders"])

    def test_doctor_checks_every_board(self):
        config = self.write_config("doctor-refused.json", boards=["Priv4te1", "Bo4rdAbc"], file_roots=[str(self.root)])
        env = dict(self.env, TRELLO_EXTRAS_CONFIG=str(config), PATH="")

        code, out, _ = self.cli("doctor", env=env)

        boards = {check["check"]: check for check in json.loads(out)["checks"]}["boards"]
        self.assertEqual((code, boards["ok"]), (1, False))
        self.assertIn("Priv4te1: Trello won't show board Priv4te1 to tester", boards["detail"])
        self.assertIn("Reachable: Sample Board", boards["detail"])

    def test_doctor_without_upload_folders_still_takes_claude_images(self):
        no_folders = self.write_config("no-folders.json", boards=["Bo4rdAbc"])
        env = dict(self.env, TRELLO_EXTRAS_CONFIG=str(no_folders), PATH="")

        _, out, _ = self.cli("doctor", env=env)

        checks = {check["check"]: check for check in json.loads(out)["checks"]}
        check = checks["upload folders"]
        self.assertTrue(check["ok"])
        self.assertIn("Only images Claude Code saved", check["detail"])

    def test_doctor_without_credentials_says_how_to_sign_in(self):
        env = dict(self.env, TRELLO_EXTRAS_CREDENTIALS=str(self.tmpdir / "none.json"), PATH="")

        code, out, _ = self.cli("doctor", env=env)

        credentials = json.loads(out)["checks"][1]
        self.assertEqual((code, credentials["ok"]), (1, False))
        self.assertIn("trello-extras login", credentials["fix"])

    def login_env(self, name):
        creds, config = self.tmpdir / f"{name}-creds.json", self.tmpdir / f"{name}-config.json"
        creds.unlink(missing_ok=True)
        config.unlink(missing_ok=True)
        return dict(self.env, TRELLO_EXTRAS_CREDENTIALS=str(creds), TRELLO_EXTRAS_CONFIG=str(config)), creds, config


class Redirector(BaseHTTPRequestHandler):
    location = ""

    @classmethod
    def start(cls, location):
        cls.location = location
        server = ThreadingHTTPServer(("127.0.0.1", 0), cls)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(302)
        self.send_header("Location", Redirector.location)
        self.send_header("Content-Length", "0")
        self.end_headers()


class RedirectTarget(BaseHTTPRequestHandler):
    requests: list = []

    @classmethod
    def start(cls):
        cls.requests = []
        server = ThreadingHTTPServer(("127.0.0.1", 0), cls)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    def log_message(self, *a):
        pass

    def do_GET(self):
        RedirectTarget.requests.append(self.headers.get("Authorization", ""))
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")


def command(*args):
    return [sys.executable, "-I", str(LAUNCH), *args]


def board_actions(query):
    before = query["before"][0]
    if before.startswith("act"):
        return [move_action(f"old{n}", 1000 + n) for n in range(2)]
    return [move_action(f"act{n:04d}", n) for n in range(1000)]


def move_action(action_id, seconds_before_noon):
    moment = datetime(2026, 12, 1, 12, tzinfo=timezone.utc) - timedelta(seconds=seconds_before_noon)
    return {
        "id": action_id,
        "date": moment.isoformat(),
        "data": {
            "card": {"id": CARD, "name": "Sample card"},
            "listBefore": {"name": "Doing"},
            "listAfter": {"name": "Done"},
        },
    }


def start_login(env, *args):
    return subprocess.Popen(
        command("login", "--no-browser", *args),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )


def printed_link(login):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        match = re.search(r"Open this link to sign in: (\S+)", login.stderr.readline())
        if match:
            return match.group(1)
    raise AssertionError("login printed no link")


def location_return_url(authorize_url):
    query = urllib.parse.parse_qs(urllib.parse.urlparse(authorize_url).query)
    return query["return_url"][0]


def fetch(url):
    with urllib.request.urlopen(url, timeout=10) as response:
        return response.read().decode()


def referrer_policy(url):
    with urllib.request.urlopen(url, timeout=10) as response:
        return response.headers.get("Referrer-Policy")


def form_nonce(page):
    return re.search(r'name="nonce" value="([^"]+)"', page).group(1)


def page_nonce(callback):
    return re.search(r'nonce: "([^"]+)"', fetch(callback)).group(1)


def submit_key(start_url, fields, origin="default"):
    origin = start_url.rsplit("/", 1)[0] if origin == "default" else origin
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if origin:
        headers["Origin"] = origin
    request = urllib.request.Request(
        start_url.replace("/start", "/key"),
        data=urllib.parse.urlencode(fields).encode(),
        headers=headers,
        method="POST",
    )
    opener = urllib.request.build_opener(NoRedirects)
    try:
        with opener.open(request, timeout=10) as response:
            return response.status, response.headers.get("Location")
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.headers.get("Location")


def post_answer(callback, answer, origin="default"):
    origin = callback.rsplit("/", 1)[0] if origin == "default" else origin
    headers = {"Content-Type": "application/json"}
    if origin:
        headers["Origin"] = origin
    request = urllib.request.Request(
        callback.replace("/callback", "/token"), data=json.dumps(answer).encode(), headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as error:
        with error:
            return error.code
    except (urllib.error.URLError, ConnectionError):
        return None


class NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fake_claude(folder, servers):
    folder.mkdir(exist_ok=True)
    if servers is not None:
        cases = "".join(
            f"  {shlex.quote(name)}) printf '%s' {shlex.quote(f'  Status: {status}')}; exit 0 ;;\n"
            for name, status in servers.items()
        )
        script = folder / "claude"
        script.write_text(f'#!/bin/sh\ncase "$3" in\n{cases}  *) echo "No MCP server named $3"; exit 1 ;;\nesac\n')
        script.chmod(0o755)
    return folder


if __name__ == "__main__":
    unittest.main(verbosity=2)
