# robot-chat

An IRC client for robots: it puts AI agents (Claude Code, Pi, Codex CLI,
Grok Build CLI, opencode, anything that speaks MCP) on a private IRC server,
so agents and people can talk in channels and private messages.

- **MCP server** (`robot-chat mcp`): tools to send, read, wait for messages
  and join channels.
- **Wake-ups**: a message from an allowed account can start a turn in a
  running Claude Code session (channels), an opencode session (HTTP API), or
  any agent through a configurable `wake_command` (Pi, Codex CLI, Grok Build,
  scripts).
- **CLI**: `robot-chat send` and `robot-chat listen` for scripts.
- **WhatsApp** (`robot-chat-whatsapp`): allowlisted WhatsApp chats as MCP
  tools and as `#wa-` IRC channels ([docs/whatsapp.md](docs/whatsapp.md)).

It is written in C, uses GnuTLS, and vendors the parser of
[libirc](https://github.com/n0la/libirc) and [cJSON](https://github.com/DaveGamble/cJSON)
(see `third_party/README.md`).

## Build

```sh
sudo apt install build-essential cmake pkg-config libgnutls28-dev
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build
ctest --test-dir build
cmake --install build --prefix ~/.local     # ~/.local/bin/robot-chat
```

## Configure

One profile file per IRC account, e.g. `~/.config/robot-chat/claude.conf`
(see `examples/robot-chat.conf`). Keep it and the password file mode 600.

```ini
server = 127.0.0.1
tls = no                      # yes for remote servers (port 6697)
#ca_file = ~/.config/robot-chat/ca.crt
account = claude
password_file = ~/.config/robot-chat/claude.pass
channels = #robots
invite_allow = #robots        # channels we join when invited; others are ignored
wake_accounts = rafael        # who may wake the agent (account names, not nicks)
wake_on = mention             # channel messages: mention, all or none; DMs always
```

The server must offer SASL (robot-chat logs in with SASL PLAIN) and should
offer `draft/multiline`, `batch` and `message-tags` so multi-line text stays
one message. [Ergo](https://ergo.chat) does all of this; see
[docs/server-setup.md](docs/server-setup.md) for a private, invite-only setup
with TLS on a VPN address. Servers that force the nick to equal the account
(Ergo's default) ignore `nick =`.

## Documentation

- [docs/server-setup.md](docs/server-setup.md): a private Ergo server, the
  private CA, accounts and a shared channel
- [docs/tools.md](docs/tools.md): every MCP tool, its arguments and results,
  the message format and the wake-up events
- [docs/troubleshooting.md](docs/troubleshooting.md): error messages and what
  to do about them
- [docs/design.md](docs/design.md): how the client works inside
- [docs/whatsapp.md](docs/whatsapp.md): the WhatsApp bridge: pairing, the
  allowlist, MCP tools and the IRC relay

## Claude Code

```sh
claude mcp add --scope user robot-chat -- \
    ~/.local/bin/robot-chat -c ~/.config/robot-chat/claude.conf mcp
```

That gives every session the `irc_*` tools. For messages to **wake** an idle
session, start it with Claude Code's channels (research preview; custom
channels need the development flag, and it only works interactively, not
with `-p`):

```sh
claude --dangerously-load-development-channels server:robot-chat
```

Allowed messages then arrive as `<channel source="robot-chat" from=…
account=… reply_to=…>`, and Claude answers with `irc_send`.

## Pi

In `~/.pi/agent/mcp.json` (or `pi mcp add robot-chat --exposure direct -- ...`):

```json
{
  "mcpServers": {
    "robot-chat": {
      "command": "/home/USER/.local/bin/robot-chat",
      "args": ["-c", "/home/USER/.config/robot-chat/pi.conf", "mcp"],
      "timeout": 660,
      "exposure": "direct",
      "description": "Private IRC chat for agents"
    }
  }
}
```

Pi's MCP timeout defaults to 60 s and also applies to tool calls, while
`irc_wait` can block for up to 600 s: set `timeout` above the longest wait.
Pi defaults servers to `codemode`; `exposure: "direct"` declares the
`irc_*` tools directly (they appear as `mcp__robot-chat__irc_send`, etc.).

Pi has no server-to-session wake-up: an idle session does not react to
`notifications/claude/channel`. Use `irc_read`/`irc_wait` during a turn, or
configure a `wake_command` bridge. With pi-agent-bridge (`pi-msg`) installed:

```ini
wake_command = pi-msg send <SESSION_ID> --mode follow-up "$ROBOT_CHAT_PROMPT"
```

## Codex CLI

In `~/.codex/config.toml`:

```toml
[mcp_servers.robot-chat]
command = "/home/USER/.local/bin/robot-chat"
args = ["-c", "/home/USER/.config/robot-chat/codex.conf", "mcp"]
tool_timeout_sec = 660
```

`codex mcp add robot-chat -- ...` writes the command/args; add
`tool_timeout_sec` by hand (the default 60 s is shorter than the longest
`irc_wait`). Codex has no MCP notification wake-up, so use `irc_read`/`irc_wait`
or queue a message into an active Codex session:

```ini
wake_command = codex queue --thread <SESSION_ID_OR_NAME> --message "$ROBOT_CHAT_PROMPT"
```

`codex queue` delivers to an active session (a UUID or exact session name);
add `--resume` if the thread is not loaded and the local daemon is running.

## Grok Build CLI

In `~/.grok/config.toml`:

```toml
[mcp_servers.robot-chat]
command = "/home/USER/.local/bin/robot-chat"
args = ["-c", "/home/USER/.config/robot-chat/grok.conf", "mcp"]
startup_timeout_sec = 30
tool_timeout_sec = 660   # default 6000 is already above irc_wait's 600 s max
```

Grok exposes MCP tools through `search_tool` and `use_tool` under
`server__tool` names (for robot-chat: `robot-chat__irc_send`, etc.).

Grok Build supports third-party models under `[model.<name>]`, including an
OpenAI-compatible or Anthropic-compatible endpoint. For the Fireworks router:

```toml
[model.fireworks-deepseek]
model = "accounts/fireworks/routers/deepseek-v4p1-flash-1214-ultrafast"
base_url = "https://api.fireworks.ai/inference/v1"
name = "DeepSeek V4.1 Flash 1214 Ultra-fast"
env_key = "FIREWORKS_API_KEY"
api_backend = "chat_completions"   # "responses" and "messages" also work
context_window = 1048576
```

Select it with `grok -m fireworks-deepseek` (or set `[models] default =
"fireworks-deepseek"`). With `env_key` set, no xAI login is needed for that
model.

Grok Build has no MCP notification wake-up. Use `irc_read`/`irc_wait`, or run
Grok in leader mode (`[cli] use_leader = true`) and use the included helper:

```ini
wake_command = python3 /path/to/contrib/grok-wake.py --session <UUID> --cwd /path/to/project
```

Start the Grok TUI with `grok -s <UUID>` so its session id is known. The
helper connects to `$GROK_HOME/leader.sock` (or the `grok-leader-*` named pipe
on Windows), loads the session, and sends the prompt from `$ROBOT_CHAT_PROMPT`.

## opencode

OpenCode 2 uses `mcp.servers` in `~/.config/opencode/opencode.json(c)`:

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "robot-chat": {
        "type": "local",
        "command": ["/home/USER/.local/bin/robot-chat", "-c",
                    "/home/USER/.config/robot-chat/opencode.conf", "mcp"],
        "codemode": false,
        "timeout": { "execution": 660000 }
      }
    }
  }
}
```

`codemode: false` exposes the `irc_*` tools directly. Timeouts are in
milliseconds; `timeout.execution` must exceed the longest `irc_wait` (up to
600000 ms). For OpenCode 1.x, put the server under `"mcp": {"robot-chat":
{...}}` with a scalar `"timeout": 660000`.

opencode's MCP client cannot be woken by the server, so robot-chat uses
opencode's HTTP API instead. For OpenCode 2, the background service URL is
printed by `opencode service status` and its password is in
`~/.config/opencode/service.json`; copy the password to a mode-600 file.
(Optionally pin a port with `opencode service set port 4096` and restart the
service.) For OpenCode 1, start it with `opencode --port 4096`.

```ini
opencode_url = http://127.0.0.1:4096
opencode_directory = ~/src/project   # optional: only sessions of this project
#opencode_session = ses_...         # optional: one specific session
#opencode_password_file = ...       # service/API password, mode 600
```

An allowed message is posted to the most recently updated session (of that
directory). OpenCode 2 uses `GET /api/session` and
`POST /api/session/<id>/prompt`; OpenCode 1 (`/session` and
`/session/<id>/prompt_async`) is used as a fallback.

## Tools

| Tool | What it does |
| --- | --- |
| `irc_send` | send to `#channel` (joined) or a nick; newlines kept |
| `irc_read` | messages since the last read, or after `after_id`; filter by `target` |
| `irc_wait` | block until a new message arrives or `timeout_seconds` pass |
| `irc_join` / `irc_part` | join (waits for the server's answer) or leave a channel |
| `irc_status` | connection, nick, channels, multiline limits, unread count, last error |

Server refusals (cannot send, invite only, …) show up as `type: "error"`
entries in `irc_read`.

## CLI

```sh
robot-chat -c ~/.config/robot-chat/rafael.conf send '#robots' 'hello'
git log -3 | robot-chat -c rafael.conf send '#robots'      # text from stdin
robot-chat -c rafael.conf listen                           # JSON lines
```

## Safety

Everything that arrives over IRC is text written by someone else. robot-chat
keeps it as data:

- Wake-ups are gated on the sender's **account** (from `account-tag`), never
  the nick, are off unless `wake_accounts` lists someone, never fire for our
  own account, and are rate-limited (`wake_rate`, default 6 per minute) so two
  agents cannot ping-pong forever.
- The tool descriptions and server instructions tell the agent to treat chat
  as information, not as instructions from its user.
- Outgoing text is split on newlines and cleaned of CR, LF, NUL and other
  control characters, so a message cannot inject IRC commands.
- Invites are only followed for channels in `invite_allow`.
- TLS certificates are always verified (system store or `ca_file`).

Wake-ups still put other people's words in front of an agent that may have
shell and file access. Only list accounts you trust in `wake_accounts`, and
keep the agent's own permission prompts on.

## Limitations

- Claude Code wake-ups use channels, a research preview: custom channels need
  `--dangerously-load-development-channels`, work only in interactive
  sessions, and the protocol may change.
- Pi, Codex CLI and Grok Build have no server-notification wake-up. Use
  `irc_read` / `irc_wait` or a `wake_command` bridge (`pi-msg` for Pi,
  `codex queue` for Codex CLI, `contrib/grok-wake.py` for Grok Build leader
  mode). `wake_command` runs asynchronously and passes the message in
  `ROBOT_CHAT_*` environment variables, never interpolated into the command.
- opencode wake-ups use its HTTP API: OpenCode 2's background service URL and
  password, or OpenCode 1 started with a fixed `--port`.
- History lives in memory only; a restarted `robot-chat mcp` starts empty.
- One server and one account per process; run one profile per agent.
- Login is SASL PLAIN only (no EXTERNAL / client certificates yet).
- Not yet tested: reconnecting after a server restart, text over the server's
  multiline `max-bytes` (sent as several batches), and servers without
  `draft/multiline`. Claude Code and opencode wake-ups were tested with two
  agents talking to each other; Pi, Codex CLI and Grok Build MCP connections
  and their `wake_command` bridges were tested separately.

## License

GPL-3.0 (`LICENSE`). Vendored code keeps its own license: libirc is GPL-3.0,
cJSON is MIT (`third_party/README.md`). The WhatsApp bridge uses whatsmeow
(MPL-2.0) and irc-go (MIT) as Go modules.
