#!/usr/bin/env python3
"""Wake a running Grok Build session through its local leader socket.

Grok Build's interactive session has no MCP notification wake-up. With leader
mode enabled (``[cli] use_leader = true`` in ``~/.grok/config.toml``, or a
running ``grok agent leader``), a second client can attach to the leader over
its IPC socket and send a prompt. This script speaks that small ACP/JSON-RPC
protocol with the same 4-byte big-endian framing as Grok's leader.

Use it from a robot-chat profile::

    wake_command = python3 /path/to/contrib/grok-wake.py --session UUID --cwd /path/to/project

The message text comes from ``$ROBOT_CHAT_PROMPT`` unless ``--text`` or stdin
is given. On Unix the default socket is ``$GROK_HOME/leader.sock`` (or
``~/.grok/leader.sock``); on Windows it finds the ``grok-leader-*`` named pipe.
"""

import argparse
import json
import os
import socket
import struct
import sys
import threading

MAX_FRAME = 32 * 1024 * 1024


def default_socket():
    override = os.environ.get("GROK_LEADER_SOCKET")
    if override:
        return override
    home = os.environ.get("GROK_HOME")
    if not home:
        home = os.path.join(os.path.expanduser("~"), ".grok")
    return os.path.join(home, "leader.sock")


class Connection:
    def __init__(self, stream, is_socket):
        self.stream = stream
        self.is_socket = is_socket

    def write(self, data):
        if self.is_socket:
            self.stream.sendall(data)
        else:
            self.stream.write(data)
            self.stream.flush()

    def read_exact(self, n):
        buf = bytearray()
        while len(buf) < n:
            if self.is_socket:
                chunk = self.stream.recv(n - len(buf))
            else:
                chunk = self.stream.read(n - len(buf))
            if not chunk:
                raise EOFError("grok leader closed the connection")
            buf.extend(chunk)
        return bytes(buf)

    def send_frame(self, value):
        body = json.dumps(value, separators=(",", ":")).encode("utf-8")
        if len(body) > MAX_FRAME:
            raise ValueError("frame too large")
        self.write(struct.pack(">I", len(body)) + body)

    def read_frame(self):
        header = self.read_exact(4)
        length = struct.unpack(">I", header)[0]
        if length > MAX_FRAME:
            raise ValueError("frame too large")
        body = self.read_exact(length)
        return json.loads(body.decode("utf-8"))

    def set_timeout(self, seconds):
        if self.is_socket:
            self.stream.settimeout(seconds)

    def close(self):
        try:
            self.stream.close()
        except Exception:
            pass


def windows_pipe_names():
    try:
        return sorted(n for n in os.listdir(r"\\.\pipe") if n.startswith("grok-leader-"))
    except OSError:
        return []


def connect(sock_path, pipe_name):
    if os.name == "nt":
        names = [pipe_name] if pipe_name else windows_pipe_names()
        if not names:
            raise RuntimeError(
                "no grok-leader named pipe found; enable [cli] use_leader = true "
                "or run `grok agent leader`"
            )
        if len(names) > 1 and not pipe_name:
            raise RuntimeError(
                "multiple grok-leader pipes found; pass --pipe (one of: "
                + ", ".join(names)
                + ")"
            )
        stream = open(r"\\.\pipe" + "\\" + names[0], "r+b", buffering=0)
        return Connection(stream, False)
    stream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stream.settimeout(10)
    stream.connect(sock_path)
    return Connection(stream, True)


def id_matches(value, want):
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return value == want
    if isinstance(value, str):
        return value == str(want) or value.rsplit("|", 1)[-1] == str(want)
    return False


def acp_call(conn, request_id, method, params):
    payload = json.dumps(
        {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
        separators=(",", ":"),
    )
    conn.send_frame({"type": "acp", "payload": payload})
    while True:
        frame = conn.read_frame()
        kind = frame.get("type")
        if kind == "error":
            raise RuntimeError(frame.get("message") or "grok leader error")
        if kind in ("shutting_down", "shutdown"):
            raise RuntimeError("grok leader is shutting down")
        if kind != "acp":
            continue
        try:
            inner = json.loads(frame.get("payload", "{}"))
        except ValueError:
            continue
        if inner.get("method") is not None or not id_matches(inner.get("id"), request_id):
            continue
        if "error" in inner:
            err = inner["error"]
            if isinstance(err, dict):
                message = err.get("message") or "grok leader error"
                data = err.get("data")
                if data:
                    message += f" ({data})"
            else:
                message = str(err)
            raise RuntimeError(message)
        return inner.get("result")


def wake(conn, session_id, cwd, text, timeout):
    conn.send_frame(
        {
            "type": "register",
            "client_type": "robot-chat",
            "mode": "stdio",
            "capabilities": {},
        }
    )
    ready = False
    while True:
        frame = conn.read_frame()
        kind = frame.get("type")
        if kind == "error":
            raise RuntimeError(frame.get("message") or "grok leader error")
        if kind in ("shutting_down", "shutdown"):
            raise RuntimeError("grok leader is shutting down")
        if kind == "registered":
            if frame.get("ready", True):
                ready = True
                break
        elif kind == "leader_ready":
            ready = True
            break
    if not ready:
        raise RuntimeError("grok leader is not ready")

    acp_call(
        conn,
        0,
        "initialize",
        {
            "protocolVersion": 1,
            "clientCapabilities": {
                "fs": {"readTextFile": False, "writeTextFile": False},
                "terminal": False,
            },
            "clientInfo": {"name": "robot-chat", "version": "0.1.0"},
        },
    )
    acp_call(
        conn,
        1,
        "session/load",
        {"sessionId": session_id, "cwd": cwd, "mcpServers": []},
    )
    # A prompt turn can take a while; the timer still bounds it overall.
    conn.set_timeout(timeout)
    return acp_call(
        conn,
        2,
        "session/prompt",
        {"sessionId": session_id, "prompt": [{"type": "text", "text": text}]},
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", default=os.environ.get("GROK_SESSION_ID"))
    parser.add_argument("--cwd", default=os.environ.get("GROK_CWD"))
    parser.add_argument("--socket", default=default_socket())
    parser.add_argument("--pipe", help="Windows grok-leader named pipe name")
    parser.add_argument("--text", help="message text (default: $ROBOT_CHAT_PROMPT or stdin)")
    parser.add_argument("--text-file", help="read message text from a UTF-8 file")
    parser.add_argument(
        "--timeout",
        type=int,
        default=900,
        help="give up after this many seconds (default 900)",
    )
    args = parser.parse_args()
    if not args.session:
        parser.error("--session or GROK_SESSION_ID is required")
    text = args.text
    if text is None and args.text_file:
        with open(args.text_file, encoding="utf-8") as f:
            text = f.read()
    if text is None:
        text = os.environ.get("ROBOT_CHAT_PROMPT")
    if not text:
        text = sys.stdin.read()
    if not text:
        parser.error("no message text (set ROBOT_CHAT_PROMPT or pass --text)")
    cwd = args.cwd or os.getcwd()

    # Do not let a stuck leader keep a robot-chat wake command alive forever.
    timer = threading.Timer(args.timeout, lambda: os._exit(124))
    timer.daemon = True
    timer.start()

    conn = None
    try:
        conn = connect(args.socket, args.pipe)
        wake(conn, args.session, cwd, text, args.timeout)
        print(f"woke {args.session}")
        try:
            conn.send_frame({"type": "disconnect"})
        except Exception:
            pass
    except Exception as exc:
        print(f"grok-wake: {exc}", file=sys.stderr)
        return 1
    finally:
        timer.cancel()
        if conn is not None:
            conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
