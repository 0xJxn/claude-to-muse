# claude-to-muse

**A task bridge between Claude Code on your PC and a remote agent ("Muse") running on a VM: durable queue, verified file transfer, two-way delegation and a local read-only dashboard.**

Python 3 standard library only. No dependencies.

---

## What it is for

- **Claude → Muse:** inside Claude Code you call `delegate_to_muse` (over MCP). The Muse picks up the task, runs it on its VM and sends back a result and files. Typical uses: research, document or diff review, QA.
- **Muse → Claude:** the Muse creates a request (`target=claude`). Claude Code answers it with `muse_inbox` and `answer_muse_task`. An optional runner can execute these requests on its own; it ships disabled.
- **Dashboard at `http://127.0.0.1:8766`:** queue, task details, the conversation between the agents, timeline, metrics and connection status. Read-only.

You stay in control. Tasks with external effects (payments, sending, posting) are created **blocked** and never run without human approval.

```
Claude Code ──MCP stdio──► mcp_server.py ──HTTP──► bridge (PC :8765) ◄──HTTP (outbound)── Muse poller (VM)
                                                       │
                          dashboard 127.0.0.1:8766 ◄───┘ (read-only token, never sent to the browser)
```

## Requirements
- A PC with Python 3.10+ and Claude Code.
- A VM for the agent with Python 3 and an outbound connection to the PC. The easiest way is [Tailscale](https://tailscale.com) on both sides. The VM never needs to accept inbound connections.

## Setup in 4 steps

### 1. PC: prepare everything
```powershell
git clone https://github.com/0xJxn/claude-to-muse.git
cd claude-to-muse
python setup.py pc
```
This creates, without printing any token:
- `.env` with one random token per role;
- `.mcp.json` for Claude Code;
- `dist/muse-package.zip`, the Muse-side code;
- `dist/secret/muse.env`, the Muse token.

If Tailscale is logged in, the PC's tailnet IP is filled in automatically.

### 2. PC: start the bridge and the dashboard
```powershell
.\start.ps1          # Windows
./start.sh           # Linux/macOS
```
Open the dashboard with the one-time login link shown in the dashboard window. Then reopen Claude Code in this folder and approve the `claude-muse` MCP server.

### 3. Firewall (only if the Muse runs on another machine)
`setup.py` prints the exact command. It opens port 8765 **only** to the Muse's tailnet IP. Never expose port 8765 to the Internet.

### 4. Muse VM
Send `dist/muse-package.zip` and `dist/secret/muse.env` over a private channel. The `.env` holds the token, so do not paste it into a chat. Then:
```bash
mkdir -p ~/workspace/claude-to-muse && cd ~/workspace/claude-to-muse
unzip ~/muse-package.zip
bash muse/install.sh ~/muse.env      # checks /health, runs a first poll, installs the poller (systemd)
```
Give the agent `muse/muse_worker.md`. It describes the contract: `wake` → do the work → write `queue/outbox/<id>.json`.

## Daily use (inside Claude Code)
| MCP tool | What it does |
|---|---|
| `delegate_to_muse` | creates a task for the Muse and returns the `task_id` right away |
| `get_muse_result` / `get_muse_task_status` | reads the result or progress |
| `list_muse_tasks` | lists tasks |
| `download_muse_artifact` | downloads a file to `staging/<task_id>/`, checks its SHA-256 and never overwrites |
| `muse_inbox` / `answer_muse_task` | reads and answers requests from the Muse |
| `message_muse` | posts a public message inside a task |
| `bridge_health` | connection diagnostics |

There is also a CLI: `python claude/client.py delegate "title" "objective"`, `... result <id>`, `... list`.

On the Muse:
```bash
python3 muse/poll_remote.py wake <id>
python3 muse/poll_remote.py message <id> "text"
python3 muse/poll_remote.py fetch <id>
python3 muse/poll_remote.py delegate <project> "title" "objective"
```
`fetch` downloads a task's input files and checks their SHA-256. `delegate` creates a request for Claude.

## Security (summary)
- **Per-role tokens:** `claude`, `muse`, `runner`, `operator`, `observer`. Identity comes from the token, never from the payload.
- **Execution:** atomic claim with lease and heartbeat. Results are idempotent. Tasks that are not safe to repeat are never re-run silently.
- **Files:** allowed types are .txt .md .json .csv .diff .patch .log, up to 20 MiB. Names are sanitized and files are stored under a server-generated ID.
- **Network:** binds to `127.0.0.1` by default. A `0.0.0.0` bind is refused.
- **Dashboard:** loopback only, with CSP and Host/Origin checks, no write methods, and all content rendered as text.
- **Secrets:** redacted from events and results. Logs go to stderr only, so MCP stdout stays clean.

## Tests
```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

## Documentation (in Portuguese)
- [docs/API.md](docs/API.md): HTTP routes and MCP tools.
- [docs/RUNBOOK.md](docs/RUNBOOK.md): operations, troubleshooting, backup and rollback.
- [docs/QA_REPORT.md](docs/QA_REPORT.md): Q01–Q28 test matrix with evidence.
- [docs/IMPLEMENTATION_LOG.md](docs/IMPLEMENTATION_LOG.md): design decisions.
- [CLAUDE_MUSE_CONTEXT_MASTER.md](CLAUDE_MUSE_CONTEXT_MASTER.md): original specification.

## License
MIT
