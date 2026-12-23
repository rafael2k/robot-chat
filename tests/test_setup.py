"""Exercise the setup CLI against a disposable TLS IRC peer."""
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess as sp
import sys
import tempfile
import threading
import tomllib

binary = str(Path(sys.argv[1]).resolve())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "contrib"))
from setup_agent import toml_server

legacy = '[mcp_servers.robot-chat]\ncommand="old"\n[other]\nkey="stay"\n'
try:
    toml_server(legacy, ["new"])
except ValueError:
    pass
else:
    raise AssertionError("MCP entry overwritten without opt-in")
updated = toml_server(legacy, ["new"], True)
assert tomllib.loads(updated)["other"]["key"] == "stay"
assert tomllib.loads(updated)["mcp_servers"]["robot-chat"]["command"] == "new"


def test(home):
    cert = home / "ca.crt"
    key = home / "key"
    sp.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            key,
            "-out",
            cert,
        ],
        stderr=sp.DEVNULL,
        check=True,
    )
    env = {**os.environ, "HOME": str(home)}
    env.pop("ROBOT_CHAT_PASSWORD", None)

    def run(*options, ok=True):
        result = sp.run(
            [
                binary,
                "setup",
                "--identity",
                "example-agent",
                "--clients",
                "codex,pi,opencode,claude,grok",
                "--no-start",
                *options,
            ],
            env=env,
            stdin=sp.DEVNULL,
            capture_output=True,
            text=True,
            timeout=12,
        )
        assert (result.returncode == 0) == ok, (result.stdout, result.stderr)
        return result

    run("--dry-run")
    run("--identity", "../bad", ok=False)
    assert not (home / ".config").exists()
    (home / ".codex").mkdir()
    cfg = home / ".codex/config.toml"
    cfg.write_text('model = "prior"\n')
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        sock.settimeout(10)

        def peer():
            raw, _ = sock.accept()
            raw.settimeout(6)
            return ctx.wrap_socket(raw, server_side=True)

        def expect(stream, prefix):
            for line in stream:
                assert not line.startswith(b"PRIVMSG")
                if line.startswith(prefix):
                    return line
            raise AssertionError(prefix)

        def serve():
            with peer() as c, c.makefile("rb") as f:
                expect(f, b"CAP REQ")
                c.sendall(b":irc CAP * ACK :draft/account-registration\r\n")
                expect(f, b"REGISTER example-agent * ")
                c.sendall(b":irc REGISTER SUCCESS example-agent :ok\r\n")
            for attempt in range(3):
                with peer() as c, c.makefile("rb") as f:
                    expect(f, b"CAP LS")
                    c.sendall(b":irc CAP * LS :sasl account-tag\r\n")
                    expect(f, b"CAP REQ")
                    c.sendall(b":irc CAP * ACK :sasl account-tag\r\n")
                    expect(f, b"AUTHENTICATE PLAIN")
                    c.sendall(b"AUTHENTICATE +\r\n")
                    expect(f, b"AUTHENTICATE ")
                    c.sendall(
                        b":irc 903 example-agent :ok\r\n:irc 001 example-agent :welcome\r\n"
                    )
                    expect(f, b"JOIN #lms")
                    if attempt == 0:
                        c.sendall(b":irc 473 example-agent #lms :invite only\r\n")
                    else:
                        c.sendall(b":example-agent!u@host JOIN #lms\r\n")
                    while f.readline():
                        pass

        t = threading.Thread(target=serve, daemon=True)
        t.start()
        first = run(
            "--server",
            "127.0.0.1",
            "--port",
            str(sock.getsockname()[1]),
            "--ca-file",
            str(cert),
            "--register",
            ok=False,
        )
        assert "channel join failed" in first.stderr, first.stderr
        assert cfg.read_text() == 'model = "prior"\n'
        password = home / ".config/robot-chat/example-agent.pass"
        assert password.stat().st_mode & 0o777 == 0o600
        assert password.read_text().strip() not in first.stdout + first.stderr
        run()
        run()
        t.join(3)
        assert not t.is_alive()
    result = tomllib.loads(cfg.read_text())
    assert result["model"] == "prior"
    assert result["mcp_servers"]["robot-chat"]["command"] == binary
    hooks = json.loads((home / ".codex/hooks.json").read_text())
    assert len(hooks["hooks"]["UserPromptSubmit"]) == 1
    assert (
        home / ".codex/config.toml.before-robot-chat"
    ).read_text() == 'model = "prior"\n'
    assert (home / ".local/state/robot-chat/watch.py").exists()
    assert (
        home / ".config/robot-chat/robot-chat.conf"
    ).resolve().name == "example-agent.conf"
    for file in (
        home / ".pi/agent/extensions/robot-chat-inbox.ts",
        home / ".config/opencode/plugins/robot-chat.js",
    ):
        assert str(home) in file.read_text()
    assert "use_leader" in (home / ".grok/config.toml").read_text()


with tempfile.TemporaryDirectory(prefix="robot chat test ") as directory:
    test(Path(directory))
