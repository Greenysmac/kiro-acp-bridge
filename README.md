# kiro-acp-bridge

An MCP server that lets Claude Code (or any MCP client) hand coding work to the Kiro CLI agent. Claude Code calls five `kiro_*` tools; the bridge runs `kiro-cli acp` as a child process and talks to it over ACP, the Agent Client Protocol.

The orchestrator sends a task and gets back a short summary: Kiro's final message, the files it touched, how many tools it called, which permissions it was granted or refused, and the credits it spent. Kiro's file reads, retries and tool output stay in Kiro's own context window and on Kiro's bill.

Status: works with kiro-cli 2.16.2 and ACP protocol v1, tested on macOS. Linux should work but is untested. Windows is not supported.

## Requirements

- Python 3.10 or newer
- kiro-cli 2.16.2 or newer, signed in (`kiro-cli login`). Install it from Kiro's installation page: https://kiro.dev/docs/getting-started/installation/
- An MCP client such as Claude Code

## Install

```bash
git clone https://github.com/Greenysmac/kiro-acp-bridge.git
cd kiro-acp-bridge
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
export KIRO_ACP_BIN="$(which kiro-cli)"
.venv/bin/python bridge.py --selfcheck
```

The selfcheck finds kiro-cli, starts one session, prints its modes and stops it. It spends no credits. It ends with `selfcheck OK`.

The bridge looks for kiro-cli in this order: the `KIRO_ACP_BIN` environment variable, then `kiro-cli` on your PATH, then `~/.local/bin/kiro-cli`.

## Register with Claude Code

```bash
claude mcp add kiro --scope user \
  --env KIRO_ACP_BIN="$(which kiro-cli)" \
  -- "$PWD/.venv/bin/python" "$PWD/bridge.py"
```

Run that from the cloned folder. `--scope user` makes the tools available in every project; without it the bridge is added for the current project only. Or put the same thing in a project's `.mcp.json`:

```json
{
  "mcpServers": {
    "kiro": {
      "command": "/path/to/kiro-acp-bridge/.venv/bin/python",
      "args": ["/path/to/kiro-acp-bridge/bridge.py"],
      "env": { "KIRO_ACP_BIN": "/path/to/kiro-cli" }
    }
  }
}
```

Replace `/path/to/kiro-acp-bridge` with the folder you cloned into and `/path/to/kiro-cli` with the output of `which kiro-cli`. Start a new Claude Code session and `claude mcp list` shows `kiro` as connected.

## Example

Ask Claude Code something like:

> Use the kiro tools to have Kiro review src/parser.py for bugs. Read-only, a 5 minute budget. Give me its findings.

Claude Code then makes these calls:

```text
kiro_session_new(cwd="/path/to/your/project", trust="allow-readonly")
  -> "914ce7dd-a930-4fd2-bb31-a5e1003dd35c"

kiro_prompt(session_id="914ce7dd-...", text="Review src/parser.py for bugs...", budget_s=300)
  -> "job-24389169ff21"          (returns at once; Kiro works in the background)

kiro_status(ident="job-24389169ff21")
  -> {"state": "running", "elapsed_s": 41.2, "updates_buffered": 57, ...}

kiro_result(job_id="job-24389169ff21")
```

and gets back a summary like this:

```json
{
  "final_message": "Two bugs in parser.py: ...",
  "files_touched": ["src/parser.py", "tests/test_parser.py"],
  "tool_calls_by_kind": {"read": 4, "search": 2},
  "plan": [],
  "permissions": [{"title": "Running: python -m pytest -q tests/test_parser.py",
                   "decision": "denied"}],
  "usage": {"contextUsagePercentage": 3.3,
            "meteringUsage": [{"value": 0.11, "unit": "credit", "unitPlural": "credits"}],
            "turnDurationMs": 1958},
  "stop_reason": "end_turn",
  "state": "done",
  "error": null,
  "elapsed_s": 71.0,
  "raw_log": "/home/you/.kiro-acp-bridge/jobs/job-24389169ff21.jsonl"
}
```

Kiro reads and searches files without asking. Here it also tried to run the tests, which `allow-readonly` refused, and the summary says so. The same session can take a follow-up prompt once the job is done, and Kiro remembers the earlier turn.

## Tools

