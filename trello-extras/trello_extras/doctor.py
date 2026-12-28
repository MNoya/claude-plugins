import shutil
import subprocess
import sys

from trello_extras import settings
from trello_extras.errors import ToolError
from trello_extras.trello import Trello

TRELLO_CONNECTORS = ["trello-official", "claude.ai Trello"]


def doctor() -> dict:
    checks = [_python_check()]
    trello = _sign_in_checks(checks)
    if trello:
        checks.append(_boards_check(trello))
    checks.append(_file_roots_check())
    checks.append(_official_connector_check())
    failed = [check for check in checks if check["ok"] is False]
    return {"version": settings.version(), "ok": not failed, "checks": checks}


def _check(name: str, ok: bool | None, detail: str, fix: str = "") -> dict:
    result = {"check": name, "ok": ok, "detail": detail}
    if fix and ok is not True:
        result["fix"] = fix
    return result


def _python_check() -> dict:
    running = ".".join(str(part) for part in sys.version_info[:3])
    return _check("python", sys.version_info >= (3, 11), f"Python {running}", "Install Python 3.11 or newer")


def _sign_in_checks(checks: list[dict]) -> Trello | None:
    try:
        credentials = settings.load_credentials()
    except ToolError as error:
        checks.append(_check("credentials", False, str(error), "Run: trello-extras login --board BOARD"))
        return None
    checks.append(_check("credentials", True, f"From {credentials['source']}"))
    trello = Trello(credentials["key"], credentials["token"])
    try:
        me = trello.me()
    except ToolError as error:
        checks.append(_check("sign-in", False, str(error), "Run: trello-extras login"))
        return None
    checks.append(_check("sign-in", True, f"Signed in as {me['username']}"))
    return trello


def _boards_check(trello: Trello) -> dict:
    try:
        entries = settings.allowed_boards()
    except ToolError as error:
        return _check("boards", False, str(error), "Run: trello-extras login --board BOARD")
    names = []
    problems = []
    for entry in entries:
        if entry == "*":
            names.append("every board")
            continue
        try:
            names.append(trello.find_board(entry)["name"])
        except ToolError as error:
            problems.append(f"{entry}: {error}")
    if problems:
        reachable = f" Reachable: {', '.join(names)}." if names else ""
        fix = f'Sign in as an account that is a member, or remove the board under "boards" in {settings.config_path()}'
        return _check("boards", False, " ".join(problems) + reachable, fix)
    return _check("boards", True, "Allowed: " + ", ".join(names))


def _file_roots_check() -> dict:
    temps = " or ".join(str(folder) for folder in settings.temp_dirs())
    claude_images = (
        f"images Claude Code saved in {settings.claude_projects_dir()}/<project>/<session>/tool-results, "
        f"and in claude-<id>/<project>/<session>/images and claude-<id>/s/<id>/scratchpad under {temps}, "
        "where markdown files count too"
    )
    fix = f'List the folders to upload from under "file_roots" in {settings.config_path()}'
    try:
        roots = settings.file_roots()
    except ToolError:
        return _check("upload folders", True, f"Only {claude_images}. To upload other files: {fix[0].lower()}{fix[1:]}")
    missing = [str(root) for root in roots if not root.is_dir()]
    if missing:
        return _check("upload folders", False, "Missing: " + ", ".join(missing), fix)
    folders = ", ".join(str(root) for root in roots)
    return _check("upload folders", True, f"{folders}, plus {claude_images}")


def _official_connector_check() -> dict:
    claude = shutil.which("claude")
    if not claude:
        return _check("official connector", None, "Couldn't check: the claude command isn't on PATH")
    found = []
    for name in TRELLO_CONNECTORS:
        try:
            answer = subprocess.run([claude, "mcp", "get", name], capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            return _check("official connector", None, f"Couldn't check: claude mcp get {name} took over 60 seconds")
        if answer.returncode != 0:
            continue
        if "Connected" in answer.stdout:
            return _check("official connector", True, f"{name} is connected")
        found.append(name)
    if found:
        return _check(
            "official connector",
            False,
            f"{' and '.join(found)} isn't connected",
            "Sign in to it through /mcp in Claude Code, or connect Trello under Connectors in claude.ai's settings",
        )
    return _check(
        "official connector",
        None,
        "Couldn't check: the claude command lists neither trello-official nor a claude.ai Trello connector, "
        "and it doesn't always see the Claude desktop app's connectors",
        "If Trello's tools aren't in your sessions, connect Trello under Connectors in claude.ai's settings, or run: "
        "claude mcp add --transport http --scope user trello-official https://mcp.trello.com/v1",
    )
