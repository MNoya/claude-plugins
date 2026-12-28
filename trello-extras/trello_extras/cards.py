import math
import mimetypes
import os
import re
import urllib.parse
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from trello_extras import settings
from trello_extras.errors import ToolError
from trello_extras.trello import Trello, parse_plain_id

CLAUDE_IMAGE_TYPES = {"png", "jpg", "jpeg", "gif", "webp"}
SCRATCHPAD_FILE_TYPES = CLAUDE_IMAGE_TYPES | {"md"}


def attach_file(trello: Trello, card: str, path: str, name: str | None = None, set_cover: bool = False) -> dict:
    found = trello.card(card)
    real = _uploadable_file(path)
    file_name = _upload_file_name(real, name)
    mime = mimetypes.guess_type(real.name)[0] or "application/octet-stream"
    fields = {"name": name or file_name, "mimeType": mime, "setCover": "true" if set_cover else "false"}
    body, content_type = _multipart(fields, file_name, _read_checked_file(real), mime)
    attachment = trello.request("POST", f"/cards/{found['id']}/attachments", data=body, content_type=content_type)
    return _attachment_summary(attachment, found)


def attach_link(trello: Trello, card: str, url: str, name: str | None = None) -> dict:
    found = trello.card(card)
    if urllib.parse.urlparse(url).scheme not in ("https", "http"):
        raise ToolError("Only http and https links can be attached")
    body = {"url": url}
    if name:
        body["name"] = name
    attachment = trello.request("POST", f"/cards/{found['id']}/attachments", json_body=body)
    return _attachment_summary(attachment, found)


def download_attachment(trello: Trello, card: str, attachment: str, folder: str) -> dict:
    found = trello.card(card)
    attachment_id = parse_plain_id(attachment, "attachment")
    details = trello.request(
        "GET",
        f"/cards/{found['id']}/attachments/{attachment_id}",
        params={"fields": "name,fileName,isUpload,url,bytes"},
    )
    if not details.get("isUpload"):
        return {
            **_card_summary(found),
            "downloaded": False,
            "link": details.get("url"),
            "note": "This attachment is a link, not an uploaded file",
        }
    file_name = details.get("fileName") or details.get("name") or "attachment"
    target = _download_target(folder, file_name)
    download_path = f"/cards/{found['id']}/attachments/{attachment_id}/download/{urllib.parse.quote(file_name)}"
    content = trello.request("GET", download_path, raw=True)
    try:
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except FileExistsError:
        raise ToolError(f"{target} already exists; pick another folder") from None
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(content)
    return {**_card_summary(found), "downloaded": True, "path": str(target), "bytes": len(content)}


def add_member(trello: Trello, card: str, member: str) -> dict:
    found = trello.card(card)
    member_id = trello.member_id(member)
    if member_id not in found["idMembers"]:
        trello.request("POST", f"/cards/{found['id']}/idMembers", json_body={"value": member_id})
    return {**_card_summary(found), "member_id": member_id, "assigned": True}


def remove_member(trello: Trello, card: str, member: str) -> dict:
    found = trello.card(card)
    member_id = trello.member_id(member)
    if member_id in found["idMembers"]:
        trello.request("DELETE", f"/cards/{found['id']}/idMembers/{member_id}")
    return {**_card_summary(found), "member_id": member_id, "assigned": False}


def set_position(trello: Trello, card: str, where: str, other: str | None = None) -> dict:
    found = trello.card(card)
    where = where.strip().lower()
    if where in ("top", "bottom"):
        position = where
    elif where in ("above", "below"):
        if not other:
            raise ToolError(f"Say which card to put it {where}")
        position = _position_next_to(trello, found, trello.card(other), where)
    else:
        position = _numeric_position(where)
    moved = trello.request("PUT", f"/cards/{found['id']}", json_body={"pos": position})
    return {**_card_summary(found), "pos": moved.get("pos")}


def delete_checklist_item(trello: Trello, card: str, item: str) -> dict:
    found = trello.card(card)
    item_id = parse_plain_id(item, "checklist item")
    details = trello.request("GET", f"/cards/{found['id']}/checkItem/{item_id}", params={"fields": "name,state"})
    trello.request("DELETE", f"/cards/{found['id']}/checkItem/{item_id}")
    return {
        **_card_summary(found),
        "deleted_item": details.get("name"),
        "was_checked": details.get("state") == "complete",
    }


def delete_comment(trello: Trello, card: str, comment: str) -> dict:
    found = trello.card(card)
    comment_id = parse_plain_id(comment, "comment")
    action = trello.request("GET", f"/actions/{comment_id}", params={"fields": "type,data"})
    data = action.get("data") or {}
    commented_card = (data.get("card") or {}).get("id")
    if action.get("type") != "commentCard" or commented_card != found["id"]:
        raise ToolError("That id isn't a comment on this card")
    trello.request("DELETE", f"/actions/{comment_id}")
    return {**_card_summary(found), "deleted_comment": (data.get("text") or "")[:200]}


