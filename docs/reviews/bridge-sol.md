# docs/reviews/bridge-sol.md: SOL adversarial review of bridge.py
**Cost: 1.31 credits · 44s · gpt-5.6-sol effort high · 2026-08-08**

FINDINGS

1. Concurrent prompts can both pass the unsynchronized busy check, overwrite active_job, and misattribute updates or permissions between jobs (bridge.py:261-268,170-195).
2. _next_id and _pending lack locking, while dead-child iteration races response and timeout removals, potentially crashing cleanup or stranding waiters until timeout (bridge.py:147-153,175-178,204-207).
3. Terminal transitions are non-atomic, so EOF can mark a job failed before _run_turn overwrites it as done (bridge.py:200-203,271-279).
4. Summary and status read or return mutable updates, permissions, and usage without their write lock, producing incoherent snapshots or serialization races (bridge.py:79-108,180-195,291-300).
5. Deny-all fails open when reject_once is absent because policy selects options[0], potentially authorizing a tool while recording “denied” (bridge.py:50-54,189-196).
6. Permission decisions are recorded only after sending and only for an active job, so send failure or a raced/missing job violates R5’s always-recorded rule (bridge.py:189-196).
7. Unbounded stdin write/flush precedes response timeout, and timeout handling sends again before marking failure, allowing an unresponsive child to leave a job running forever (bridge.py:136-152,279-288).
8. Arbitrary _kiro.dev/metadata is copied wholesale into MCP-visible usage, and results expose the raw-log path, violating R1/R4’s constrained response surface (bridge.py:103-108,183-187,293-306).

[POV: Treat the ACP child as concurrent and adversarial; use centralized locking, atomic terminal transitions, bounded writes, fail-closed permissions, and response allowlists.]



## Fable's triage (verified against code, then fixed; suite re-run ALL GREEN)
- ACCEPTED & FIXED: #1 busy-check race (job_gate lock) · #2 pending/id races (locks, snapshot iteration) · #3 non-atomic transitions (Job.transition, running-only) · #4 incoherent snapshots (summary under lock) · #5 fail-open deny (fail-closed option selection; cancelled outcome fallback), the best catch · #6 record-before-send + session-level permission_log.
- PARTIAL #8: metadata now allowlisted (contextUsagePercentage, meteringUsage, turnDurationMs). raw_log PATH kept deliberately, it's a pointer for debugging, not content through MCP.
- REFUTED-AS-STATED #7: a silent-but-alive child hits the request budget → failed; not 'forever'. The real kernel, a full stdin pipe blocking under _write_lock, is documented as a known limitation (writes are prompt-sized).
