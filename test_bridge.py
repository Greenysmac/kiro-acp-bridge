#!/usr/bin/env python3
"""Checks for T3-T8: exercises Bridge internals against the real kiro-cli."""
import os
import sys
import tempfile
import time

import bridge as B

FAIL = 0


def check(name, cond, detail=""):
    global FAIL
    mark = "PASS" if cond else "FAIL"
    if not cond:
        FAIL += 1
    print(f"[{mark}] {name}" + (f", {detail}" if detail and not cond else ""))


def wait_done(job_id, budget=120):
    t0 = time.time()
    while time.time() - t0 < budget:
        st = B.BRIDGE.status(job_id)
        if st["state"] != "running":
            return st
        time.sleep(2)
    return B.BRIDGE.status(job_id)


# --- Scenario A: two-turn codeword under deny-all (T3, T4, T5, T6) ----------
sid = B.BRIDGE.session_new(os.getcwd(), trust="deny-all")
j1 = B.BRIDGE.prompt(sid, "Remember this codeword: TURBINE-47. Reply only: noted.")
check("T5 prompt returns job id immediately", j1.startswith("job-"))
st1 = wait_done(j1)
r1 = B.BRIDGE.result(j1)
check("T3 turn1 completes end_turn", st1["state"] == "done" and r1["stop_reason"] == "end_turn", str(st1))
j2 = B.BRIDGE.prompt(sid, "What was the codeword? Reply with only the codeword.")
r2 = (wait_done(j2), B.BRIDGE.result(j2))[1]
check("T6 summary carries recalled codeword", "TURBINE-47" in r2["final_message"], r2["final_message"][:120])
check("T6 raw log on disk", os.path.isfile(r1["raw_log"]))
check("T3 usage captured from _kiro.dev/metadata", bool(r1["usage"]) or bool(r2["usage"]), str(r1["usage"]))

# --- Scenario D: deny-all blocks a write and records the denial (T4) -------
with tempfile.TemporaryDirectory() as tmp_d:
    sid_d = B.BRIDGE.session_new(tmp_d, trust="deny-all")
    jd = B.BRIDGE.prompt(sid_d, "Create a file named DENIED.md in the current directory containing the word hello. Then reply: done.")
    wait_done(jd, budget=180)
    rd = B.BRIDGE.result(jd)
    denied = [p for p in rd["permissions"] if p["decision"] == "denied"]
    check("T4 write permission auto-denied and recorded", len(denied) >= 1, str(rd["permissions"]))
    check("T4 DENIED.md was not created", not os.path.exists(os.path.join(tmp_d, "DENIED.md")))
    B.BRIDGE.children[sid_d].kill()

# --- Scenario B: child killed mid-turn (T7) ---------------------------------
sid_b = B.BRIDGE.session_new(os.getcwd(), trust="deny-all")
jb = B.BRIDGE.prompt(sid_b, "Write a detailed 1500-word essay on the history of nonlinear editing systems. Take your time and be thorough.")
time.sleep(1.0)
B.BRIDGE.children[sid_b].kill()
stb = wait_done(jb, budget=30)
check("T7 killed child fails its job with reason", stb["state"] == "failed" and "exited" in (stb.get("error") or ""), str(stb))

# --- Scenario C: smoke test (T8): sandboxed write under allow-all ----------
with tempfile.TemporaryDirectory() as tmp:
    sid_c = B.BRIDGE.session_new(tmp, trust="allow-all")
    jc = B.BRIDGE.prompt(sid_c, "Create a file named SMOKE.md in the current directory containing exactly the word OK. Then reply: created.")
    stc = wait_done(jc, budget=180)
    rc = B.BRIDGE.result(jc)
    smoke = os.path.join(tmp, "SMOKE.md")
    ok = os.path.isfile(smoke) and "OK" in open(smoke).read()
    check("T8 smoke: worker created SMOKE.md end-to-end", stc["state"] == "done" and ok,
          f"state={stc['state']} file={os.path.isfile(smoke)} msg={rc['final_message'][:100]}")
    allowed = [p for p in rc["permissions"] if p["decision"] == "allowed"]
    print(f"      (allow-all granted {len(allowed)} tool permission(s); usage={rc['usage']})")
    B.BRIDGE.children[sid_c].kill()

B.BRIDGE.children[sid].kill()
print(f"\n{'ALL GREEN' if FAIL == 0 else str(FAIL) + ' FAILURES'}")
sys.exit(1 if FAIL else 0)
