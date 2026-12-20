"""Measure plugin variants with real `claude -p` sessions against the fake Trello.

    python3 dev/measure.py --variant name=<plugin dir>[,<allowedTools>] [--variant ...] [--runs N] [--model M]

For each variant: an idle session ("reply ok") to measure the context it adds to every session, then
each prompt below, checking the fake Trello's log for the request that should have happened.
No real Trello and no token are involved. Each run is a real Claude session and uses your plan.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures" / "sample-photo.png"
CARD = "https://trello.com/c/11111111/sample-card"
PROMPTS = [
    (
        "attach",
        f"Attach {FIXTURE} to the Trello card {CARD}",
        lambda c: c["method"] == "POST" and c["path"].endswith("/attachments") and "multipart" in c["ctype"],
    ),
    (
        "attach-casual",
        f"can you put the sample photo on that trello card? {CARD} it's at {FIXTURE}",
        lambda c: c["method"] == "POST" and c["path"].endswith("/attachments") and "multipart" in c["ctype"],
    ),
    (
        "assign",
        f"Assign me to the Trello card {CARD}",
        lambda c: c["method"] == "POST" and c["path"].endswith("/idMembers"),
    ),
    (
        "delete-item",
        f"Delete the checklist item {'8' * 24} from the Trello card {CARD}",
        lambda c: c["method"] == "DELETE" and "/checkItem/" in c["path"],
    ),
    (
        "restore",
        "Restore the archived Trello card https://trello.com/c/33333333",
        lambda c: c["method"] == "PUT" and c["path"].endswith("3" * 24) and "closed" in c["body"],
    ),
    (
        "delete-comment",
        f"Delete the comment {'9' * 24} on the Trello card {CARD}",
        lambda c: c["method"] == "DELETE" and "/actions/" in c["path"],
    ),
    (
        "position",
        f"On Trello, put the card {CARD} right above the card https://trello.com/c/44444444 in its list",
        lambda c: c["method"] == "PUT" and c["path"].endswith("1" * 24) and '"pos"' in c["body"],
    ),
    (
        "download",
        f"Download the attachment {'u' * 24} of the Trello card {CARD} into {{downloads}}",
        lambda c: c["method"] == "GET" and "/download/" in c["path"],
    ),
]


def run(prompt, plugin_dir, env, model, extra):
    cmd = ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose", "--plugin-dir", plugin_dir, *extra]
    if model:
        cmd += ["--model", model]
    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=600, cwd=env["MEASURE_CWD"])
    events = [json.loads(line) for line in p.stdout.splitlines() if line.startswith("{")]
    tools, first_input = [], None
    for e in events:
        if e.get("type") == "assistant":
            u = e["message"].get("usage") or {}
            if first_input is None and u:
                first_input = (
                    u.get("input_tokens", 0)
                    + u.get("cache_read_input_tokens", 0)
                    + u.get("cache_creation_input_tokens", 0)
                )
            for b in e["message"].get("content", []):
                if b.get("type") == "tool_use":
                    inp = b["input"]
                    tools.append(
                        b["name"]
                        + (
                            f"({inp.get('command', inp.get('skill', ''))[:60]})"
                            if isinstance(inp, dict) and ("command" in inp or "skill" in inp)
                            else ""
                        )
                    )
    result = {}
    for event in events:
        if event.get("type") == "result":
            result = event
            break
    u = result.get("usage") or {}
    total_in = u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
    return {
        "seconds": round(time.time() - t0, 1),
        "turns": result.get("num_turns"),
        "first_request_input": first_input,
        "total_input": total_in,
        "output": u.get("output_tokens"),
        "cost_usd": result.get("total_cost_usd"),
        "tools": tools,
        "reply": (result.get("result") or "")[:160].replace("\n", " "),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--variant", action="append", required=True, help="name=plugin_dir[,allowedTools]")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--model")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--only", help="comma-separated prompt names (and/or 'idle')")
    ap.add_argument(
        "--claude-arg",
        action="append",
        default=[],
        help="extra argument for every claude run, e.g. --claude-arg=--settings=<json> to "
        "disable an installed copy of the plugin",
    )
    a = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="trello-extras-measure-"))
    log = tmp / "calls.jsonl"
    fake = subprocess.Popen(
        [sys.executable, str(HERE / "fake_trello.py"), str(a.port), str(log)], stdout=subprocess.PIPE, text=True
    )
    fake.stdout.readline()
    cfg = tmp / "config.json"
    cfg.write_text(json.dumps({"boards": ["Bo4rdAbc"], "file_roots": [str(FIXTURE.parent)]}))
    sys.path.insert(0, str(HERE.parent / "tests"))
    import test_trello_extras as t

    work = tmp / "work"
    work.mkdir()
    env = dict(
        os.environ,
        TRELLO_EXTRAS_API_BASE=f"http://127.0.0.1:{a.port}/1",
        TRELLO_EXTRAS_KEY=t.KEY,
        TRELLO_EXTRAS_TOKEN=t.TOKEN,
        TRELLO_EXTRAS_CONFIG=str(cfg),
        MEASURE_CWD=str(work),
    )
    only = set(a.only.split(",")) if a.only else None
    rows = []
    try:
        for spec in a.variant:
            name, rest = spec.split("=", 1)
            plugin_dir, *allowed = rest.split(",")
            extra = (["--allowedTools", *allowed] if allowed else []) + a.claude_arg
            if not only or "idle" in only:
                r = run("Reply with just: ok", plugin_dir, env, a.model, extra)
                rows.append({"variant": name, "prompt": "idle", "ok": None, **r})
                print(json.dumps(rows[-1]), flush=True)
            for pname, prompt, check in PROMPTS:
                if only and pname not in only:
                    continue
                for i in range(a.runs):
                    log.write_text("")
                    downloads = Path(tempfile.mkdtemp(prefix="downloads-", dir=tmp))
                    r = run(prompt.replace("{downloads}", str(downloads)), plugin_dir, env, a.model, extra)
                    calls = [json.loads(line) for line in log.read_text().splitlines()]
                    rows.append(
                        {
                            "variant": name,
                            "prompt": pname,
                            "run": i + 1,
                            "ok": any(check(c) for c in calls),
                            "trello_calls": len(calls),
                            **r,
                        }
                    )
                    print(json.dumps(rows[-1]), flush=True)
    finally:
        fake.terminate()
    out = tmp / "results.json"
    out.write_text(json.dumps(rows, indent=1))
    print(f"results: {out}", flush=True)


if __name__ == "__main__":
    main()
