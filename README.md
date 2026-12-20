# claude-plugins

Claude Code plugins by Martin Noya.

| Plugin | What it does |
|---|---|
| [trello-extras](trello-extras/README.md) | What the official Trello connector can't do: upload and download files, attach links, assign card members, re-sort cards, delete comments and checklist items, restore archived cards. Shows the session's Trello card under the prompt. |

Add the marketplace once, then install a plugin from it:

```bash
claude plugin marketplace add MNoya/claude-plugins
```

```bash
claude plugin install trello-extras@mnoya --scope user
```
