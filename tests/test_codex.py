"""Drive the MCP server over stdio with a loopback IRC peer and fake Codex CLI."""
import fcntl
import http.server
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time


def exercise(directory, enabled, locked):
    calls = directory / "calls"
    cli = directory / "codex"
    cli.write_text("""#!/usr/bin/env python3
import json, os, sys
assert 'ROBOT_CHAT_PASSWORD' not in os.environ
assert not sys.stdin.read()
print('CLI output must stay off MCP stdout')
with open(os.environ['CALLS'], 'a') as f:
    print(json.dumps(sys.argv[1:]), file=f)
""")
    cli.chmod(0o700)
    env = dict(os.environ, PATH=f"{directory}:{os.environ['PATH']}",
               CALLS=str(calls), ROBOT_CHAT_PASSWORD="dummy")
    # Exercise both OpenCode response shapes alongside the Codex child.
    posts = []
    legacy = locked

    class API(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if legacy and self.path.startswith("/api/"):
                self.send_error(404)
                return
            sessions = [{"id": "root", "time": {"updated": 2}, "parentID": None},
                        {"id": "old", "time": {"updated": 1}},
                        {"id": "child", "time": {"updated": 3}, "parentID": "root"}]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(sessions if legacy else {"data": sessions}).encode())

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            posts.append((self.path, body))
            self.send_response(200)
            self.end_headers()

    with http.server.HTTPServer(("127.0.0.1", 0), API) as api, socket.socket() as server:
        threading.Thread(target=api.serve_forever, daemon=True).start()
        server.bind(("127.0.0.1", 0))
        server.listen()
        server.settimeout(4)
        profile = directory / "profile"
        thread = "Robot team"
        profile.write_text(f"""server = 127.0.0.1
port = {server.getsockname()[1]}
tls = no
account = codex
wake_accounts = alice, codex
wake_rate = 2
opencode_url = http://127.0.0.1:{api.server_port}
wake_command = echo not-on-stdout; exit 7
codex_thread = {thread if enabled else ''}
""")
        lock = profile.open()
        if locked:
            fcntl.flock(lock, fcntl.LOCK_EX)
        with lock, subprocess.Popen([sys.argv[1], "-c", profile, "mcp"], env=env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True) as proc:
            def send(method, params, request_id=None):
                msg = dict(jsonrpc="2.0", method=method, params=params)
                if request_id is not None:
                    msg["id"] = request_id
                print(json.dumps(msg), file=proc.stdin, flush=True)

            def receive():
                return json.loads(proc.stdout.readline())

            send("initialize", {"protocolVersion": "2025-11-25"}, 1)
            assert receive()["id"] == 1
            send("notifications/initialized", {})
            send("tools/call", {"name": "irc_wait", "arguments": {}}, "cancel-me")
            send("notifications/cancelled", {"requestId": "cancel-me"})
            conn, _ = server.accept()
            with conn, conn.makefile("rb") as stream:
                def expect(prefix):
                    for line in stream:
                        if line.startswith(prefix):
                            return
                    raise AssertionError(prefix)

                expect(b"CAP LS")
                conn.sendall(b":irc CAP * LS :sasl account-tag\r\n")
                expect(b"CAP REQ")
                conn.sendall(b":irc CAP * ACK :sasl account-tag\r\n")
                expect(b"AUTHENTICATE PLAIN")
                conn.sendall(b"AUTHENTICATE +\r\n")
                expect(b"AUTHENTICATE ")
                conn.sendall(b":irc 903 codex :ok\r\n:irc 001 codex :welcome\r\n")
                expect(b"CAP END")
                conn.sendall(b"@account=mallory :alice!u@h PRIVMSG codex :spoof\r\n"
                             b"@account=codex :self!u@h PRIVMSG codex :own\r\n"
                             b"@account=alice :a!u@h PRIVMSG #bots :other\r\n"
                             b"@account=alice :a!u@h PRIVMSG #bots :codex: hello\r\n"
                             b"@account=alice;msgid=stable-42 :a!u@h PRIVMSG codex :secret\r\n"
                             b"@account=alice :a!u@h PRIVMSG codex :over limit\r\n")
                for event_id in ("4", "5"):
                    assert receive()["params"]["meta"]["message_id"] == event_id
                if enabled and not locked:
                    for _ in range(100):
                        if calls.exists() and calls.read_text().count("\n") == 2:
                            break
                        time.sleep(.03)
                    first, second = map(json.loads, calls.read_text().splitlines())
                    for args, lookup in ((first, "after_id=3 "), (second, "msgid=stable-42")):
                        assert args[:-1] == ["queue", "--thread", thread, "--message"]
                        assert lookup in args[-1]
                        assert "secret" not in args[-1] and "hello" not in args[-1]
                send("tools/call", {"name": "irc_status", "arguments": {}}, 2)
                wake = receive()["result"]["structuredContent"]["wake"]
                assert wake.get("codex_thread") == (thread if enabled else None)
                send("tools/call", {"name": "irc_read", "arguments":
                                    {"after_id": 4, "limit": 1}}, 3)
                messages = receive()["result"]["structuredContent"]["messages"]
                assert len(messages) == 1 and messages[0]["text"] == "secret"
                send("tools/call", {"name": "irc_read", "arguments":
                                    {"msgid": "stable-42"}}, 4)
                assert receive()["result"]["structuredContent"]["messages"] == messages
                send("tools/call", {"name": "irc_read", "arguments":
                                    {"msgid": "expired"}}, 5)
                assert receive()["result"]["isError"]
                proc.stdin.close()
                assert proc.wait(timeout=3) == 0
                assert calls.exists() == (enabled and not locked)
                assert len(posts) == 2
                for path, body in posts:
                    if legacy:
                        assert path == "/session/root/prompt_async" and body["parts"][0]["text"]
                    else:
                        assert path == "/api/session/root/prompt" and body["delivery"] == "queue"
                if enabled and not locked:
                    assert "wake_command exited with status 7" in proc.stderr.read()
        api.shutdown()


for enabled, locked in [(False, False), (True, False), (True, True)]:
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp), enabled, locked)