| Tool | What it does |
|---|---|
| `kiro_session_new(cwd, model?, agent?, trust?, allow?)` | Starts a Kiro worker in `cwd` (one `kiro-cli acp` process per session) and returns its session id |
| `kiro_prompt(session_id, text, budget_s?)` | Sends a task and returns a `job_id` at once. The default budget is 600 seconds |
| `kiro_status(ident)` | State of a job (`running`, `done`, `failed`, `cancelled`) or a session, with usage and errors |
| `kiro_result(job_id)` | The summary shown above |
| `kiro_cancel(session_id)` | Cancels the running turn |

`agent` picks a Kiro mode (kiro-cli 2.16.2 offers `kiro_default`, `kiro_planner` and `kiro_guide`; `kiro_status` on a session lists them). `model` picks a model by its Kiro id.

## Trust

Kiro asks before it writes a file, runs a command or calls an MCP tool; reading and searching files need no permission. The bridge answers every request from the `trust` setting chosen when the session starts, and records each answer in the job summary. It never asks the orchestrator and never changes the setting on its own.

| `trust` | Kiro may |
|---|---|
| `deny-all` (default) | run nothing that needs permission |
| `allow-readonly` | run tools Kiro marks as read-only (`readOnlyHint`); everything else is refused |
| `allow-list` | run tools whose title contains one of the strings in `allow`, ignoring case. Titles look like "Creating SMOKE.md", "Running: pytest -q" or "Running: @github/list_commits" |
| `allow-all` | run anything, shell commands included. Use it only in a sandbox or a throwaway checkout |

If Kiro offers no "allow" option for a request the bridge refuses it, and if it offers no "reject" option the bridge cancels the request.

## Limits

- Sessions live in the bridge's memory. Restarting the MCP server, or Claude Code, loses every session id and job id. The bridge does not reload Kiro sessions.
- No tool closes a session. Each session keeps its `kiro-cli` process until the bridge exits.
- One job at a time per session. A second `kiro_prompt` while one is running gets "session busy".
- Results arrive when the turn ends. `kiro_status` shows progress as a count of buffered updates; it does not stream Kiro's text.
- When a turn runs past `budget_s`, the bridge sends Kiro a cancel and marks the job failed.
- `files_touched` lists paths from Kiro's file tools. Files changed by a shell command are not listed.
- If Kiro refuses a `model` or `agent` value, the session starts anyway with Kiro's default, and the refusal is printed only to the bridge's stderr.
- The bridge passes no MCP servers of its own to Kiro.
- The raw log of every job, prompts and Kiro's output included, is written to `~/.kiro-acp-bridge/jobs/` and never deleted by the bridge. Set `KIRO_BRIDGE_LOGS` to keep it elsewhere.
- Process groups and `killpg` are POSIX, so the bridge does not run on Windows.

## Costs

- Every delegated task spends your Kiro credits. `kiro_status` and `kiro_result` report them under `usage.meteringUsage`.
- `bridge.py --selfcheck` and `test_policy.py` cost nothing.
- `test_bridge.py` runs against the live kiro-cli and costs about 0.2 credits.

## Tests

```bash
.venv/bin/python -m unittest test_policy -v   # trust rules, offline, free
.venv/bin/python bridge.py --selfcheck        # finds kiro-cli, starts and stops one session, free
.venv/bin/python test_bridge.py               # live kiro-cli, about 0.2 credits
```

`test_bridge.py` covers a two-turn session, a refused tool under `deny-all`, a worker killed mid-turn, and a file written end to end under `allow-all` in a temporary folder.

## How it works

The bridge starts `kiro-cli acp` with its working directory set to the session's `cwd`, in its own process group, because kiro-cli starts helper processes that inherit its pipes; stopping a session kills the whole group. It reads Kiro's newline-delimited JSON-RPC on a background thread, buffers `session/update` messages per job, answers `session/request_permission` from the trust setting, and keeps the usage figures from Kiro's `_kiro.dev/metadata` messages. It tells Kiro it has no client capabilities, so Kiro works with its own built-in tools, which the trust setting governs.

The design notes, the build tasks and an external code review are in `docs/`. The `probes/` scripts are the experiments that checked the wire behaviour against kiro-cli 2.16.2.

## License

MIT. See `LICENSE`.
