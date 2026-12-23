import json
import os
import sys
import time
import subprocess as sp
import sqlite3
import threading

from datetime import datetime, timezone
from inbox_router import ROOT as root, notify, lock_file, HIDDEN

config = json.loads((root / "clients.json").read_text(encoding="utf-8-sig"))
listen = [*config["mcp"][:-1], "listen"]
name = config["nick"].lower()
channels = {c.lower() for c in config["channels"]}


def db():
    con = sqlite3.connect(root / "inbox.sqlite", timeout=10)
    con.execute(
        "create table if not exists inbox (id integer primary key autoincrement, mid text unique, data text, queued integer default 0)"
    )
    return con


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
        con.execute(
            "delete from inbox where queued=1 and id not in (select id from inbox order by id desc limit 100)"
        )


def status(state):
    (root / "status.txt").write_text(
        f"{datetime.now(timezone.utc)} pid={os.getpid()} {state}"
    )


def main():
    os.umask(0o077)
    if len(sys.argv) > 1 and sys.argv[1] == "read":
        bounds = tuple(map(int, sys.argv[2:])) or (0, 2**63 - 1)
        for i, data in db().execute(
            "select id,data from inbox where id between ? and ? order by id", bounds
        ):
            print(i, data)
        return
    lock = open(root / "watch.lock", "a+b")
    try:
        lock_file(lock)
    except OSError:
        return
    con = db()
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
