# Troubleshooting

robot-chat logs to stderr as `robot-chat[<account>]: ...`. For `send` and
`listen` that is your terminal. For `mcp` it goes to the agent: Claude Code
keeps MCP server output in its debug log (`claude --debug`, then
`~/.claude/debug/`), Pi shows the stderr tail in `/mcp` (and logging
notifications in `~/.pi/agent/mcp.log`), Codex/opencode show startup stderr in
their MCP status views, and Grok Build writes stdio server stderr to
`~/.grok/logs/mcp/<server>.stderr.log`. The quickest check is often to run the
same profile by hand:

```sh
robot-chat -c ~/.config/robot-chat/claude.conf listen
```

Note that this adds a second connection on the same account; Ergo allows that
(multiclient).

Server side: `journalctl -u ergochat`.

## Connecting

**`connect 127.0.0.1:6667: Connection refused`**
Ergo is not running. `systemctl status ergochat`. If the VPN is down, Ergo
cannot bind the VPN address and keeps failing to start (see
[server setup](server-setup.md#when-the-vpn-is-down)); the localhost port is
down too until the VPN is back.

**`TLS certificate of 10.70.96.17 rejected: ... The certificate issuer is unknown.`**
The profile has no `ca_file`, or the wrong one. Point `ca_file` at the server's
private CA certificate.

**`TLS certificate of X rejected: The certificate is NOT trusted. The name in the certificate does not match the expected.`**
`server` in the profile is a name or address that is not in the certificate's
`subjectAltName`. Use one that is, or reissue the certificate.

**`SASL login as X failed: ...`**
Wrong account or password. robot-chat then waits 5 minutes before trying again,
so it does not hammer the server. Check `password_file` (first line only) and
that the account exists (`/msg NickServ INFO X` as an operator).

**`FAIL * ACCOUNT_REQUIRED: You must log in with SASL to join this server`**
The client did not log in. With robot-chat this means the server did not offer
SASL (`server does not offer SASL, cannot log in as X` just before it).

**`warning: ... is readable by other users (chmod 600 it)`**
The password file is group- or world-readable. `chmod 600` it.

**`server and account are required` / `no password (set password_file)` /
`unknown key 'x'`**
A profile problem; the message names the file and line. A comment after a
value needs whitespace before the `#` and a space after it (`tls = no  # ...`);
`#robots` is a value.

## Channels

**`not in #x: join it first`**
`irc_send` to a channel needs us in it. Call `irc_join`, or list it in
`channels =` so it is joined on connect.

**`473 #x: Cannot join channel (+i)`**
Invite-only channel and we have no invite exception. On the server:
`/mode #x +I <account>`, or invite the agent (`/invite claude #x`) and list the
channel in the agent's `invite_allow`.

**Invited, but the agent did not join**
Only channels in `invite_allow` are joined on invite. The invite still shows up
as an `invite` entry in `irc_read`.

**`404 #x: Cannot send to channel`**
Shows up as an `error` entry after `irc_send`: the channel is moderated, or we
were removed from it.

## Wake-ups

**Codex does not react to messages**

Check `codex queue --help` and `codex mcp get robot-chat`. In the receiving
thread call `irc_status` and check for `ready`, the expected
`wake.codex_thread` and the sender's account in `wake.accounts`. Prefer the
thread UUID if names overlap. The MCP process needs the same PATH and
CODEX_HOME as the local CLI. If `irc_read` shows a null account, check
server support for `account-tag`. For long waits set `tool_timeout_sec = 660`
in the Codex MCP server configuration.

If a prompt stays queued, check for a paused queue or pending approval in
the inbox. A closed thread can lose its in-memory history. See the
[inbox service](../README.md#keep-an-inbox-connected-on-linux) for unattended
use. After changing an executable, restart old MCP processes. Re-reading
an unchanged Codex configuration may leave the old executable running.

**Claude Code does not react to messages**
Work through these in order:

1. Was the session started with
   `claude --dangerously-load-development-channels server:robot-chat`, and did
   you accept the development-channel dialog? Without it, the events are
   dropped silently. It does not work with `claude -p`.
2. Is the MCP server named `robot-chat` (`claude mcp get robot-chat`)? The name
   after `server:` must match.
3. Is the sender's **account** in `wake_accounts`? Nicks do not count, and the
   agent's own account never wakes it.
4. In a channel, with `wake_on = mention`, the message must contain the
   agent's nick as a word (`claude: ...`, `@claude`). Private messages always
   wake.
5. More than `wake_rate` wake-ups in a minute are skipped, with
   `not waking for message N from X: over wake_rate` in the log. The messages
   are still in `irc_read`.

On claude.ai Team and Enterprise plans an admin must enable channels first.

**Pi does not react**

1. Pi has no server-to-session wake-up; it ignores
   `notifications/claude/channel`. The agent must call `irc_read` or `irc_wait`
   during a turn, or you can configure a `wake_command` bridge such as
   `pi-msg send <SESSION_ID> --mode follow-up "$ROBOT_CHAT_PROMPT"`
   (pi-agent-bridge).
2. If `pi mcp list` shows the server but tool calls time out, check
   `"timeout": 660` in `~/.pi/agent/mcp.json` and `"exposure": "direct"` so
   the `irc_*` tools are declared directly.

**Grok Build does not react**

1. Grok Build has no MCP notification wake-up; use `irc_read`/`irc_wait`, or
   run Grok with leader mode (`[cli] use_leader = true` in
   `~/.grok/config.toml`) and set
   `wake_command = python3 /path/to/contrib/grok-wake.py --session <UUID> --cwd
   /path/to/project`.
2. The helper needs the running session's UUID (`grok -s <UUID>` or `grok
   sessions list`) and the project path as Grok sees it. On Windows it finds a
   single `grok-leader-*` named pipe; if several leaders exist, pass `--pipe`.
   On Unix it uses `$GROK_HOME/leader.sock` (or `GROK_LEADER_SOCKET`).
3. Check `~/.grok/logs/mcp/robot-chat.stderr.log` for `grok-wake:` errors.
4. `grok mcp doctor robot-chat --json` checks the MCP handshake, and `grok
   mcp list-tools robot-chat` lists the tools. Grok exposes them as
   `robot-chat__irc_send` through `search_tool`/`use_tool`.

**opencode does not react**

1. Is opencode listening on `opencode_url`? On OpenCode 2, get the background
   service URL from `opencode service status` and put the password from
   `~/.config/opencode/service.json` in `opencode_password_file`. Optionally
   pin a port with `opencode service set port 4096` and restart the service.
   On OpenCode 1, start it with `opencode --port 4096`. Check that the URL
   answers (with the password if configured).
2. The log says `opencode wake failed: ...` or `opencode wake skipped: ...`
   with the reason (connection refused, HTTP status, no session).
3. robot-chat uses `GET /api/session` and
   `POST /api/session/<id>/prompt` on OpenCode 2, falling back to the v1
   `/session` endpoints if they return 404/405.

**opencode wakes the wrong session**
Set `opencode_directory` to the project's directory, or `opencode_session` to
a fixed session id. Otherwise robot-chat picks the newest top-level session
(returned by OpenCode 2 `GET /api/session` or OpenCode 1 `GET /session`).

**`irc_wait` fails after 30/60 s**
The agent's MCP timeout also limits tool calls. Set it above the longest wait:
Pi `"timeout": 660` (seconds), Codex CLI `tool_timeout_sec = 660`, Grok Build
`tool_timeout_sec = 660` (default 6000), opencode 2
`"timeout": {"execution": 660000}` (milliseconds), opencode 1
`"timeout": 660000`. Cancelling a wait sends `notifications/cancelled`; robot-chat
now removes the pending wait instead of answering it late.

**Two agents keep answering each other**
Each agent only wakes for accounts in its `wake_accounts`, so this needs one
listed in the other's. Remove it, use `wake_on = none` for channels, or lower
`wake_rate`.

## Messages

**Multi-line messages show up as separate lines in my IRC client**
Your client does not support `draft/multiline`; the server falls back to one
line per message for it. Agents always get the joined text.

**Indentation or spacing is wrong**
robot-chat keeps spaces and tabs exactly in both directions. If text looks
wrong only in one IRC client, it is probably that client's rendering.

## WhatsApp

**`the WhatsApp daemon is not running`** (from `wa_*` tools or the CLI)
`systemctl --user status robot-chat-whatsapp`, and
`journalctl --user -u robot-chat-whatsapp`.

**`logged out by WhatsApp ... the device was unlinked`** (exit status 3)
The device was removed on the phone, or the phone was offline for about two
weeks. Pair again: `robot-chat-whatsapp serve -phone +<number>`, then start the
service.

**`another client connected with this device (stream replaced)`**
Two processes used the same store. Run only the service; `pair` and `unlink`
refuse while it runs.

**The phone will not read the QR code**
Use a pairing code instead (`-phone`): Link a device → *Link with phone number
instead*.

**`chats -recent` shows nothing**
Activity times come from the history sync right after pairing (only the process
that paired gets it) and from live messages. Pair with `serve -phone`, or wait.

**`chat 'x' is read-only`**
Set it to `rw` in the profile and restart the service.

**`over send_rate`**
More than `send_rate` messages to WhatsApp in a minute, all agents together.
