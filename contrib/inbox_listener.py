import json
import os
import sys
import time
import subprocess as sp
import sqlite3
import threading

from datetime import datetime, timezone
from inbox_router import ROOT as root, notify, lock_file, HIDDEN, open_inbox, trim_history

config = json.loads((root / "clients.json").read_text(encoding="utf-8-sig"))
listen = [*config["mcp"][:-1], "listen"]
name = config["nick"].lower()
channels = {c.lower() for c in config["channels"]}


def addressed(e):
    allowed = config.get("wake_accounts", ["*"])
    if "*" not in allowed and (e.get("account") or "").lower() not in allowed:
        return False
    return (
        e.get("type") == "message"
        and name not in [(e.get(k) or "").lower() for k in ("account", "from")]
        and (
            e.get("private")
            or (e.get("mention") and (e.get("target") or "").lower() in channels)
        )
    )


def record(con, e):
    if not addressed(e):
        return
    with con:
        con.execute(
            "insert or ignore into inbox(mid,data) values (?,?)",
            (e.get("msgid"), json.dumps(e)),
        )


def read_messages(con, bounds):
    # Bound even a full read to the current inbox, and release the SQLite
    # read lock before writing each batch to a potentially slow pipe.
    low, high = bounds
    high = min(high, con.execute("select coalesce(max(id),0) from inbox").fetchone()[0])
    start = low
    while start <= high:
        rows = con.execute(
            "select id,data from inbox where id between ? and ? order by id limit 100",
            (start, high),
        ).fetchall()
        if not rows:
            break
        for i, data in rows:
            print(i, data)
        start = rows[-1][0] + 1
    sys.stdout.flush()
    if start > low:
        with con:
            con.execute(
                "update inbox set fetched=1 where id between ? and ?", (low, high)
            )
            trim_history(con)


def status(state):
    (root / "status.txt").write_text(
        f"{datetime.now(timezone.utc)} pid={os.getpid()} {state}"
    )


def main():
    os.umask(0o077)
    if len(sys.argv) > 1 and sys.argv[1] == "read":
        bounds = tuple(map(int, sys.argv[2:])) or (0, 2**63 - 1)
        read_messages(open_inbox(), bounds)
        return
    lock = open(root / "watch.lock", "a+b")
    try:
        lock_file(lock)
    except OSError:
        return
    con = open_inbox()
    threading.Thread(target=notify, daemon=True).start()
    while True:
        try:
            status("connecting")
            with sp.Popen(
                listen,
                stdin=sp.DEVNULL,
                stdout=sp.PIPE,
                stderr=sp.STDOUT,
                creationflags=HIDDEN,
            ) as p:
                for raw in p.stdout:
                    if raw.startswith(b"robot-chat["):
                        status(
                            "connected"
                            if b"registered as " + name.encode() in raw.lower()
                            else "connection update"
                        )
                        continue
                    try:
                        record(con, json.loads(raw))
                    except (ValueError, TypeError, AttributeError):
                        continue
        except (OSError, sqlite3.Error):
            pass
        status("restarting")
        time.sleep(15)


if __name__ == "__main__":
    main()
