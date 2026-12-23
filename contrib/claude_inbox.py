"""Pass Robot Chat MCP through and relay only the selected Claude session's alerts."""
import json
import os
import re
from pathlib import Path
import sqlite3
import subprocess as sp
import sys
import threading
import time

from inbox_router import (
    dispatch_lock,
    ROOT,
    HIDDEN,
    acknowledge,
    current,
    pending,
    prompt,
)

lock = threading.Lock()
ready = threading.Event()


def output(line):
    with lock:
        sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()


def alerts():
    ready.wait()
    con = sqlite3.connect(ROOT / "inbox.sqlite", timeout=10)
    path = Path.home() / ".claude" / "sessions" / f"{os.getppid()}.json"
    while True:
        time.sleep(2)
        try:
            sid = json.loads(path.read_text(encoding="utf8"))["sessionId"]
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,160}", sid):
                continue
            (ROOT / ("claude-" + sid + ".ready")).touch()
            dest = current()
            if dest["client"] != "claude" or sid != dest["session"] or not pending(con):
                continue
            with dispatch_lock() as acquired:
                if not acquired or current() != dest:
                    continue
                rows = pending(con)
                if rows:
                    message = {
                        "jsonrpc": "2.0",
                        "method": "notifications/claude/channel",
                        "params": {"content": prompt(rows), "meta": {"kind": "inbox"}},
                    }
                    output(json.dumps(message).encode() + b"\n")
                    acknowledge(con, rows, "claude", "channel notification written")
                time.sleep(8)
        except (OSError, sqlite3.Error, KeyError, ValueError):
            continue


def main():
    config = json.loads((ROOT / "clients.json").read_text(encoding="utf-8-sig"))
    threading.Thread(target=alerts, daemon=True).start()
    with sp.Popen(config["mcp"], stdout=sp.PIPE, creationflags=HIDDEN) as child:
        for line in child.stdout:
            response = json.loads(line)
            if response.get("method") == "notifications/claude/channel":
                continue  # The shared inbox already handles this event.
            output(line)
            if "serverInfo" in (response.get("result") or {}):
                ready.set()


if __name__ == "__main__":
    main()
