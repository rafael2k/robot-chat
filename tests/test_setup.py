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
from unittest.mock import patch

binary = str(Path(sys.argv[1]).resolve())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "contrib"))
from setup_agent import toml_server
import setup_agent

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


def test_services(home):
    directory = home / ".config/systemd/user"
    directory.mkdir(parents=True)
    dedicated = directory / "robot-chat-inbox.service"
    shared = directory / "robot-chat-shared-inbox.service"
    original = "[Service]\nExecStart=/usr/bin/python3 /example/codex-inbox.py thread\n"
    dedicated.write_text(original)
    argv = ["setup", "--identity", "codex", "--clients", "codex"]
    with (
        patch.dict(os.environ, HOME=str(home)),
        patch.object(sys, "argv", argv),
        patch.object(sys.stdin, "isatty", return_value=True),
        patch("builtins.input", return_value="Codex,Alice") as ask,
        patch.object(setup_agent, "profile", return_value=[binary, "mcp"]) as profile,
        patch.object(sp, "run") as run,
    ):
        for _ in range(2):
            run.reset_mock()
            setup_agent.main()
            assert dedicated.read_text() == original
            assert "watch.py" in shared.read_text()
            assert [call.args[0] for call in run.call_args_list] == [
                ["systemctl", "--user", "daemon-reload"],
                ["systemctl", "--user", "enable", shared.name],
                ["systemctl", "--user", "restart", shared.name],
            ]
        assert "wake" in ask.call_args.args[0]
        settings = home / ".local/state/robot-chat/clients.json"
        assert json.loads(settings.read_text())["wake_accounts"] == ["alice"]

        argv.append("--replace-mcp")
        for unit in (dedicated, shared):
            previous = unit.read_text()
            unit.write_text("[Service]\nExecStart=/custom/watch.py\n")
            profile.reset_mock()
            run.reset_mock()
            try:
                setup_agent.main()
            except ValueError as exc:
                assert str(unit) in str(exc)
            else:
                raise AssertionError("Conflicting service accepted")
            profile.assert_not_called()
            run.assert_not_called()
            unit.write_text(previous)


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
    assert "--wake-accounts" in run("--identity", "codex", ok=False).stderr
    assert "other than" in run(
        "--identity", "codex", "--wake-accounts", "CODEX", ok=False
    ).stderr
    assert "Wake accounts: *" in run("--dry-run", "--wake-accounts", "*").stdout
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
            for attempt in ("denied", "guest", "missing-903", "ok", "ok"):
                with peer() as c, c.makefile("rb") as f:
                    expect(f, b"CAP LS")
                    caps = b"account-tag" if attempt == "guest" else b"sasl account-tag"
                    c.sendall(b":irc CAP * LS :" + caps + b"\r\n")
                    expect(f, b"CAP REQ")
                    c.sendall(b":irc CAP * ACK :" + caps + b"\r\n")
                    if attempt != "guest":
                        expect(f, b"AUTHENTICATE PLAIN")
                        c.sendall(b"AUTHENTICATE +\r\n")
                        expect(f, b"AUTHENTICATE ")
                        if attempt != "missing-903":
                            c.sendall(b":irc 903 example-agent :ok\r\n")
                    if attempt != "missing-903":
                        expect(f, b"CAP END")
                    c.sendall(b":irc 001 example-agent :welcome\r\n")
                    expect(f, b"JOIN #lms")
                    if attempt == "denied":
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
        for _ in range(2):
            assert "SASL" in run(ok=False).stderr
            assert cfg.read_text() == 'model = "prior"\n'
            assert not (home / ".local/state/robot-chat/clients.json").exists()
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
    settings = home / ".local/state/robot-chat/clients.json"
    assert json.loads(settings.read_text())["wake_accounts"] == ["example"]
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
    test_services(Path(directory) / "services")
