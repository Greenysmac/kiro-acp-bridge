#!/usr/bin/env python3
"""kiro-acp-bridge, MCP server that drives Kiro CLI as a subordinate agent over ACP.

Role translator: MCP server face toward the orchestrator, ACP client face toward
kiro-cli. The orchestrator delegates and receives summaries; Kiro's internal churn
never crosses the bridge. See docs/requirements.md / docs/design.md; wire shapes verified by
probes/ against kiro-cli 2.16.2.
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid

KIRO_BIN = os.environ.get("KIRO_ACP_BIN") or (os.path.abspath(_w) if (_w := shutil.which("kiro-cli")) else None) or os.path.expanduser("~/.local/bin/kiro-cli")
LOG_DIR = os.path.expanduser(os.environ.get("KIRO_BRIDGE_LOGS", "~/.kiro-acp-bridge/jobs"))
PROTOCOL_VERSION = 1
DEFAULT_BUDGET_S = 600
STDERR_RING = 4096


class BridgeError(Exception):
    pass


class PermissionPolicy:
    """Decides session/request_permission. Default deny-all; never silent (R5)."""

    def __init__(self, trust="deny-all", allow=None):
        if trust not in ("deny-all", "allow-readonly", "allow-list", "allow-all"):
            raise BridgeError(f"unknown trust mode: {trust}")
        self.trust = trust
        self.allow = [a.lower() for a in (allow or [])]

    def decide(self, params):
        title = (params.get("toolCall") or {}).get("title", "")
        meta = params.get("_meta") or {}
        readonly = ((meta.get("mcpAnnotations") or {}).get("readOnlyHint")) is True
        if self.trust == "allow-all":
            allow = True
        elif self.trust == "allow-readonly":
            allow = readonly
        elif self.trust == "allow-list":
            t = title.lower()
            allow = any(a in t for a in self.allow)
        else:
            allow = False
        options = params.get("options") or []
        # Fail closed (SOL #5): never fall back to an arbitrary option. If the kind we
        # want is missing: an allow with no allow-option becomes a deny; a deny with no
        # reject-option becomes outcome "cancelled" (option_id None).
        if allow:
            option_id = next((o["optionId"] for o in options
                              if str(o.get("kind", "")).startswith("allow")), None)
            if option_id is None:
                allow = False
        if not allow:
            option_id = next((o["optionId"] for o in options
                              if str(o.get("kind", "")).startswith("reject")), None)
        return allow, option_id, title


class Job:
    def __init__(self, job_id, session_id, budget_s):
        self.job_id = job_id
        self.session_id = session_id
        self.budget_s = budget_s
        self.state = "running"          # running | done | failed | cancelled
        self.stop_reason = None
        self.error = None
        self.started = time.time()
        self.updates = []               # buffered session/update payloads
        self.permissions = []           # {"title","decision"}
        self.usage = {}
        self.lock = threading.Lock()
        self.log_path = os.path.join(LOG_DIR, f"{job_id}.jsonl")

    def transition(self, new_state, stop_reason=None, error=None):
        """Atomic terminal transition, only ever leaves 'running' once (SOL #3)."""
        with self.lock:
            if self.state != "running":
                return False
            self.state = new_state
            self.stop_reason = stop_reason or self.stop_reason
            self.error = error or self.error
            return True

    def log_raw(self, direction, msg):
        try:
            with open(self.log_path, "a") as f:
                f.write(json.dumps({"t": time.time(), "dir": direction, "msg": msg}) + "\n")
        except OSError:
            pass

    def summary(self):
        with self.lock:                       # coherent snapshot (SOL #4)
            updates = list(self.updates)
            permissions = list(self.permissions)
            usage = dict(self.usage)
        text, files, tool_counts, plan = [], [], {}, []
        for u in updates:
            kind = u.get("sessionUpdate")
            if kind == "agent_message_chunk":
                c = u.get("content") or {}
                if c.get("type") == "text":
                    text.append(c.get("text", ""))
            elif kind in ("tool_call", "tool_call_update"):
                if kind == "tool_call":
                    k = u.get("kind", "other")
                    tool_counts[k] = tool_counts.get(k, 0) + 1
                raw = u.get("rawInput") or {}
                for key in ("path", "file_path", "filepath"):
                    if isinstance(raw.get(key), str):
                        files.append(raw[key])
            elif kind == "plan":
                plan = u.get("entries", [])
        return {
            "final_message": "".join(text).strip(),
            "files_touched": sorted(set(files)),
            "tool_calls_by_kind": tool_counts,
            "plan": plan,
            "permissions": permissions,
            "usage": usage,
            "stop_reason": self.stop_reason,
            "state": self.state,
            "error": self.error,
            "elapsed_s": round(time.time() - self.started, 1),
            "raw_log": self.log_path,
        }


class AcpChild:
    """One kiro-cli acp child per session. Holds stdin open for its lifetime."""

    def __init__(self, cwd, policy):
        if not os.path.isfile(KIRO_BIN):
            raise BridgeError(f"kiro binary not found at {KIRO_BIN}")
        self.cwd = cwd
        self.policy = policy
        self.session_id = None
        self.active_job = None
        self.usage = {}
        self.dead_reason = None
        self._stderr_tail = b""
        self._pending = {}              # request id -> {"event": Event, "msg": None}
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()   # guards _pending and _next_id (SOL #2)
        self.job_gate = threading.Lock()        # guards busy-check + active_job swap (SOL #1)
        self.permission_log = []                # session-level record, survives jobless requests (SOL #6)
        self._next_id = 100
        self.proc = subprocess.Popen(
            [KIRO_BIN, "acp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, cwd=cwd, text=True, bufsize=1,
            start_new_session=True)  # own process group: kiro-cli forks helpers that inherit our pipes
        threading.Thread(target=self._read_loop, daemon=True).start()
        threading.Thread(target=self._stderr_loop, daemon=True).start()

    # -- wire ---------------------------------------------------------------
    def _send(self, obj):
        with self._write_lock:
            try:
                self.proc.stdin.write(json.dumps(obj) + "\n")
                self.proc.stdin.flush()
            except (BrokenPipeError, ValueError) as e:
                raise BridgeError(f"child stdin closed: {e}")
        if self.active_job:
            self.active_job.log_raw("SENT", obj)

    def request(self, method, params, timeout):
        with self._pending_lock:
            rid = self._next_id
            self._next_id += 1
            slot = {"event": threading.Event(), "msg": None}
            self._pending[rid] = slot
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        if not slot["event"].wait(timeout):
            with self._pending_lock:
                self._pending.pop(rid, None)
            raise BridgeError(f"timeout waiting for {method} response ({timeout}s)")
        msg = slot["msg"]
        if "error" in msg:
            raise BridgeError(f"{method} error: {json.dumps(msg['error'])[:300]}")
        return msg["result"]

    def notify(self, method, params):
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    # -- reader / router (design §Router) -----------------------------------
    def _read_loop(self):
        for raw in self.proc.stdout:
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            job = self.active_job
            if job:
                job.log_raw("RECV", msg)
            method = msg.get("method")
            if method is None and "id" in msg:                 # response
                with self._pending_lock:
                    slot = self._pending.pop(msg["id"], None)
                if slot:
                    slot["msg"] = msg
                    slot["event"].set()
            elif method == "session/update":
                if job:
                    with job.lock:
                        job.updates.append(msg["params"].get("update", {}))
            elif method == "_kiro.dev/metadata":
                p = msg.get("params", {})
                # Allowlisted keys only (SOL #8), never mirror arbitrary metadata out.
                for k in ("contextUsagePercentage", "meteringUsage", "turnDurationMs"):
                    if k in p:
                        self.usage[k] = p[k]
                if job:
                    with job.lock:
                        job.usage.update(self.usage)
            elif method == "session/request_permission" and "id" in msg:
                allow, option_id, title = self.policy.decide(msg.get("params", {}))
                record = {"title": title, "decision": "allowed" if allow else "denied"}
                self.permission_log.append(record)          # recorded BEFORE send (SOL #6)
                if job:
                    with job.lock:
                        job.permissions.append(record)
                outcome = ({"outcome": "selected", "optionId": option_id}
                           if option_id else {"outcome": "cancelled"})
                self._send({"jsonrpc": "2.0", "id": msg["id"], "result": {"outcome": outcome}})
        # stdout closed -> child died
        self.dead_reason = f"child exited rc={self.proc.poll()}; stderr: " + \
            self._stderr_tail.decode(errors="replace")[-500:]
        job = self.active_job
        if job:
            job.transition("failed", error=self.dead_reason)
        with self._pending_lock:
            waiters = list(self._pending.values())
            self._pending.clear()
        for slot in waiters:
            slot["msg"] = {"error": {"message": self.dead_reason}}
            slot["event"].set()

    def _stderr_loop(self):
        while True:
            chunk = self.proc.stderr.read(512)
            if not chunk:
                return
            self._stderr_tail = (self._stderr_tail + chunk.encode())[-STDERR_RING:]

    # -- lifecycle ----------------------------------------------------------
    def start_session(self, model=None, agent=None):
        init = self.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION, "clientCapabilities": {},
            "clientInfo": {"name": "kiro-acp-bridge", "version": "0.1.0"}}, 20)
        got = init.get("protocolVersion")
        if got != PROTOCOL_VERSION:
            self.kill()
            raise BridgeError(f"protocol mismatch: bridge={PROTOCOL_VERSION} agent={got}")
        new = self.request("session/new", {"cwd": self.cwd, "mcpServers": []}, 30)
        self.session_id = new["sessionId"]
        self.modes = [m.get("id") for m in
                      (new.get("modes") or {}).get("availableModes", [])]
        for method, key, val in (("session/set_mode", "modeId", agent),
                                 ("session/set_model", "modelId", model)):
            if val:
                try:
                    self.request(method, {"sessionId": self.session_id, key: val}, 15)
                except BridgeError as e:
                    print(f"[bridge] best-effort {method} failed: {e}", file=sys.stderr)
        return self.session_id

    def kill(self):
        import signal
        try:
            os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
        except (OSError, ProcessLookupError):
            try:
                self.proc.kill()
            except OSError:
                pass


