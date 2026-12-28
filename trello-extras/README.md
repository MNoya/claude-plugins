# trello-extras

Adds what the official Trello connector for Claude can't do yet: **upload files and images to a card, download a card's attachments, attach links, assign and unassign card members, re-sort a card within its list, delete comments and checklist items, and restore archived cards.** Finding, creating, editing and moving cards between lists stay with the official connector.

You don't call it by name. Ask Claude in plain words, like "attach this screenshot to the card" or "assign Ana to that card", and it uses this plugin's skill, which runs the `trello-extras` command.

## The card under the prompt

The plugin also draws the session's Trello card under the prompt; click its name to open the card in your browser. It picks up the card a Trello tool call, a `trello-extras` command or a commit message touched, and finds it again when you reopen the session. `/card <card URL>` sets the card by hand and `/card clear` removes it.

## Install

```bash
claude plugin marketplace add MNoya/claude-plugins
```

```bash
claude plugin install trello-extras@mnoya --scope user
```

It works next to Atlassian's official Trello connector. Add it one of two ways, not both, or every session gets two sets of Trello tools:

- **As a Claude Code server**: add it, then sign in to it through `/mcp`:

  ```bash
  claude mcp add --transport http --scope user trello-official https://mcp.trello.com/v1
  ```

- **As the claude.ai connector**: connect Trello under Connectors in claude.ai's settings. It also works in Claude chat, on your phone included.

Start a new Claude Code session so `trello-extras` is on the Bash tool's PATH, then ask Claude to sign you in. It runs:

```bash
trello-extras login --board <board URL>
```

A page opens in your browser. The first time, unless `TRELLO_EXTRAS_APP_KEY` already gives it, it asks for your team's app key in a password field and saves it on this computer, so the key never passes through the terminal, the shell history or Claude's transcript; `--new-app-key` asks again. Then Trello's Allow page opens, and one click finishes the sign-in. Repeat `--board` for more boards. On a machine without a browser, `--paste` asks for the key and token at hidden prompts instead.

Check everything with:

```bash
trello-extras doctor
```

It checks the Python version, the sign-in, every allowed board, the upload folders and that the official connector is connected, as `trello-official` or the claude.ai Trello connector, and says what to fix for each. The `claude` command doesn't always see the Claude desktop app's connectors, so when it finds neither, the connector check says it couldn't check instead of failing.

Claude Code asks before it first runs the skill or the command; answer "don't ask again" once. Auto mode decides without asking.

### Update

```bash
claude plugin marketplace update mnoya
```

```bash
claude plugin update trello-extras@mnoya
```

Then start a new Claude Code session. The sign-in and the settings stay as they were.

### The team's app key

A Trello app key names the app on the Allow page and is shared by everyone who signs in through it. Trello treats it as public, since it shows in the Allow page's address, but Atlassian's developer terms forbid putting it in open-source projects, so keep it in your team's private repository or docs, never in a public one. To make one:

1. Create a Power-Up at https://trello.com/power-ups/admin, then open API key and generate a key.
2. Under Allowed origins, add `http://127.0.0.1:53682`, `http://127.0.0.1:53683` and `http://127.0.0.1:53684`, the ports `login` listens on. Without them Trello refuses the callback and only `login --paste` works.
3. So nobody on the team has to paste it, set it in your private project's `.claude/settings.json`, which Claude Code passes to every session there:

```json
{ "env": { "TRELLO_EXTRAS_APP_KEY": "<the app key>" } }
```

## Configuration

`login` writes `~/.config/trello-extras/config.json`. Edit it to change what trello-extras may touch:

```json
{
  "app_key": "...",
  "boards": ["AbCd1234"],
  "file_roots": ["~/Pictures/Screenshots"]
}
```

- `boards`: ids, short links or URLs of the boards it may read and change; `["*"]` allows every board the token reaches
- `file_roots`: folders files may be uploaded from. `login` starts it from where screenshots usually land, and `login --upload-folder PATH` adds more:

  | OS | Default |
  |---|---|
  | Linux | `~/Pictures/Screenshots`, else `~/Pictures` |
  | macOS | the folder in macOS's screenshot setting, else `~/Desktop` |
  | Windows | `~/Pictures/Screenshots` and `~/OneDrive/Pictures/Screenshots`, whichever exist, else `~/Pictures` |

Images Claude Code saved during a session are always accepted, so Claude can attach a screenshot it already took or one you pasted, by the path it sees as `[Image: source: …]`:

- a browser tool's screenshot, saved in `~/.claude/projects/<project>/<session>/tool-results/`, or under `CLAUDE_CONFIG_DIR` when that's set
- an image pasted into the conversation, saved in `<temp folder>/claude-<id>/<project>/<session>/images/`
- a screenshot or crop Claude saved in its scratchpad, `<temp folder>/claude-<id>/s/<id>/scratchpad/`. A markdown file Claude wrote there is accepted too

