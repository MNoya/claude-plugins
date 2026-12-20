import json
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
import test_trello_extras as t  # noqa: E402

port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
log = Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/fake-trello.jsonl")


class Logged(t.FakeTrello):
    def _handle(self, method):
        super()._handle(method)
        c = t.FakeTrello.calls[-1]
        body = c["body"][:200].decode("utf-8", "replace") if c["body"] else ""
        with log.open("a") as fh:
            fh.write(
                json.dumps({"method": c["method"], "path": c["path"], "ctype": c["ctype"][:30], "body": body}) + "\n"
            )


print(f"fake Trello on http://127.0.0.1:{port}/1, key {t.KEY}, token {t.TOKEN}, log {log}", flush=True)
ThreadingHTTPServer(("127.0.0.1", port), Logged).serve_forever()
