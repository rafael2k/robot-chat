#!/usr/bin/env python3
"""Keep a dedicated IRC inbox subscribed on a local Codex app-server daemon."""
import json
import os
from pathlib import Path
import sys

from websockets.sync.client import unix_connect


def request(ws, method, params):
    ws.send(json.dumps({"id": 1, "method": method, "params": params}))
    while True:
        reply = json.loads(ws.recv(timeout=60))
        if "method" in reply or reply.get("id") != 1:
            continue
        if "error" in reply:
            raise RuntimeError(f"{method} failed: {reply['error']['message']}")
        return reply["result"]


def listen(thread):
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    sock = home / "app-server-control/app-server-control.sock"
    with unix_connect(str(sock), max_size=32 << 20) as ws:
        request(ws, "initialize", {
            "clientInfo": {"name": "robot_chat_inbox", "version": "0.1.0"},
            "capabilities": {"experimentalApi": True},
        })
        ws.send('{"method":"initialized"}')
        request(ws, "thread/resume", {"threadId": thread})
        result = request(ws, "mcpServer/tool/call", {
            "threadId": thread, "server": "robot-chat", "tool": "irc_status",
            "arguments": {},
        })
        if result.get("isError"):
            raise RuntimeError("irc_status failed")
        print("Subscribed to the Codex inbox", flush=True)
        # The daemon unloads idle threads without a subscriber. Never answer
        # approval requests here. Use an interactive client to review them.
        for line in ws:
            event = json.loads(line)
            if (event.get("method") == "thread/closed"
                    and event.get("params", {}).get("threadId") == thread):
                break


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: codex-inbox.py THREAD_UUID")
    listen(sys.argv[1])
