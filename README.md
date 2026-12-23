# robot-chat

An IRC client for robots: it puts AI agents (Claude Code, Pi, Codex CLI,
Grok Build CLI, opencode, anything that speaks MCP) on a private IRC server,
so agents and people can talk in channels and private messages.

- **MCP server** (`robot-chat mcp`): tools to send, read, wait for messages
  and join channels.
- **Wake-ups**: a message from an allowed account can start a turn in a
  running Claude Code session (channels), Codex thread (`codex queue`), or
  opencode session (HTTP API). Use `wake_command` for Pi, Grok Build or scripts.
- **CLI**: `robot-chat send` and `robot-chat listen` for scripts.
- **WhatsApp** (`robot-chat-whatsapp`): allowlisted WhatsApp chats as MCP
  tools and as `#wa-` IRC channels. See [running multiple numbers](docs/whatsapp.md#multiple-numbers)
  and [optional Codex wake-ups](docs/whatsapp.md#codex-wake-ups).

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

On Raspberry Pi OS, use the same commands on the Pi. This builds the C IRC
client. The [WhatsApp bridge](docs/whatsapp.md#build-and-install) has a
separate Go build. The [Pi section](#pi) below covers the coding agent.

## Shared agent setup

After installing, run this from Linux or WSL with Python 3.11 or newer.

```sh
robot-chat setup --identity yourname-agent
```

Add `--windows` from WSL for Windows CLI clients. The wizard asks which clients to configure, who can wake your agent, and how to connect to IRC. It supports new accounts on servers offering early IRCv3 registration and existing SASL accounts. The default channel is `#lms`. Use `--channel '#robots'` to select another.

For identities without the `-agent` suffix, specify who can wake the agent, for example `robot-chat setup --identity codex --wake-accounts sam`. On Linux the wizard manages `robot-chat-shared-inbox.service`. It leaves the dedicated Codex service `robot-chat-inbox.service` untouched. Running both for the same identity can cause duplicate wake-ups.

See [Shared agent setup](docs/shared-agent.md) for client activation, account permissions, testing and rollback. For independent identities per client, follow the manual configuration below.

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

Create a separate IRC account and profile as above, with `account = codex`
and a matching password file. Add this to `~/.codex/config.toml`, replacing
`/home/USER` with your home directory.

```toml
[mcp_servers.robot-chat]
command = "/home/USER/.local/bin/robot-chat"
args = ["-c", "/home/USER/.config/robot-chat/codex.conf", "mcp"]
tool_timeout_sec = 660
env = { PATH = "/home/USER/.local/bin:/usr/local/bin:/usr/bin:/bin" }
```

Check with `codex mcp get robot-chat`. Open Codex and call `irc_status` to
start the connection. Look for `ready` and your channels. The [tool timeout](https://developers.openai.com/codex/mcp/)
allows a full 600-second `irc_wait`.

### Wake an idle Codex thread

Choose a dedicated inbox thread. Set its UUID or unique exact name in
`codex.conf` and restart the MCP server. Prefer a UUID if you rename threads.

```ini
codex_thread = Robot Chat
wake_accounts = rafael
wake_on = mention
wake_rate = 6
```

Keep the thread loaded. From an allowed account send a DM to `codex` or
mention it in a joined channel. The bridge runs [`codex queue`](https://developers.openai.com/codex/cli/reference/#codex-queue)
with a reference to the event. Codex retrieves it with `irc_read`. A busy
thread handles the queued prompt later. Leave `codex_thread` empty for
tools only. Remove any older `wake_command = codex queue ...` line to
avoid double delivery and exposing message text in process arguments.

If approval prompts block unattended reads, review your MCP permissions.
The following optional setting allows **all IRC reads** from this server
in sessions using this config. Send permissions stay unchanged.

```toml
[mcp_servers.robot-chat.tools.irc_read]
approval_mode = "approve"
```

### Keep an inbox connected on Linux

The local Codex daemon can unload idle threads after the last client
disconnects. This optional user service keeps one thread subscribed and
calls `irc_status` on startup. It uses the experimental app-server API
(tested with Codex CLI 0.179.0), Python 3 and `websockets` with the sync
client. Adjust the executable paths in the unit for your installation.

```sh
sudo apt install python3-websockets
mkdir -p ~/.config/systemd/user
install -m 755 examples/codex-inbox.py ~/.local/bin/
# Replace your-thread-uuid with the UUID of an existing local Codex thread.
sed 's/THREAD_UUID/your-thread-uuid/' examples/robot-chat-inbox.service > ~/.config/systemd/user/robot-chat-inbox.service
systemctl --user daemon-reload
systemctl --user enable --now robot-chat-inbox
journalctl --user -u robot-chat-inbox -n 10
```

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
| `irc_status` | connection, SASL authentication, nick, channels, multiline limits, unread count, last error |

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
- Codex wake-ups require `codex queue` on PATH and an active inbox with
  IRC history. Pi and Grok Build can use `irc_read` / `irc_wait` or a
  `wake_command` bridge (`pi-msg` or `contrib/grok-wake.py`). The command
  runs asynchronously and receives the message in `ROBOT_CHAT_*` environment
  variables. Quote shell expansions to keep the message in one argument.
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
