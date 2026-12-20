import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from trello_extras import settings
from trello_extras.errors import ToolError, TrelloRefusal

ID_PATTERN = re.compile(r"^[A-Za-z0-9]{6,32}$")
USERNAME_PATTERN = re.compile(r"^[a-z0-9_]{3,100}$")


class Trello:
    answer_wait_seconds = 60
    refusal_codes = (401, 403, 404)
    max_retry_wait_seconds = 30
    shortest_redacted_value = 8

    def __init__(self, key: str, token: str) -> None:
        self.key = key
        self.token = token
        self._board_ids: set[str] | None = None
        self._allows_every_board = False

    @classmethod
    def signed_in(cls) -> "Trello":
        credentials = settings.load_credentials()
        return cls(credentials["key"], credentials["token"])

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json_body=None,
        data: bytes | None = None,
        content_type: str | None = None,
        raw: bool = False,
    ):
        url = settings.api_base() + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {
            "Authorization": f'OAuth oauth_consumer_key="{self.key}", oauth_token="{self.token}"',
            "Accept": "application/json",
            "User-Agent": f"trello-extras/{settings.version()}",
        }
        if json_body is not None:
            data = json.dumps(json_body).encode()
            content_type = "application/json"
        if content_type:
            headers["Content-Type"] = content_type
        for attempt in range(4):
            request = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with _OPENER.open(request, timeout=self.answer_wait_seconds) as response:
                    body = response.read()
                    if raw:
                        return body
                    return json.loads(body) if body else None
            except urllib.error.HTTPError as error:
                with error:
                    text = error.read().decode("utf-8", "replace")[:500]
                if 300 <= error.code < 400:
                    raise ToolError(
                        f"Trello answered with a redirect ({error.code}), which trello-extras never "
                        "follows, so the token stays with api.trello.com"
                    ) from None
                if error.code == 429 and attempt < 3:
                    time.sleep(self._retry_wait(error.headers.get("Retry-After"), attempt))
                    continue
                said = self._redact(f"Trello said {error.code}: {text.strip() or error.reason}")
                if error.code == 401:
                    said += ". The sign-in may be revoked or expired: run trello-extras login"
                raise TrelloRefusal(said, error.code) from None
            except urllib.error.URLError as error:
                raise ToolError(f"Could not reach Trello: {error.reason}") from None
            except TimeoutError:
                raise ToolError(f"Trello didn't answer within {self.answer_wait_seconds} seconds") from None
            except OSError as error:
                raise ToolError(f"The connection to Trello broke: {error}") from None
        raise ToolError("Trello kept rate-limiting the request")

    def card(self, card: str) -> dict:
        card_id = parse_id(card, "card")
        found = self._read_or_explain(
            f"/cards/{card_id}", "id,name,idBoard,idList,idMembers,pos,shortUrl,closed", f"card {card_id}"
        )
        self.check_board(found["idBoard"])
        return found

    def board(self, board: str) -> dict:
        found = self.find_board(board)
        self.check_board(found["id"])
        return found

    def find_board(self, board: str) -> dict:
        board_id = parse_id(board, "board")
        return self._read_or_explain(f"/boards/{board_id}", "id,name,url", f"board {board_id}")

    def check_board(self, board_id: str) -> None:
        self._load_allowed_boards()
        if not self._allows_every_board and board_id not in self._board_ids:
            raise ToolError(
                "trello-extras is not allowed to change that board. The user decides which boards are "
                f'allowed, under "boards" in {settings.config_path()}'
            )

    def member_id(self, member: str) -> str:
        value = str(member).strip()
        if value.startswith("ari:cloud:trello::"):
            return parse_plain_id(value, "member")
        name = "me" if value.lower() == "me" else value.lstrip("@")
        if name != "me" and not ID_PATTERN.match(name) and not USERNAME_PATTERN.match(name.lower()):
            raise ToolError(f"Not a valid Trello member: {member}")
        return self.request("GET", f"/members/{urllib.parse.quote(name)}", params={"fields": "id"})["id"]

    def me(self) -> dict:
        found = self.request("GET", "/members/me", params={"fields": "username,fullName"})
        return {"username": found.get("username"), "full_name": found.get("fullName")}

    def revoke_token(self) -> None:
        self.request("DELETE", f"/tokens/{urllib.parse.quote(self.token)}")

    def _load_allowed_boards(self) -> None:
        if self._board_ids is not None:
            return
        board_ids = set()
        for entry in settings.allowed_boards():
            if entry == "*":
                self._allows_every_board = True
                continue
            try:
                found = self.request("GET", f"/boards/{parse_id(entry, 'board')}", params={"fields": "id"})
            except TrelloRefusal as refusal:
                if refusal.code not in self.refusal_codes:
                    raise
                continue
            board_ids.add(found["id"])
        self._board_ids = board_ids

    def _read_or_explain(self, path: str, fields: str, what: str) -> dict:
        try:
            return self.request("GET", path, params={"fields": fields})
        except TrelloRefusal as refusal:
            if refusal.code not in self.refusal_codes:
                raise
        username = self.me()["username"]
        raise ToolError(
            f"Trello won't show {what} to {username}. Check that it exists and that {username} is a member of "
            "its board, or sign in as another account: trello-extras logout, then trello-extras login"
        )

    def _retry_wait(self, retry_after: str | None, attempt: int) -> float:
        wait = float(retry_after) if retry_after and retry_after.isdigit() else 2**attempt
        return min(wait, self.max_retry_wait_seconds)

    def _redact(self, text: str) -> str:
        for secret, label in ((self.token, "[token]"), (self.key, "[key]")):
            if len(secret) >= self.shortest_redacted_value:
                text = text.replace(secret, label)
        return text


def parse_id(value: str, kind: str) -> str:
    text = str(value).strip()
    if text.startswith("ari:cloud:trello::"):
        text = text.rsplit("/", 1)[-1]
    elif text.startswith(("https://trello.com/", "http://trello.com/")):
        parts = urllib.parse.urlparse(text).path.strip("/").split("/")
        expected_prefix = {"card": "c", "board": "b"}[kind]
        if len(parts) < 2 or parts[0] != expected_prefix:
            raise ToolError(f"Not a Trello {kind} URL: {value}")
        text = parts[1]
    if not ID_PATTERN.match(text):
        raise ToolError(f"Not a valid Trello {kind} id: {value}")
    return text


def parse_plain_id(value: str, what: str) -> str:
    text = str(value).strip()
    if text.startswith("ari:cloud:trello::"):
        text = text.rsplit("/", 1)[-1]
    if not ID_PATTERN.match(text):
        raise ToolError(f"Not a valid Trello {what} id: {value}")
    return text


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirects)
