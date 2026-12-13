# kiro-acp-bridge: Design
Phase 2 of 3 (requirements APPROVED by the author 2026-08-07 → this design → tasks).
Everything here is grounded in the two probes under `probes/`, no speculative wire behavior.

## Shape

```
Claude Code (orchestrator)
     │  MCP over stdio (request/response)
     ▼
┌───────────────────────────────────────────────┐
│ kiro-acp-bridge  (Python 3, one process)      │
│                                               │
│  MCP face: FastMCP server                     │
│   kiro_session_new · kiro_prompt · kiro_status│
│   kiro_result · kiro_cancel                   │
│                                               │
│  Core: SessionManager                         │
│   session_id → Child { proc, reader thread,   │
│                        jobs, event log }      │
│                                               │
│  ACP face: newline JSON-RPC client            │
│   per-child stdin writer + stdout reader      │
└──────────────┬────────────────────────────────┘
               │  ACP over stdio (one child per session)
               ▼
        kiro-cli acp   (absolute path, cwd = session cwd)
```

**One child process per session.** Clean death semantics (a dead child fails exactly one
session), per-session cwd, per-session trust config. Bridge restart → `session/load`
against a fresh child recovers the conversation (Kiro persists in `~/.kiro/sessions/cli/`).

## Message flow: one delegated task

```
Claude                bridge                          kiro-cli acp
  │ kiro_session_new     │                                  │
  │────────────────────► │ spawn child (abs path, cwd)      │
  │                      │ initialize {caps:{}} ──────────► │
  │                      │ ◄────────── result: v1, modes    │
  │                      │ session/new {cwd,mcpServers:[]}► │
  │                      │ ◄────────── sessionId, modes     │
  │ ◄─── session_id ─────│ (set_mode if agent≠default)      │
  │                      │                                  │
  │ kiro_prompt(text)    │                                  │
  │────────────────────► │ register job → job_id            │
  │ ◄──── job_id ────────│ session/prompt ────────────────► │
  │      (immediately)   │                                  │
  │                      │ ◄── session/update ×N (buffered) │
  │                      │ ◄── _kiro.dev/metadata (usage)   │
  │                      │ ◄── session/request_permission   │
  │                      │ ──► reject_once (policy, logged) │
  │                      │ ◄── response {stopReason}        │
  │                      │ job → done, summary built        │
  │ kiro_status(job_id)  │                                  │
  │────────────────────► │ (running… then done)             │
  │ kiro_result(job_id)  │                                  │
  │────────────────────► │ condensed summary                │
```

## Components

1. **AcpChild**: spawns `KIRO_BIN acp` (env `KIRO_ACP_BIN`, falling back to `kiro-cli` on PATH made absolute, then
   `~/.local/bin/kiro-cli`). Owns stdin (held open for
   child lifetime, EOF kills it, observed), a daemon reader thread on stdout, stderr
   to a ring buffer (last 4KB kept for failure reports). Line-buffered ndjson both ways.
2. **Router** (in reader thread), every inbound frame is appended raw to the job's
   event log on disk, then routed:
   - response with known request id → resolve pending future
   - `session/update` → append to the active job's buffer
   - `_kiro.dev/metadata` → update session usage (contextUsagePercentage observed;
     credit fields parsed when present)
   - `session/request_permission` → **PermissionPolicy** decides; default deny
     (`{"outcome":{"outcome":"selected","optionId":"reject_once"}}`, verified shape);
     the decision is stamped into the job summary
   - unknown methods → logged, never fatal
3. **JobStore**: `job_id → {state: running|done|failed|cancelled, buffer, summary,
   stopReason, usage, permission_events}`. `kiro_prompt` registers the job and returns
   immediately (MCP timeout safety); the prompt's JSON-RPC response (arrives only at
   turn end, verified) transitions it.
4. **Summarizer**: from the buffer: final agent text (joined message chunks), files
   touched (from tool_call titles/rawInput paths), tool-call counts by kind, plan
   entries, denied-permission list, usage. Raw firehose stays on disk
   (`~/.kiro-acp-bridge/jobs/<job_id>.jsonl`), never crosses MCP by default.
5. **PermissionPolicy**: per-session config at `kiro_session_new`:
   `trust: "deny-all" (default) | "allow-readonly" | "allow-list": [...]`.
   `allow-readonly` uses the observed `_meta.mcpAnnotations.readOnlyHint` to allow
   reads and deny writes. Every decision logged; escalation never silent (R5).
6. **Failure paths** (R6), child exit → all its jobs `failed` with last stderr;
   initialize version ≠ 1 → refuse loudly naming both; per-job budget (default 600s)
   → `session/cancel`, job `failed: budget`, partial summary kept.

## MCP registration (deliverable 5, final form at implement time)
```json
{ "mcpServers": { "kiro": {
    "command": "python3",
    "args": ["/path/to/kiro-acp-bridge/bridge.py"],
    "env": { "KIRO_ACP_BIN": "/path/to/kiro-cli" } } } }
```

## Dependencies
`mcp` (FastMCP), the one dependency, justified: hand-rolling the MCP side risks
protocol drift for zero gain. ACP side is stdlib only (json, subprocess, threading).

## Out of scope (v1)
Client fs/terminal capabilities (the whole point is not having them) · streaming
partial results through MCP · multiple children per session · Windows.