class Bridge:
    def __init__(self):
        self.children = {}   # session_id -> AcpChild
        self.jobs = {}       # job_id -> Job
        os.makedirs(LOG_DIR, exist_ok=True)

    def session_new(self, cwd, model=None, agent=None, trust="deny-all", allow=None):
        child = AcpChild(os.path.abspath(cwd), PermissionPolicy(trust, allow))
        sid = child.start_session(model=model, agent=agent)
        self.children[sid] = child
        return sid

    def prompt(self, session_id, text, budget_s=DEFAULT_BUDGET_S):
        child = self._child(session_id)
        with child.job_gate:                    # atomic busy-check + swap (SOL #1)
            if child.active_job and child.active_job.state == "running":
                raise BridgeError(f"session busy with job {child.active_job.job_id}")
            job = Job("job-" + uuid.uuid4().hex[:12], session_id, budget_s)
            self.jobs[job.job_id] = job
            child.active_job = job
        threading.Thread(target=self._run_turn, args=(child, job, text), daemon=True).start()
        return job.job_id

    def _run_turn(self, child, job, text):
        try:
            result = child.request("session/prompt", {
                "sessionId": child.session_id,
                "prompt": [{"type": "text", "text": text}]}, job.budget_s)
            sr = result.get("stopReason")
            job.transition("cancelled" if sr == "cancelled" else "done", stop_reason=sr)
        except BridgeError as e:
            if "timeout" in str(e).lower():
                try:
                    child.notify("session/cancel", {"sessionId": child.session_id})
                except BridgeError:
                    pass
                job.transition("failed", error=f"budget exceeded ({job.budget_s}s); cancel sent")
            else:
                job.transition("failed", error=str(e))

    def status(self, ident):
        if ident in self.jobs:
            j = self.jobs[ident]
            return {"job_id": j.job_id, "state": j.state, "stop_reason": j.stop_reason,
                    "elapsed_s": round(time.time() - j.started, 1),
                    "updates_buffered": len(j.updates), "usage": j.usage,
                    "error": j.error}
        child = self._child(ident)
        j = child.active_job
        return {"session_id": ident, "alive": child.proc.poll() is None,
                "modes": getattr(child, "modes", []), "usage": child.usage,
                "active_job": j.job_id if j else None,
                "state": (j.state if j else "idle"), "dead_reason": child.dead_reason}

    def result(self, job_id):
        if job_id not in self.jobs:
            raise BridgeError(f"unknown job {job_id}")
        return self.jobs[job_id].summary()

    def cancel(self, session_id):
        child = self._child(session_id)
        child.notify("session/cancel", {"sessionId": session_id})
        return {"cancelled": session_id}

    def _child(self, session_id):
        if session_id not in self.children:
            raise BridgeError(f"unknown session {session_id}")
        return self.children[session_id]


