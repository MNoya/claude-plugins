import argparse
import json
import sys
from pathlib import Path

from trello_extras import cards, settings
from trello_extras.doctor import doctor
from trello_extras.errors import ToolError
from trello_extras.login import EXPIRATIONS, login, logout
from trello_extras.trello import Trello


def main(argv: list[str]) -> None:
    arguments = _parser().parse_args(argv)
    try:
        result = _run(arguments)
    except ToolError as error:
        sys.exit(f"error: {error}")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if arguments.command == "doctor" and not result["ok"]:
        sys.exit(1)


def _run(arguments: argparse.Namespace) -> dict:
    if arguments.command == "login":
        return login(
            arguments.new_app_key,
            arguments.board,
            arguments.upload_folder,
            arguments.paste,
            not arguments.no_browser,
            arguments.expiration,
            arguments.timeout,
        )
    if arguments.command == "logout":
        return logout()
    if arguments.command == "doctor":
        return doctor()
    trello = Trello.signed_in()
    commands = {
        "whoami": lambda: trello.me(),
        "card": lambda: cards.read_card(trello, arguments.card),
        "card-moves": lambda: cards.card_moves(trello, arguments.board, arguments.since, arguments.before),
        "attach-file": lambda: cards.attach_file(
            trello, arguments.card, str(Path(arguments.path).expanduser().absolute()), arguments.name, arguments.cover
        ),
        "attach-link": lambda: cards.attach_link(trello, arguments.card, arguments.url, arguments.name),
        "download-attachment": lambda: cards.download_attachment(
            trello, arguments.card, arguments.attachment, arguments.folder
        ),
        "add-member": lambda: cards.add_member(trello, arguments.card, arguments.member),
        "remove-member": lambda: cards.remove_member(trello, arguments.card, arguments.member),
        "set-position": lambda: cards.set_position(trello, arguments.card, arguments.where, arguments.other),
        "delete-checklist-item": lambda: cards.delete_checklist_item(trello, arguments.card, arguments.item),
        "delete-comment": lambda: cards.delete_comment(trello, arguments.card, arguments.comment),
        "restore-card": lambda: cards.restore_card(trello, arguments.card),
    }
    return commands[arguments.command]()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="trello-extras", description="The Trello actions the official Trello connector lacks."
    )
    parser.add_argument("--version", action="version", version=f"trello-extras {settings.version()}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    command = commands.add_parser("login", help="sign in to Trello in the browser and allow boards")
    command.add_argument("--new-app-key", action="store_true", help="ask for a different Trello app key")
    command.add_argument("--board", action="append", default=[], help="board URL, short link or id to allow")
    command.add_argument(
        "--upload-folder", action="append", default=[], help="another folder files may be uploaded from"
    )
    command.add_argument("--paste", action="store_true", help="paste the token instead of the browser callback")
    command.add_argument("--no-browser", action="store_true", help="print the link instead of opening it")
    command.add_argument("--expiration", choices=EXPIRATIONS, default="never")
    command.add_argument("--timeout", type=int, default=300, help="seconds to wait for the browser")
    commands.add_parser("logout", help="revoke the token and forget it")
    commands.add_parser("doctor", help="check the install and say what to fix")
    commands.add_parser("whoami", help="show who trello-extras is signed in as")

    command = commands.add_parser("card", help="read a card with its list, labels and attachments")
    command.add_argument("card")
    command = commands.add_parser("card-moves", help="cards moved between lists on a board in a time window")
    command.add_argument("board")
    command.add_argument("--since", required=True, help="ISO date or date-time")
    command.add_argument("--before", required=True, help="ISO date or date-time")

    command = commands.add_parser("attach-file", help="upload a local file to a card")
    command.add_argument("card")
    command.add_argument("path")
    command.add_argument("--name")
    command.add_argument("--cover", action="store_true")
    command = commands.add_parser("attach-link", help="attach a link to a card")
    command.add_argument("card")
    command.add_argument("url")
    command.add_argument("--name")
    command = commands.add_parser("download-attachment", help="download a card's uploaded file")
    command.add_argument("card")
    command.add_argument("attachment")
    command.add_argument("folder")

    command = commands.add_parser("add-member", help="assign a member to a card")
    command.add_argument("card")
    command.add_argument("member")
    command = commands.add_parser("remove-member", help="unassign a member from a card")
    command.add_argument("card")
    command.add_argument("member")
    command = commands.add_parser("set-position", help="re-sort a card within its list")
    command.add_argument("card")
    command.add_argument("where", help="top, bottom, a number, above or below")
    command.add_argument("other", nargs="?", help="the card to go above or below")
    command = commands.add_parser("delete-checklist-item", help="delete a checklist item")
    command.add_argument("card")
    command.add_argument("item")
    command = commands.add_parser("delete-comment", help="delete a comment")
    command.add_argument("card")
    command.add_argument("comment")
    command = commands.add_parser("restore-card", help="unarchive a card")
    command.add_argument("card")
    return parser
