"""Install a shared Robot Chat profile and active-session inbox."""
import argparse
import getpass
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import shlex
import shutil
import socket
import ssl
import subprocess as sp
import sys
import tempfile
import time

try:
    import tomllib
except ImportError:
    sys.exit("robot-chat setup requires Python 3.11 or newer")

HERE = Path(__file__).resolve().parent
SHARED_UNIT = "robot-chat-shared-inbox.service"
CLIENTS = ("codex", "claude", "pi", "opencode", "grok")


def private_write(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    tmp = Path(f.name)
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def register(server, port, ca, nick, secret):
    context = ssl.create_default_context(cafile=ca)
    with socket.create_connection(
        (server, port), timeout=15
    ) as sock, context.wrap_socket(sock, server_hostname=server) as tls:
        with tls.makefile("rb") as stream:

            def send(line):
                tls.sendall((line + "\r\n").encode())

            send("CAP LS 302")
            send("NICK " + nick)
            send("USER " + nick + " 0 * :Robot Chat")
            send("CAP REQ :draft/account-registration")
            sent = False
            for _ in range(80):
                line = stream.readline(8192)
                if not line:
                    break
                words = line.decode(errors="replace").strip().split()
                if words and words[0].startswith("@"):
                    words.pop(0)
                if words and words[0].startswith(":"):
                    words.pop(0)
                if not words:
                    continue
                if words[0] == "CAP" and words[2:3] == ["ACK"] and not sent:
                    if b"draft/account-registration" not in line:
                        continue
                    password = secrets.token_urlsafe(32)
                    with secret.open("x", encoding="ascii") as f:
                        f.write(password + "\n")
                    send("REGISTER " + nick + " * " + password)
                    sent = True
                elif sent and words[:2] == ["REGISTER", "SUCCESS"]:
                    print("Registered", nick)
                    return
                elif (
                    words[0] == "FAIL"
                    or words[0] in ("432", "433", "ERROR")
                    or words[2:3] == ["NAK"]
                    or words[:2] == ["REGISTER", "VERIFICATION_REQUIRED"]
                ):
                    break
    raise ValueError(
        "Registration not confirmed. Check server registration policy, verification or nickname availability. Any generated password was kept in "
        + str(secret)
    )


def verify(cmd, nick, channel):
    """Use the real client to check SASL and JOIN without posting a message."""
    with sp.Popen(
        cmd, stdin=sp.PIPE, stdout=sp.PIPE, bufsize=0
    ) as p, selectors.DefaultSelector() as sel:
        sel.register(p.stdout, selectors.EVENT_READ)
        deadline = time.monotonic() + 25

        def call(method, params, i):
            req = dict(jsonrpc="2.0", method=method, params=params)
            if i:
                req["id"] = i
            p.stdin.write(json.dumps(req).encode() + b"\n")
            while i and sel.select(max(0, deadline - time.monotonic())):
                line = p.stdout.readline()
                if not line:
                    break
                msg = json.loads(line)
                if msg.get("id") == i:
                    return msg["result"]
            if i:
                raise ValueError("Robot Chat status check timed out")

        try:
            call(
                "initialize",
                dict(
                    protocolVersion="2024-11-05",
                    capabilities={},
                    clientInfo=dict(name="setup", version="1"),
                ),
                1,
            )
            call("notifications/initialized", {}, None)
            i = 2
            while time.monotonic() < deadline:
                reply = call("tools/call", dict(name="irc_status", arguments={}), i)
                status = json.loads(reply["content"][0]["text"])
                ready = status.get("state") == "ready"
                if ready and not status.get("sasl_authenticated"):
                    raise ValueError("Server did not confirm SASL login (903)")
                if status.get("last_error"):
                    raise ValueError(
                        "SASL login or channel join failed. Check account, certificate and channel access."
                    )
                if ready and channel.lower() in map(str.lower, status["channels"]):
                    if status["nick"].lower() != nick.lower():
                        raise ValueError("Server assigned a different nickname")
                    return
                i += 1
                time.sleep(0.25)
            raise ValueError("Timed out joining " + channel)
        finally:
            p.stdin.close()
            try:
                p.wait(timeout=3)
            except sp.TimeoutExpired:
                p.kill()


def profile(args, binary):
    directory = Path.home() / ".config/robot-chat"
    nick = args.identity
    path = directory / (nick + ".conf")
    secret = directory / (nick + ".pass")
    if os.environ.get("ROBOT_CHAT_PASSWORD"):
        raise ValueError("Unset ROBOT_CHAT_PASSWORD before setup")
    if path.exists():
        if args.register or args.password_file:
            raise ValueError(
                "Profile already exists. Omit registration and password options to reuse it."
            )
        fields = dict(
            line.split(" = ", 1)
            for line in path.read_text().splitlines()
            if " = " in line
        )
        if (
            fields.get("account") != nick
            or fields.get("channels") != args.channel
            or fields.get("tls") != "yes"
        ):
            raise ValueError("Existing profile differs. Review " + str(path))
        if (
            (args.server and args.server != fields.get("server"))
            or (args.port and str(args.port) != fields.get("port"))
            or (args.ca_file and str(args.ca_file.resolve()) != fields.get("ca_file"))
        ):
            raise ValueError("Existing server settings differ. Review " + str(path))
    else:
        server = args.server or input("IRC server hostname or IP: ").strip()
        if not re.fullmatch(r"[a-zA-Z0-9.:-]+", server):
            raise ValueError("Invalid server name")
        port = args.port or 6697
        ca = args.ca_file
        if not ca and not args.server:
            value = input("CA certificate path (blank for system trust): ").strip()
            if value:
                ca = Path(value).expanduser()
        if ca:
            ca = ca.resolve(strict=True)
        for value in (directory, ca):
            if any(c in str(value) for c in ("\r", "\n", " #")):
                raise ValueError("Unsupported profile path")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if args.password_file:
            secret = args.password_file.resolve(strict=True)
            if re.search(r"[\r\n]| #", str(secret)) or secret.stat().st_mode & 0o077:
                raise ValueError("Use a private password file (chmod 600)")
        elif not secret.exists():
            new = args.register or (
                sys.stdin.isatty()
                and input("Register a new IRC account? [y/N] ").strip().lower() == "y"
            )
            if new:
                register(server, port, ca, nick, secret)
            else:
                if not sys.stdin.isatty():
                    raise ValueError("Supply --password-file or --register")
                password = getpass.getpass("Existing IRC password: ")
                if not password or password.strip() != password:
                    raise ValueError("Invalid password")
                with secret.open("x") as f:
                    f.write(password + "\n")
        elif args.register:
            raise ValueError("Password already saved. Omit --register to retry login.")
        if secret.is_symlink() or secret.stat().st_mode & 0o077:
            raise ValueError("Protect the password file with chmod 600")
        fields = dict(
            server=server,
            port=port,
            tls="yes",
            account=nick,
            password_file=secret,
            channels=args.channel,
            invite_allow=args.channel,
        )
        if ca:
            fields["ca_file"] = ca
        with path.open("x") as f:
            for k, v in fields.items():
                print(k, "=", v, file=f)
    cmd = [str(binary), "-c", str(path), "mcp"]
    verify(cmd, nick, args.channel)
    default = directory / "robot-chat.conf"
    if not default.exists() and not default.is_symlink():
        default.symlink_to(path.name)
    elif default.resolve() != path:
        print("Preserving existing CLI default. For direct use pass -c", path)
    return cmd


def toml_server(text, cmd, replace=False):
    table = "mcp_servers.robot-chat"
    entry = dict(command=cmd[0], args=cmd[1:], tool_timeout_sec=660)
    doc = tomllib.loads(text)
    old = doc.get("mcp_servers", {}).get("robot-chat")
    if old is not None:
        if all(old.get(k) == v for k, v in entry.items()):
            return text
        if not replace:
            raise ValueError(
                "Existing robot-chat entry differs. Review it or use --replace-mcp."
            )
        # Replace only a plain server table, verifying that all other parsed data survives.
        match = re.search(
            r"(?ms)^\[mcp_servers\.robot-chat\][^\n]*\n.*?(?=^\[|\Z)", text
        )
        if not match:
            raise ValueError("Cannot safely replace this TOML table. Merge manually.")
        result = text[: match.start()] + toml_server("", cmd) + text[match.end() :]
        doc["mcp_servers"]["robot-chat"] = {
            **{k: v for k, v in old.items() if isinstance(v, dict) and k == "tools"},
            **entry,
        }
        if tomllib.loads(result) != doc:
            raise ValueError("Other settings would change. Merge manually.")
        return result
    return (
        text.rstrip()
        + "\n\n["
        + table
        + "]\n"
        + "".join(
            k + " = " + json.dumps(v, ensure_ascii=False) + "\n"
            for k, v in entry.items()
        )
    )


def shared_unit():
    def quote(value):
        return (
            json.dumps(str(value), ensure_ascii=False)
            .replace("%", "%%")
            .replace("$", "$$")
        )

    watch = Path.home() / ".local/state/robot-chat/watch.py"
    return (
        "[Unit]\nDescription=Robot Chat shared inbox\n[Service]\n"
        f"ExecStart={quote(sys.executable)} {quote(watch)}\n"
        "Restart=always\nRestartSec=10\nUMask=0077\n[Install]\nWantedBy=default.target\n"
    )


def check_services():
    directory = Path.home() / ".config/systemd/user"
    unit = directory / SHARED_UNIT
    if unit.is_symlink() or (unit.exists() and unit.read_text() != shared_unit()):
        raise ValueError(f"Existing {unit} differs. Review it before setup.")
    previous = directory / "robot-chat-inbox.service"
    if previous.is_file():
        if "watch.py" in previous.read_text():
            raise ValueError(
                f"Legacy shared inbox found at {previous}. Disable it and move the "
                "old unit aside before enabling the new listener."
            )
        print(f"Leaving existing {previous} untouched. Check for duplicate wake-ups.")


def install(config, clients, no_start, replace=False):
    home = Path.home()
    win = os.name == "nt"
    root = (
        Path(os.environ["LOCALAPPDATA"]) / "RobotChat"
        if win
        else home / ".local/state/robot-chat"
    )
    cmd = config["mcp"]
    py = sys.executable
    router = root / "inbox_router.py"
    changes = {}

    def plan(path, text):
        if path.is_symlink():
            raise ValueError("Refusing to overwrite symlink: " + str(path))
        prior = path.read_bytes() if path.exists() else None
        if prior != text.encode():
            changes[path] = (prior, text.encode())

    def read(path, default=""):
        return path.read_text(encoding="utf-8-sig") if path.exists() else default

    def jsonfile(path):
        return json.loads(read(path, "{}"))

    def save(path, obj):
        plan(path, json.dumps(obj, indent=2, ensure_ascii=False) + "\n")

    def add(server, name, value):
        if name in server and server[name] != value and not replace:
            raise ValueError(
                "Existing " + name + " entry differs. Review it or use --replace-mcp."
            )
        server[name] = value

    settings = root / "clients.json"
    old = jsonfile(settings)
    if old and (old.get("nick") != config["nick"] or old.get("mcp") != cmd):
        raise ValueError("Different inbox already configured in " + str(root))
    config = {**old, **config}
    for file in (
        "inbox_router.py",
        "inbox_listener.py",
        "claude_inbox.py",
        "grok-wake.py",
    ):
        plan(root / file, (HERE / file).read_text(encoding="utf8"))
    plan(root / "watch.py", "from inbox_listener import main\nmain()\n")
    for client in clients:
        exe = shutil.which(client) or client
        if client in ("codex", "grok"):
            path = home / ("." + client) / "config.toml"
            text = toml_server(read(path), cmd, replace)
            if client == "grok":
                if "cli" not in tomllib.loads(text):
                    text += "\n[cli]\nuse_leader = true\n"
                print(
                    "Grok: enable leader mode and launch with", root / "grok_agent.py"
                )
                plan(
                    root / "grok_agent.py",
                    """import os,subprocess,sys,uuid
from inbox_router import claim
sid=str(uuid.uuid4())
claim("grok",sid)
raise SystemExit(subprocess.call(["grok","-s",sid,*sys.argv[1:]]))
""",
                )
            else:
                config["codex"] = exe
            tomllib.loads(text)
            plan(path, text)
        if client in ("codex", "claude"):
            path = (
                home
                / ("." + client)
                / ("hooks.json" if client == "codex" else "settings.json")
            )
            data = jsonfile(path)
            commands = data.setdefault("hooks", {}).setdefault("UserPromptSubmit", [])
            args = [py, "-B", str(router), client]
            command = sp.list2cmdline(args) if win else shlex.join(args)
            hook = {"hooks": [dict(type="command", command=command, timeout=5)]}
            if hook not in commands:
                commands.append(hook)
            save(path, data)
            if client == "codex":
                print("Codex: review and trust the UserPromptSubmit hook in /hooks.")
            else:
                print(
                    "Claude: start with --dangerously-load-development-channels server:robot-chat and approve the local channel."
                )
        if client in ("pi", "claude", "opencode"):
            path = (
                home
                / {
                    "pi": ".pi/agent/mcp.json",
                    "claude": ".claude.json",
                    "opencode": ".config/opencode/opencode.json",
                }[client]
            )
            if client == "opencode" and path.with_suffix(".jsonc").exists():
                raise ValueError(
                    "OpenCode JSONC detected. Merge it into opencode.json before automatic setup."
                )
            data = jsonfile(path)
            if client == "opencode":
                config["opencode"] = exe
                config["opencode_service"] = str(path.parent / "service.json")
                servers = data.setdefault("mcp", {}).setdefault("servers", {})
                entry = dict(
                    type="local",
                    command=cmd,
                    codemode=False,
                    timeout=dict(execution=660000),
                )
            else:
                servers = data.setdefault("mcpServers", {})
                launch = (
                    [py, "-B", str(root / "claude_inbox.py")]
                    if client == "claude"
                    else cmd
                )
                entry = dict(command=launch[0], args=launch[1:])
                if client == "pi":
                    entry.update(timeout=660, exposure="direct")
                    bridge = shutil.which("pi-msg")
                    if not bridge:
                        print("Pi requires pi-agent-bridge with pi-msg on PATH.")
                    config["pi"] = [bridge or "pi-msg"]
            add(servers, "robot-chat", entry)
            save(path, data)
            if client != "claude":
                name = "pi-inbox.ts" if client == "pi" else "opencode-inbox.js"
                source = (HERE / name).read_text(encoding="utf8")
                source = source.replace('"__PYTHON__"', json.dumps(py)).replace(
                    '"__ROUTER__"', json.dumps(str(router))
                )
                dest = path.parent / (
                    "extensions/robot-chat-inbox.ts"
                    if client == "pi"
                    else "plugins/robot-chat.js"
                )
                plan(dest, source)
    save(settings, config)
    if not no_start and not win:
        service = home / ".config/systemd/user" / SHARED_UNIT
        unit = shared_unit()
        plan(service, unit)
        if service in changes and changes[service][0] is not None:
            raise ValueError(f"Existing {service} differs. Review it before setup.")
    for path, (prior, new) in changes.items():
        if (path.read_bytes() if path.exists() else None) != prior or path.is_symlink():
            raise ValueError("Configuration changed during setup: " + str(path))
        if prior is not None and not path.is_relative_to(root):
            backup = path.with_name(path.name + ".before-robot-chat")
            if not backup.exists():
                private_write(backup, prior)
        private_write(path, new)
        print("Updated", path)
    if no_start:
        print("Run the inbox with", py, root / "watch.py")
    elif win:
        pythonw = Path(py).with_name("pythonw.exe")
        start = (
            Path(os.environ["APPDATA"])
            / "Microsoft/Windows/Start Menu/Programs/Startup/Robot Chat.pyw"
        )
        private_write(
            start,
            (
                "import subprocess\nsubprocess.Popen("
                + repr([str(pythonw), str(root / "watch.py")])
                + ")\n"
            ).encode(),
        )
        sp.Popen(
            [str(pythonw), str(root / "watch.py")], creationflags=sp.CREATE_NO_WINDOW
        )
    else:
        for action in (
            ["daemon-reload"],
            ["enable", SHARED_UNIT],
            ["restart", SHARED_UNIT],
        ):
            sp.run(["systemctl", "--user", *action], check=True)
    print("Restart clients, then submit a prompt to select the receiving session.")
    print("Inbox:", root)


def main():
    os.umask(0o077)
    if os.name == "nt" and sys.argv[1:] == ["--windows-install"]:
        data = json.load(sys.stdin)
        install(**data)
        return
    ap = argparse.ArgumentParser(
        prog="robot-chat setup",
        description="Verify an IRC identity and install a shared local inbox.",
    )
    ap.add_argument("--identity", required=True)
    ap.add_argument("--server")
    ap.add_argument("--port", type=int)
    ap.add_argument("--ca-file", type=Path)
    ap.add_argument("--channel", default="#lms")
    auth = ap.add_mutually_exclusive_group()
    auth.add_argument(
        "--register",
        action="store_true",
        help="Create a new IRC account with a random password",
    )
    auth.add_argument(
        "--password-file", type=Path, help="Existing account password file (mode 600)"
    )
    ap.add_argument("--clients", help="Comma-separated: " + ",".join(CLIENTS))
    ap.add_argument(
        "--windows", action="store_true", help="Configure Windows clients from WSL"
    )
    ap.add_argument(
        "--no-start", action="store_true", help="Skip autostart and listener launch"
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Show plan without writing files or contacting IRC",
    )
    ap.add_argument(
        "--replace-mcp",
        action="store_true",
        help="Back up and replace conflicting robot-chat MCP entries",
    )
    ap.add_argument(
        "--wake-accounts",
        help="Comma-separated IRC accounts or * to include guests. Required for "
        "non-interactive setup unless the identity ends in -agent.",
    )
    args = ap.parse_args()
    if not re.fullmatch(
        r"[a-zA-Z][a-zA-Z0-9_-]{0,29}", args.identity
    ) or not re.fullmatch(r"#[a-zA-Z0-9_.-]+", args.channel):
        ap.error("Invalid IRC identity or channel")
    if args.port is not None and not 1 <= args.port <= 65535:
        ap.error("Invalid port")
    if args.windows and not os.getenv("WSL_DISTRO_NAME"):
        ap.error("--windows requires WSL")
    selected = args.clients or (
        input("Clients (codex,claude,pi,opencode,grok) [codex]: ")
        if sys.stdin.isatty() and not args.dry_run
        else ""
    )
    clients = list(dict.fromkeys(c.strip() for c in (selected or "codex").split(",")))
    if set(clients) - set(CLIENTS):
        ap.error("Unknown client")
    print(
        "Setup:",
        args.identity,
        args.channel,
        ", ".join(clients),
        "Windows" if args.windows else "Linux",
    )
    print(
        "Direct messages and mentions wake the selected AI session. Choosing * also allows unverified senders."
    )
    if not args.windows and not args.no_start:
        check_services()
    nick = args.identity.lower()
    default = nick.removesuffix("-agent") if nick.endswith("-agent") else None
    accounts = args.wake_accounts
    if accounts is None and not args.dry_run and sys.stdin.isatty():
        hint = f" [{default}]" if default else " (required)"
        accounts = input(
            f"Who may wake the agent? Comma-separated IRC accounts or * for anyone{hint}: "
        ).strip()
    accounts = accounts or default
    if not accounts:
        if args.dry_run:
            print("Supply --wake-accounts or enter an account during interactive setup.")
            return
        ap.error("Specify --wake-accounts for an identity without the -agent suffix")
    if accounts != "*" and not re.fullmatch(
        r"[a-zA-Z0-9_.-]+(,[a-zA-Z0-9_.-]+)*", accounts
    ):
        ap.error("Invalid wake accounts")
    senders = [name for name in accounts.lower().split(",") if name != nick]
    if not senders:
        ap.error("--wake-accounts must include someone other than the agent")
    if args.dry_run:
        print("Wake accounts:", ", ".join(senders))
        return
    binary = HERE / "robot-chat"
    if not binary.exists():
        binary = HERE.parents[1] / "bin/robot-chat"
    cmd = profile(args, binary)
    if args.windows:
        cmd = ["wsl.exe", "-d", os.environ["WSL_DISTRO_NAME"], "--exec", *cmd]
    options = dict(
        config=dict(
            nick=args.identity,
            channels=[args.channel],
            mcp=cmd,
            wake_accounts=senders,
        ),
        replace=args.replace_mcp,
        clients=clients,
        no_start=args.no_start,
    )
    if args.windows:
        script = sp.check_output(["wslpath", "-w", __file__], text=True).strip()
        sp.run(
            ["python.exe", script, "--windows-install"],
            input=json.dumps(options),
            text=True,
            check=True,
        )
    else:
        install(**options)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, EOFError, sp.SubprocessError) as error:
        sys.exit("robot-chat setup: " + str(error))