def restore_card(trello: Trello, card: str) -> dict:
    found = trello.card(card)
    was_archived = bool(found.get("closed"))
    if was_archived:
        trello.request("PUT", f"/cards/{found['id']}", json_body={"closed": False})
    return {**_card_summary(found), "archived": False, "was_archived": was_archived}


def read_card(trello: Trello, card: str) -> dict:
    found = trello.card(card)
    details = trello.request(
        "GET",
        f"/cards/{found['id']}",
        params={
            "fields": "name,desc,labels,shortUrl,closed",
            "list": "true",
            "attachments": "true",
            "attachment_fields": "name,url,isUpload",
        },
    )
    return {
        "card": details["name"],
        "card_url": details["shortUrl"],
        "card_id": found["id"],
        "list": details["list"]["name"],
        "labels": [label["name"] for label in details["labels"]],
        "description": details["desc"],
        "archived": bool(details.get("closed")),
        "attachments": [
            {"name": a.get("name"), "url": a.get("url"), "uploaded": bool(a.get("isUpload"))}
            for a in details["attachments"]
        ],
    }


def card_moves(trello: Trello, board: str, since: str, before: str) -> dict:
    found = trello.board(board)
    window = {"since": _timestamp(since, "--since"), "before": _timestamp(before, "--before")}
    moves = []
    page_before = window["before"]
    while True:
        actions = trello.request(
            "GET",
            f"/boards/{found['id']}/actions",
            params={
                "filter": "updateCard:idList",
                "since": window["since"],
                "before": page_before,
                "limit": 1000,
                "fields": "date,data",
                "memberCreator": "false",
            },
        )
        for action in actions:
            moves.append(_move_summary(action))
        if len(actions) < 1000:
            break
        page_before = actions[-1]["id"]
    moves.sort(key=lambda move: move["date"])
    return {"board": found["name"], "moves": moves}


def _card_summary(card: dict) -> dict:
    return {"card": card["name"], "card_url": card["shortUrl"]}


def _attachment_summary(attachment: dict, card: dict) -> dict:
    return {
        "attachment_id": attachment.get("id"),
        "name": attachment.get("name"),
        "url": attachment.get("url"),
        "bytes": attachment.get("bytes"),
        **_card_summary(card),
    }


def _move_summary(action: dict) -> dict:
    data = action["data"]
    return {
        "date": action["date"],
        "card_id": data["card"]["id"],
        "card": data["card"].get("name"),
        "from_list": (data.get("listBefore") or {}).get("name"),
        "to_list": (data.get("listAfter") or {}).get("name"),
    }


def _timestamp(value: str, flag: str) -> str:
    try:
        return datetime.fromisoformat(value).isoformat()
    except ValueError:
        raise ToolError(
            f"{flag} must be an ISO date or date-time, like 2026-12-19 or 2026-12-19T09:00:00-03:00"
        ) from None


def _numeric_position(value: str) -> float:
    try:
        position = float(value)
    except ValueError:
        raise ToolError("Position must be top, bottom, a number, or above/below another card") from None
    if not math.isfinite(position) or position <= 0:
        raise ToolError("A numeric position must be a number above 0")
    return position


def _position_next_to(trello: Trello, card: dict, other: dict, where: str) -> float:
    if other["id"] == card["id"]:
        raise ToolError("A card can't be placed next to itself")
    if other["idList"] != card["idList"]:
        raise ToolError("Both cards must be in the same list; move the card to that list first")
    siblings = trello.request("GET", f"/lists/{card['idList']}/cards", params={"fields": "id,pos"})
    ordered = sorted((sibling for sibling in siblings if sibling["id"] != card["id"]), key=lambda s: s["pos"])
    index = None
    for position, sibling in enumerate(ordered):
        if sibling["id"] == other["id"]:
            index = position
            break
    if index is None:
        raise ToolError("The other card isn't open in that list")
    anchor = ordered[index]["pos"]
    if where == "above":
        before = ordered[index - 1]["pos"] if index > 0 else 0
        return (before + anchor) / 2
    after = ordered[index + 1]["pos"] if index + 1 < len(ordered) else anchor + 65536
    return (anchor + after) / 2


def _uploadable_file(path: str) -> Path:
    given = Path(path).expanduser()
    if not given.is_absolute():
        raise ToolError("Give the file's absolute path")
    real = given.resolve()
    file_type = real.suffix.lower().lstrip(".")
    if _is_claude_file(real):
        allowed_types = SCRATCHPAD_FILE_TYPES
    else:
        _check_upload_folder(real)
        allowed_types = settings.file_types()
    if real.is_dir():
        raise ToolError(f"That's a folder, not a file: {given}")
    if not real.is_file():
        raise ToolError(f"No such file: {given}")
    if file_type not in allowed_types:
        raise ToolError(f"Only these file types can be uploaded: {', '.join(sorted(allowed_types))}")
    size = real.stat().st_size
    if size > settings.max_bytes():
        raise ToolError(f"The file is {size / 1048576:.1f} MB; the limit is {settings.max_bytes() / 1048576:.0f} MB")
    return real