BRIDGE = Bridge()


def build_mcp():
    from mcp.server.fastmcp import FastMCP
    mcp = FastMCP("kiro")

    @mcp.tool()
    def kiro_session_new(cwd: str, model: str = "", agent: str = "",
                         trust: str = "deny-all", allow: list[str] = []) -> str:
        """Spawn a Kiro worker session. trust: deny-all|allow-readonly|allow-list|allow-all."""
        return BRIDGE.session_new(cwd, model or None, agent or None, trust, allow or None)

    @mcp.tool()
    def kiro_prompt(session_id: str, text: str, budget_s: int = DEFAULT_BUDGET_S) -> str:
        """Delegate a task. Returns a job_id immediately; poll kiro_status."""
        return BRIDGE.prompt(session_id, text, budget_s)

    @mcp.tool()
    def kiro_status(ident: str) -> dict:
        """Status of a job_id or session_id: state, usage, errors."""
        return BRIDGE.status(ident)

    @mcp.tool()
    def kiro_result(job_id: str) -> dict:
        """Condensed result: final message, files touched, tool counts, denials, usage."""
        return BRIDGE.result(job_id)

    @mcp.tool()
    def kiro_cancel(session_id: str) -> dict:
        """Cancel the running turn in a session."""
        return BRIDGE.cancel(session_id)

    return mcp


def selfcheck():
    print(f"binary: {KIRO_BIN} exists={os.path.isfile(KIRO_BIN)}")
    sid = BRIDGE.session_new(os.getcwd())
    print(f"session: {sid} modes={BRIDGE.children[sid].modes}")
    BRIDGE.children[sid].kill()
    from mcp.server.fastmcp import FastMCP  # noqa: F401  (import proves MCP side)
    print("selfcheck OK")


if __name__ == "__main__":
    if "--selfcheck" in sys.argv:
        selfcheck()
    else:
        build_mcp().run()