`<temp folder>` is the system's temp folder, plus `CLAUDE_CODE_TMPDIR` when that's set. The `claude-<id>` folder must be yours and closed to other users. Only png, jpg, gif and webp files count, plus md in the scratchpad, and hidden files are refused; nothing else in those folders can be uploaded.
- `file_types`: default `["png", "jpg", "jpeg", "gif", "pdf", "md"]`
- `max_mb`: default 10, the Free plan's limit per file

These settings come only from this file; no environment variable overrides them.

## Commands

| Command | What happens in Trello |
|---|---|
| `login [--board BOARD]... [--upload-folder PATH]... [--new-app-key] [--paste]` | Signs in and allows boards and upload folders; asks for the app key the first time unless `TRELLO_EXTRAS_APP_KEY` gives it |
| `logout` | Revokes the token at Trello and deletes it here |
| `doctor` | Checks the install; exits 1 when something needs fixing |
| `whoami` | Shows who it's signed in as |
| `card CARD` | Reads a card with its list, labels, description and attachments |
| `card-moves BOARD --since DATE --before DATE` | Lists cards moved between lists in that window |
| `attach-file CARD PATH [--name N] [--cover]` | Uploads the file as an attachment, optionally the card's cover. It keeps its file name unless `--name` is given, which a browser screenshot or a pasted image requires |
| `attach-link CARD URL [--name N]` | Adds a link attachment |
| `download-attachment CARD ATTACHMENT FOLDER` | Saves an uploaded file into FOLDER, never over an existing file; for a link attachment it returns the link |
| `add-member CARD MEMBER` / `remove-member CARD MEMBER` | Assigns or unassigns a username, member id or `me` |
| `set-position CARD top\|bottom\|NUMBER` | Re-sorts the card within its list |
| `set-position CARD above\|below OTHER_CARD` | Places it right above or below another card in the same list |
| `delete-checklist-item CARD ITEM` | Deletes one checklist item |
| `delete-comment CARD COMMENT` | Deletes one comment, after checking it is on that card |
| `restore-card CARD` | Unarchives a card |

CARD can be a card URL, short link, id or the id the official connector returns. Every command prints JSON, or an error saying what to fix. The commands work in a terminal too, for scripts.

## Safety

- Talks only to `https://api.trello.com`, and no setting can change that; the one exception is `http://127.0.0.1:<port>`, for its own tests. It never follows a redirect, so the token can't be bounced to another host. The token goes in a request header, never in a URL, and is never printed.
- The token lives in `~/.config/trello-extras/credentials.json`, readable only by you; a credentials file others can read is refused. It never reads another tool's credentials. `TRELLO_EXTRAS_KEY` and `TRELLO_EXTRAS_TOKEN` in the environment take precedence, for CI.
- `login` accepts a token only from its own callback page: the browser must post it from `http://127.0.0.1:<port>` with a one-time value only that page holds, and only the first answer counts. It prints who signed in, so a wrong account shows at once. The link it prints carries the app key, which isn't a secret.
- Reads and changes only cards on the boards in your config, checked on every call; a Trello token itself reaches all your boards.
- Uploads only from your listed folders, plus the images Claude Code saved in its `tool-results`, pasted-image and scratchpad folders and the markdown files in its scratchpad, only the listed file types, under the size limit. Symlinks and `..` can't escape the folders and hidden files are refused, so a misled agent can't upload your keys.
- The only deletes are one checklist item or one comment at a time, by id, on a card of an allowed board.
- Downloads go only into a folder you name, never into a hidden folder and never over an existing file; the file is created readable only by you.
- No background process: each command runs for the second it takes and exits. Python standard library only; needs Python 3.11 or newer.

## Cost

Measured with `dev/measure.py` against a fake Trello, version 0.4.0, Claude Code 2.1.353, December 2026:
- Every session: about 95 tokens for the skill's description. Nothing runs while idle.
- Each use: the skill's text loads, about 460 tokens, then one command. 8 of 8 plain-language requests worked.

## Development

- `python3 -m unittest discover tests`: tests against a fake Trello, no token needed.
- `uvx ruff@0.14.0 check` and `uvx ruff@0.14.0 format`: lint and format.
- `python3 dev/fake_trello.py`: run the fake Trello to try commands by hand.
- `python3 dev/measure.py --variant name=<plugin dir>[,<allowedTools>]`: measure real sessions. If the plugin is also installed, add `--claude-arg=--settings='{"enabledPlugins":{"trello-extras@mnoya":false}}'` so only the copy under test loads.
- The tests point the tool at their fake Trello with `TRELLO_EXTRAS_API_BASE`, accepted only as `http://127.0.0.1:<port>`, and only then at their own config and credentials with `TRELLO_EXTRAS_CONFIG` and `TRELLO_EXTRAS_CREDENTIALS`. Against real Trello all three are ignored.
- After a change, raise `version` in `.claude-plugin/plugin.json`; installed copies update from it.
