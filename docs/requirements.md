# kiro-acp-bridge: Requirements
**Status: APPROVED by the author 2026-08-07.**
A standalone, reusable MCP server that lets an orchestrating agent (Claude Code, or any
MCP client) drive Kiro CLI as a subordinate coding agent over ACP. General-purpose tool,
not tied to one project; the author's own project is merely its first customer.

## Evidence base (no memory, per the build prompt)
- Kiro ACP docs + ACP spec v1 fetched 2026-08-07 (initialization, prompt-turn, cancellation pages).
- **Live probe**: raw initialize response from `kiro-cli acp` (2.16.2), empty clientCapabilities:
  ```json
  {"jsonrpc":"2.0","result":{"protocolVersion":1,"agentCapabilities":{"loadSession":true,
  "promptCapabilities":{"image":true,"audio":false,"embeddedContext":false},
  "mcpCapabilities":{"http":true,"sse":false},"sessionCapabilities":{},"auth":{}},
  "authMethods":[],"agentInfo":{"name":"Kiro CLI Agent","title":"Kiro CLI Agent",
  "version":"2.16.2"}},"id":0}
  ```
- Spec confirms the critical design decision is valid: *"All capabilities included in the
  initialize request are OPTIONAL"* and omitted capabilities *"MUST be treated as
  UNSUPPORTED"*, so advertising no fs/no terminal forces Kiro onto its own built-in tools.
- Wire facts that shape the design: the `session/prompt` JSON-RPC **response arrives only
  at turn end** (stopReason: end_turn | max_tokens | max_turn_requests | refusal |
  cancelled); progress streams as `session/update` notifications meanwhile. Stdin must
  stay open for the child's lifetime (EOF kills it, observed). Kiro extensions live
  under `_kiro.dev/` (commands/execute, compaction/status, etc.); usage arrives via
  `usage_update` (used/size/cost). Sessions persist in `~/.kiro/sessions/cli/`.

## R1: Role shape (the point of the tool)
The bridge is a role translator: MCP server face toward the orchestrator, ACP client
face toward Kiro. The orchestrator delegates and receives summaries; Kiro's internal
churn (file reads, retries, tool spam) never crosses the bridge. One sentence to hold:
*the orchestrator spends tokens on routing; Kiro spends credits on coding.*

## R2: ACP lifecycle
Spawn `kiro-cli acp` (ABSOLUTE path, configurable; never PATH) as a child process;
speak newline-delimited JSON-RPC 2.0 over its stdio. Implement:
initialize → session/new → session/prompt → consume session/update until the prompt
response returns → summarize. Support session/load so sessions survive across tool
calls and bridge restarts. Support session/cancel. Advertise **minimal
clientCapabilities `{}`** (validated above) and clientInfo naming the bridge.

## R3: MCP tools exposed
- `kiro_session_new(cwd, model?, agent?) → session_id`
- `kiro_prompt(session_id, text) → job_id`, **async by design**: returns a handle
  immediately (long turns outrun MCP timeouts); never blocks.
- `kiro_status(session_id | job_id) → {state: running|idle|done|failed, stopReason?,
  summary-so-far?, credits?, context_used/size?}`, polled by the orchestrator.
- `kiro_result(job_id) → condensed transcript + files-changed list + final stopReason`
- `kiro_cancel(session_id)` → session/cancel.

## R4: Condensation contract
Buffer session/update notifications per job. Return: the agent's final message,
a files-changed list (derived from tool_call/tool_call_update events), tool-call
COUNTS by kind (not transcripts), plan entries if emitted, and usage (credits/context)
from usage_update + `_kiro.dev` metadata events. Raw event log retained on disk per
job for debugging, never returned through MCP by default.

## R5: Tool-permission policy (explicit, never implicit)
With no client fs/terminal, Kiro uses its own tools, but tool approval must still be
settled. The bridge spawns the child with an explicit trust configuration passed at
`kiro_session_new` (e.g. trust-tools list or a named Kiro agent with locked
permissions). Default: read-only trust. Any permission request the protocol still
surfaces is auto-DENIED and recorded in the summary, the bridge never silently
escalates.

## R6: Failure honesty
- Child process death → all its jobs report `failed` with the last stderr captured;
  never hang the orchestrator.
- Protocol version mismatch at initialize → refuse loudly with both versions named.
- Timeouts explicit at every layer; a job that exceeds its budget is cancelled and
  reported `failed: budget`, partial summary preserved.
- Every response includes credits when known (the author's burn decisions need data).

## R7: Reusability
Zero imports from any host project; configuration (binary path, defaults, trust) via env/args;
own git repo (private) once approved; registered in any project via a standard
`.mcp.json` block (deliverable includes the exact block).

## Deliverables & gates (from the author's build prompt)
1. this requirements.md → **STOP, the author approves** ← we are here
2. design.md with the message flow
3. tasks.md, then implementation
4. smoke test: one trivial Kiro task end-to-end through the bridge
5. the exact `.mcp.json` registration block

## Addendum: full-lifecycle probe (2026-08-07, after the author asked whether it had been tested)
`probes/lifecycle_probe.py` ran the complete loop against kiro-cli 2.16.2:
initialize ok → session/new returned sessionId + **modes** (kiro_default, kiro_planner),
so R3's `agent?` maps to `session/set_mode` → session/prompt streamed
`_kiro.dev/commands/available` ×5, `_kiro.dev/mcp/server_initialized` ×3,
`_kiro.dev/metadata` ×3, `agent_message_chunk` ×1 ("OK") → response
`{"stopReason":"end_turn"}` → child exit 0. Every wire assumption above is now
observed, not documented. The probe is the seed of deliverable 4 (smoke test).

## Addendum 2: permission path verified live (2026-08-07)
`probes/two_turn_demo.py`: told to remember a codeword, Kiro invoked its @memory MCP
tool → `session/request_permission` arrived (options allow_once/allow_always/reject_once,
with `_meta.mcpAnnotations.readOnlyHint`). Response shape verified working:
`{"result":{"outcome":{"outcome":"selected","optionId":"reject_once"}}}`. After the
R5 auto-deny the agent continued gracefully ("Noted."), and recalled TURBINE-47 in
turn 2, session state proven across turns. Two turns, one denial, 11.3s end to end.
