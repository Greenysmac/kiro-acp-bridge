# kiro-acp-bridge: Tasks
Phase 3 of 3. Implemented 2026-08-08; every check ran against the LIVE kiro-cli 2.16.2.

- [x] T1 Skeleton: FastMCP (mcp<2 pinned, 2.0 dropped FastMCP), five tools, env config, `--selfcheck` ✓
- [x] T2 AcpChild: spawn/initialize/version-guard/session-new; modes discovered (kiro_default, kiro_planner, kiro_guide) ✓
- [x] T3 Reader/Router: raw logs, futures, buffering, `_kiro.dev/metadata` capture incl. **meteringUsage credits** ✓
- [x] T4 PermissionPolicy: deny-all default verified live, memory-tool request auto-denied, recorded, turn continued ✓
- [x] T5 Async jobs: prompt returns job_id immediately; budget→cancel path implemented ✓
- [x] T6 Summarizer: TURBINE-47 recalled through full machinery; denial in summary; raw log on disk ✓
- [x] T7 Kill-child: found the real gotcha (kiro forks helpers that inherit pipes) → process-group ownership + killpg; job fails with rc and stderr tail ✓
- [x] T8 Smoke: worker CREATED SMOKE.md end-to-end in a sandbox under allow-all; deny-all variant records denial ✓ (suite ~0.2 credits)
- [x] T9 README ✓ · registered user-scope via `claude mcp add` (2026-08-08) · health-checked: `claude mcp list` → **✔ Connected** (Claude Code spawned the bridge and completed the MCP handshake) · **CLOSED 2026-08-08**: first real delegated task ran through the five `kiro_*` tools end-to-end, session_new (Sonnet 5, allow-readonly, cwd=the author's project) → prompt (job_id immediate) → status polls → result. Worker drafted that project's SCH-1..3 fixture skeletons + schema DDL as fenced chat output; read-only held (`files_touched: []`), 1.71 credits, 71s, stop_reason end_turn. Bridge COMPLETE.

- [x] T9-verify: independently re-proven from the original build session, second read-only worker answered a spec query correctly through the MCP tools (task 2.1 + 15 remaining; 1 read call, 0.17cr, end_turn)
