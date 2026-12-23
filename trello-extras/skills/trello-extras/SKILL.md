---
name: trello-extras
description: Attach a file, screenshot or link to a Trello card, download a card's attachment, assign or unassign card members, re-sort a card within its list, delete a comment or checklist item, or restore an archived card. The Trello connector can't do these.
allowed-tools: Bash(trello-extras *)
---

Run `trello-extras` (on PATH). It prints JSON, or an error that says what to fix.

- `trello-extras attach-file CARD PATH [--name NAME] [--cover]`: NAME says what the file shows, like "Existing Advisor email", and is required for a browser screenshot or a pasted image
- `trello-extras attach-link CARD URL [--name NAME]`
- `trello-extras download-attachment CARD ATTACHMENT FOLDER`
- `trello-extras add-member CARD MEMBER`
- `trello-extras remove-member CARD MEMBER`
- `trello-extras set-position CARD top|bottom|NUMBER`
- `trello-extras set-position CARD above|below OTHER_CARD` (both in the same list)
- `trello-extras delete-checklist-item CARD ITEM`
- `trello-extras delete-comment CARD COMMENT`
- `trello-extras restore-card CARD`
- `trello-extras card CARD` reads a card with its list, labels and attachments
- `trello-extras doctor` checks the install when a command fails for a reason other than a refusal

To attach a screenshot you took in this session or an image the user pasted, pass the path from its `[Image: source: …]` line as PATH: Claude Code saves those images and trello-extras accepts them, so don't take it again or move it. A screenshot or crop you saved yourself is accepted only inside your scratchpad, and so is a markdown file you wrote, like a brief too long for the description.

CARD: a card URL, short link, id, or the Trello connector's card id. PATH and FOLDER: absolute; download into a scratch folder, never over an existing file. MEMBER: username, member id, or `me`. ITEM, COMMENT and ATTACHMENT: ids from the Trello connector's card, comment and attachment lists.

If it isn't signed in, run `trello-extras login --board BOARD` with a Bash timeout of 300000 ms, after telling the user a page will open in their browser asking for their team's app key, unless `TRELLO_EXTRAS_APP_KEY` is set, then Trello's Allow page. Never ask for the key in chat.

Allowed boards and upload folders are set by the user in `~/.config/trello-extras/config.json`. If a command is refused, tell the user why; don't work around it.
