import json
import os
import stat
import subprocess
import sys
import tempfile
import urllib.parse
from pathlib import Path

from trello_extras.errors import ToolError

API_BASE = "https://api.trello.com/1"
PLUGIN_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = Path.home() / ".config" / "trello-extras"
DEFAULT_FILE_TYPES = ["png", "jpg", "jpeg", "gif", "pdf", "md"]


def version() -> str:
    try:
        return json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text())["version"]
    except (OSError, ValueError, KeyError):
        return "unknown"


def api_base() -> str:
    override = os.environ.get("TRELLO_EXTRAS_API_BASE", "")
    if not override.startswith("http://127.0.0.1:"):
        return API_BASE
    parsed = urllib.parse.urlparse(override)
    try:
        port = parsed.port
    except ValueError:
        port = None
    is_local_fake = parsed.hostname == "127.0.0.1" and port and not parsed.username and "@" not in parsed.netloc
    return override.rstrip("/") if is_local_fake else API_BASE


def talks_to_fake_trello() -> bool:
    return api_base() != API_BASE


def config_path() -> Path:
    return _test_override("TRELLO_EXTRAS_CONFIG", CONFIG_DIR / "config.json")


def credentials_path() -> Path:
    if talks_to_fake_trello() and not os.environ.get("TRELLO_EXTRAS_CREDENTIALS"):
        raise ToolError(
            "A local Trello address only takes test credentials: set TRELLO_EXTRAS_CREDENTIALS, or "
            "TRELLO_EXTRAS_KEY and TRELLO_EXTRAS_TOKEN. Your saved sign-in only goes to api.trello.com"
        )
    return _test_override("TRELLO_EXTRAS_CREDENTIALS", CONFIG_DIR / "credentials.json")


def config() -> dict:
    path = config_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text())
    except ValueError:
        raise ToolError(f"{path} is not valid JSON") from None
    if not isinstance(data, dict):
        raise ToolError(f"{path} must hold a JSON object")
    return data


def save_config(data: dict) -> Path:
    path = config_path()
    _write_private(path, json.dumps(data, indent=2) + "\n")
    return path


def saved_app_key() -> str | None:
    return str(config().get("app_key") or "").strip() or None


def load_credentials() -> dict:
    key, token = os.environ.get("TRELLO_EXTRAS_KEY", "").strip(), os.environ.get("TRELLO_EXTRAS_TOKEN", "").strip()
    if key and token:
        return {"key": key, "token": token, "source": "TRELLO_EXTRAS_KEY and TRELLO_EXTRAS_TOKEN"}
    path = credentials_path()
    if not path.is_file():
        raise ToolError("Not signed in to Trello. Run: trello-extras login")
    _check_private(path)
    try:
        data = json.loads(path.read_text())
        key, token = data["key"].strip(), data["token"].strip()
    except (ValueError, KeyError, AttributeError):
        raise ToolError(f'{path} must be JSON with "key" and "token". Run: trello-extras login') from None
    if not key or not token:
        raise ToolError(f"{path} has an empty key or token. Run: trello-extras login")
    return {"key": key, "token": token, "source": str(path)}


def save_credentials(key: str, token: str) -> Path:
    path = credentials_path()
    _write_private(path, json.dumps({"key": key, "token": token}))
    return path


def forget_credentials() -> bool:
    path = credentials_path()
    if not path.exists():
        return False
    path.unlink()
    return True


def allowed_boards() -> list[str]:
    boards = _list_setting("boards")
    if not boards:
        raise ToolError(
            f"No boards are allowed yet. Run: trello-extras login --board BOARD, or list them under "
            f'"boards" in {config_path()}'
        )
    return boards


def file_roots() -> list[Path]:
    roots = _list_setting("file_roots")
    if not roots:
        raise ToolError(f'No upload folders are allowed yet: list them under "file_roots" in {config_path()}')
    return [Path(root).expanduser().resolve() for root in roots]


def default_file_roots() -> list[str]:
    existing = [folder for folder in _screenshot_folders() if Path(folder).expanduser().is_dir()]
    if existing:
        return existing
    return ["~/Pictures"] if Path("~/Pictures").expanduser().is_dir() else []


def claude_projects_dir() -> Path:
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"
    return Path(config_dir).expanduser().resolve() / "projects"


def temp_dirs() -> list[Path]:
    folders = [Path(tempfile.gettempdir()).resolve()]
    claude_temp = os.environ.get("CLAUDE_CODE_TMPDIR")
    if claude_temp:
        folder = Path(claude_temp).expanduser().resolve()
        if folder not in folders:
            folders.append(folder)
    return folders


def file_types() -> set[str]:
    return {file_type.lower().lstrip(".") for file_type in _list_setting("file_types", DEFAULT_FILE_TYPES)}


def max_bytes() -> int:
    try:
        return int(float(config().get("max_mb", 10)) * 1024 * 1024)
    except (TypeError, ValueError):
        raise ToolError(f'"max_mb" in {config_path()} must be a number') from None


def _test_override(variable: str, default: Path) -> Path:
    if talks_to_fake_trello() and os.environ.get(variable):
        return Path(os.environ[variable]).expanduser()
    return default


def _list_setting(key: str, default=None) -> list[str]:
    value = config().get(key, default)
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise ToolError(f'"{key}" in {config_path()} must be a list')
    return [str(item).strip() for item in value if str(item).strip()]


def _check_private(path: Path) -> None:
    if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ToolError(f"{path} is readable by other users. Fix it with: chmod 600 {path}")


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "w") as handle:
            handle.write(text)
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _screenshot_folders() -> list[str]:
    if sys.platform == "darwin":
        configured = _macos_screenshot_location()
        return [configured] if configured else ["~/Desktop"]
    if sys.platform == "win32":
        return ["~/Pictures/Screenshots", "~/OneDrive/Pictures/Screenshots"]
    return ["~/Pictures/Screenshots"]


def _macos_screenshot_location() -> str | None:
    try:
        answer = subprocess.run(
            ["defaults", "read", "com.apple.screencapture", "location"], capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.SubprocessError):
        return None
    location = answer.stdout.strip()
    return location if answer.returncode == 0 and location else None