def _upload_file_name(real: Path, name: str | None) -> str:
    extension = real.suffix.lower()
    if name:
        readable = re.sub(r'[\\/:*?"<>|\r\n]+', "-", name).strip(" .-") or "attachment"
        return readable if readable.lower().endswith(extension) else readable + extension
    if _has_generated_name(real):
        raise ToolError("This file has a generated name. Pass --name with a few words saying what it shows")
    return real.name


def _has_generated_name(real: Path) -> bool:
    return _is_tool_result_image(real) or _is_pasted_image(real)


def _is_claude_file(real: Path) -> bool:
    file_type = real.suffix.lower().lstrip(".")
    if _is_in_scratchpad(real):
        return file_type in SCRATCHPAD_FILE_TYPES
    return file_type in CLAUDE_IMAGE_TYPES and _has_generated_name(real)


def _is_tool_result_image(real: Path) -> bool:
    projects = settings.claude_projects_dir()
    if not real.is_relative_to(projects):
        return False
    parts = real.relative_to(projects).parts
    return len(parts) == 4 and parts[2] == "tool-results"


def _is_pasted_image(real: Path) -> bool:
    return _is_in_claude_temp(real, _is_paste_layout)


def _is_in_scratchpad(real: Path) -> bool:
    return _is_in_claude_temp(real, _is_scratchpad_layout)


def _is_in_claude_temp(real: Path, is_layout: Callable[[tuple[str, ...]], bool]) -> bool:
    for temp in settings.temp_dirs():
        if real.is_relative_to(temp):
            parts = real.relative_to(temp).parts
            if is_layout(parts) and _is_private_folder(temp / parts[0]):
                return True
    return False


def _is_paste_layout(parts: tuple[str, ...]) -> bool:
    return len(parts) == 5 and parts[0].startswith("claude") and parts[3] == "images"


def _is_scratchpad_layout(parts: tuple[str, ...]) -> bool:
    is_hidden = any(part.startswith(".") for part in parts)
    return len(parts) >= 5 and parts[0].startswith("claude") and parts[1:4:2] == ("s", "scratchpad") and not is_hidden


def _is_private_folder(folder: Path) -> bool:
    if os.name != "posix":
        return True
    info = folder.stat()
    return info.st_uid == os.getuid() and not info.st_mode & 0o022


def _check_upload_folder(real: Path) -> None:
    roots = settings.file_roots()
    if not any(real.is_relative_to(root) for root in roots):
        raise ToolError(
            f"That file is outside the folders trello-extras may upload from ({', '.join(str(root) for root in roots)})"
            ", and isn't an image Claude Code saved. For a screenshot, attach the path in its [Image: source: ...] line, "
            "or save it in your scratchpad. A markdown file you wrote can go there too"
        )
    if any(part.startswith(".") for part in real.parts[1:]):
        raise ToolError("Hidden files and folders can't be uploaded")


def _read_checked_file(real: Path) -> bytes:
    read_without_following_symlinks = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(real, read_without_following_symlinks)
    except OSError as error:
        raise ToolError(f"Could not open {real.name}: {error.strerror}") from None
    with os.fdopen(descriptor, "rb") as handle:
        if os.fstat(handle.fileno()).st_size > settings.max_bytes():
            raise ToolError("The file grew past the size limit while it was being checked")
        return handle.read()


def _multipart(fields: dict[str, str], filename: str, content: bytes, mime: str) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    body = bytearray()
    for name, value in fields.items():
        body += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
    safe_name = filename.replace('"', "").replace("\r", "").replace("\n", "")
    body += (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'
        f"Content-Type: {mime}\r\n\r\n"
    ).encode()
    body += content + f"\r\n--{boundary}--\r\n".encode()
    return bytes(body), f"multipart/form-data; boundary={boundary}"


def _download_target(folder: str, file_name: str) -> Path:
    directory = Path(folder).expanduser()
    if not directory.is_absolute():
        raise ToolError("Give the folder's absolute path")
    directory = directory.resolve()
    if not directory.is_dir():
        raise ToolError(f"No such folder: {directory}")
    if any(part.startswith(".") for part in directory.parts[1:]):
        raise ToolError("Files can't be downloaded into hidden folders")
    safe_name = Path(file_name.replace("\\", "/")).name.lstrip(".") or "attachment"
    target = directory / safe_name
    if target.exists():
        raise ToolError(f"{target} already exists; pick another folder")
    return target
