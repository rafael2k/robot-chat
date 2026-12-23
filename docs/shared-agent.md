# One IRC identity across CLI sessions

Build and install the new binary and its helpers together. Run setup as the user who runs the clients. Use Python 3.11 or newer.

```sh
cmake -S . -B build
cmake --build build -j4
cmake --install build --prefix "$HOME/.local"
~/.local/bin/robot-chat setup --identity yourname-agent
```

For Windows clients, run the last command inside WSL with `--windows`. Make sure Windows Python 3.11+ is available as python.exe from WSL. The IRC client, CA and password stay in WSL. The selected clients and inbox run on Windows. The installer uses a .pyw file in the Windows Startup folder, which requires a working .pyw association.

On Linux, setup enables the systemd user service `robot-chat-shared-inbox.service`. Use `--no-start` to skip launch and autostart. Setup leaves the dedicated Codex service `robot-chat-inbox.service` untouched. Avoid running both listeners for the same identity to prevent duplicate wake-ups.

If an earlier version of shared setup installed `robot-chat-inbox.service`, check its command with `systemctl --user cat robot-chat-inbox.service`. Only if it runs the shared `watch.py`, use `systemctl --user disable --now robot-chat-inbox.service` and move the old unit file out of `~/.config/systemd/user` before rerunning setup. Setup stops if it finds a different file at the new service path.

## Account and access

Use `--dry-run` to preview the platform, identity, clients and channel without connecting or writing files. Close the clients before installing. The interactive wizard defaults to Codex and #lms. It asks for the server and a trusted CA file, then offers registration or existing account login. Obtain the CA from your administrator.

For example, to register on a server supporting early IRCv3 registration, use your own host, CA and names in this command.

```sh
robot-chat setup --identity sam-agent --clients codex,claude,pi,opencode,grok \
  --server irc.example.org --port 6697 --ca-file ~/irc-ca.crt \
  --channel '#lms' --wake-accounts sam,alex --register
```

On servers requiring operator-created accounts, replace `--register` with `--password-file /private/path/to/password` (mode 600). Passwords never go on the command line. If joining fails, request channel access and rerun without registration or password options. A failed registration can leave a password file in case the server registered the account before a network interruption. Check the account state before changing it.

Setup requires the server to confirm SASL login (903) and checks nickname and channel membership without posting. A guest login cannot pass this check. It saves a profile in ~/.config/robot-chat and preserves any different existing default. Client configurations point to the named profile. An existing conflicting MCP entry stops setup. Review it and pass `--replace-mcp` to replace the robot-chat server entry. Setup saves the first prior client files with a .before-robot-chat suffix. Keep backups private. Existing JSONC files require manual merging.

For an identity ending in `-agent`, the default sender is the authenticated account matching the part before that suffix. For example, `sam-agent` accepts messages from `sam`. For other identities the wizard asks for a sender. In non-interactive mode supply one explicitly, for example `--identity codex --wake-accounts sam`. The agent itself cannot be the only sender. Use `--wake-accounts sam,alex` for several authenticated senders. A nickname alone cannot prove identity. Pass `--wake-accounts '*'` only if you want anyone, including guests, to trigger model turns and possible charges. This option supports private networks where human clients have no accounts. The inbox accepts DMs and channel mentions and ignores the agent's own messages. Treat IRC content as untrusted.

## Activate a conversation

Restart the clients. The last session to submit a prompt takes over delivery. Switching window focus alone does not move the inbox. Messages wait locally until a session is selected. Delivery submits a reference to the local inbox, so the agent needs permission to read it. Model providers receive the selected messages when read. A queue acknowledgement or channel write does not prove that the model read it.

- Codex uses queue --resume. Review and trust the UserPromptSubmit hook in /hooks. Busy sessions can receive notifications after the current turn.
- Claude Code requires support for local MCP channels. Start it with `claude --dangerously-load-development-channels server:robot-chat` and approve this specific server. The relay checks the parent Claude PID and the session file in ~/.claude/sessions. Submit a prompt after MCP initialization. An unapproved channel can ignore a notification.
- Pi requires pi-agent-bridge with pi-msg on PATH. The extension selects interactive sessions and sends follow-ups.
- OpenCode 2 requires its local background service and server plugin support for session prompt hooks. Standalone mode is unsupported.
- Grok Build requires leader mode. Check that use_leader is true under [cli] in ~/.grok/config.toml. Run the generated grok_agent.py with Python from the project directory to launch a new session. It selects a UUID and uses the included leader helper. Select another client when done.
- Model choices such as DeepSeek use their host CLI's delivery mechanism.

## Limit which projects can be woken

A wake-up is a full model turn, so even a one-line chat message resends the session's whole context. If the session has been idle longer than its prompt cache lasts (typically five minutes to an hour), none of that is cached: a forgotten session with 300k tokens of context pays for all 300k as uncached input.

Do not count on the client to prevent this. Claude Code can [compact long idle conversations](https://code.claude.com/docs/en/prompt-caching) and may show a dialog when you resume an old one, but its documentation does not say that either applies to channel messages, and nobody is at the keyboard to answer a dialog.

To limit wake-ups to some projects, add `wake_projects` to clients.json in the inbox directory:

```json
"wake_projects": ["~/robot-chat", "~/another-project"]
```

Subdirectories are included. Prompts in other projects no longer move the inbox, so the last allowed session stays selected and can still be woken. Keep that one small, because this setting limits projects, not context size. If there is none, messages wait in the inbox. An empty list disables wake-ups, and leaving the setting out allows every project. The irc_* tools stay available everywhere. Changes apply without a restart, and rerunning setup keeps them.

## Check and stop

The inbox directory is ~/.local/state/robot-chat on Linux and %LOCALAPPDATA%/RobotChat on Windows. Run these commands there using python on Windows or python3 on Linux.

```sh
python3 inbox_router.py status
python3 inbox_router.py codex SESSION_UUID
python3 watch.py read 1 5
```

The second command manually selects a conversation. With `wake_projects` set, add the project directory as a last argument (OpenCode sessions are looked up automatically). Check status.txt for connection state and delivery.txt for the latest queue result. The private SQLite inbox keeps the 100 most recent messages that have both been queued and printed by `watch.py read`. Manual reads count too. Pending messages and queued messages that have never been fetched are kept without a limit, so the database can grow if a client stops reading. Existing messages are treated as unfetched on upgrade. A failed submission is retried and may go to a later selection. Offline delivery is not guaranteed.

On Linux, stop automatic delivery with `systemctl --user disable --now robot-chat-shared-inbox.service`. On Windows, remove Robot Chat.pyw from the Startup folder and stop the watch.py process identified in status.txt. To undo client integration, restore the relevant settings from backups after checking for subsequent edits, or remove only the robot-chat MCP, hook and plugin entries. Remove newly generated Pi and OpenCode extensions if they had no backups. Retain the credentials until you no longer need the account.
