#!/usr/bin/env python3
"""Two-turn ACP demo with full wire log: proves a live, stateful Kiro worker."""
import json, os, queue, shutil, subprocess, sys, threading, time

BIN = os.environ.get("KIRO_ACP_BIN") or (os.path.abspath(_w) if (_w := shutil.which("kiro-cli")) else None)
if not BIN or not os.path.isfile(BIN):
    sys.exit("kiro-cli not found: set KIRO_ACP_BIN to its path or put kiro-cli on PATH")
CWD = os.getcwd()
T0 = time.time()
wire = []

def log(direction, obj):
    wire.append({"t": round((time.time() - T0) * 1000), "dir": direction, "msg": obj})

p = subprocess.Popen([BIN, "acp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     stderr=subprocess.DEVNULL, cwd=CWD, text=True, bufsize=1)
lines = queue.Queue()
threading.Thread(target=lambda: [lines.put(l) for l in p.stdout], daemon=True).start()

def send(obj):
    log("SENT", obj)
    p.stdin.write(json.dumps(obj) + "\n"); p.stdin.flush()

def wait_response(rid, budget):
    deadline = time.time() + budget
    while time.time() < deadline:
        try:
            raw = lines.get(timeout=1)
        except queue.Empty:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            continue
        log("RECV", msg)
        if msg.get("method") == "session/request_permission" and "id" in msg:
            denial = {"jsonrpc": "2.0", "id": msg["id"],
                      "result": {"outcome": {"outcome": "selected", "optionId": "reject_once"}}}
            send(denial)
            print("PERMISSION REQUEST from agent (" +
                  msg["params"]["toolCall"].get("title", "?") + ") -> auto-DENIED per R5",
                  file=sys.stderr)
            continue
        if msg.get("id") == rid and ("result" in msg or "error" in msg):
            return msg
    print("TIMEOUT waiting id=" + str(rid) + "; last 3 frames:", file=sys.stderr)
    for w in wire[-3:]:
        print("  ", json.dumps(w)[:300], file=sys.stderr)
    return None

send({"jsonrpc": "2.0", "id": 0, "method": "initialize",
      "params": {"protocolVersion": 1, "clientCapabilities": {},
                 "clientInfo": {"name": "kiro-acp-bridge-demo", "version": "0.0.3"}}})
wait_response(0, 15)
new = None
send({"jsonrpc": "2.0", "id": 1, "method": "session/new", "params": {"cwd": CWD, "mcpServers": []}})
new = wait_response(1, 20)
sid = new["result"]["sessionId"]

send({"jsonrpc": "2.0", "id": 2, "method": "session/prompt",
      "params": {"sessionId": sid, "prompt": [{"type": "text",
        "text": "Remember this codeword: TURBINE-47. Reply only: noted."}]}})
r1 = wait_response(2, 90)

send({"jsonrpc": "2.0", "id": 3, "method": "session/prompt",
      "params": {"sessionId": sid, "prompt": [{"type": "text",
        "text": "What was the codeword I gave you? Reply with only the codeword."}]}})
r2 = wait_response(3, 90)

p.stdin.close(); p.wait(timeout=5)

def turn_text(lo, hi):
    out = []
    for w in wire:
        if w["dir"] == "RECV" and lo <= w["t"] <= hi:
            u = w["msg"].get("params", {}).get("update", {})
            if u.get("sessionUpdate") == "agent_message_chunk":
                c = u.get("content", {})
                if c.get("type") == "text":
                    out.append(c["text"])
    return "".join(out)

summary = {
    "sessionId": sid,
    "turn1": {"stop": (r1 or {}).get("result", {}).get("stopReason", "NO RESPONSE"), "said": turn_text(0, 10**9)},
    "turn2_said_codeword": turn_text(0, 10**9),
    "frames_sent": sum(1 for w in wire if w["dir"] == "SENT"),
    "frames_recv": sum(1 for w in wire if w["dir"] == "RECV"),
    "total_ms": wire[-1]["t"],
}
with open("/tmp/acp_wire.json", "w") as f:
    json.dump(wire, f, indent=0)
print(json.dumps(summary))
compact = []
for w in wire:
    m = w["msg"]; u = m.get("params", {}).get("update", {})
    label = m.get("method") or ("response id=" + str(m.get("id")))
    if u.get("sessionUpdate"): label = "session/update · " + u["sessionUpdate"]
    if m.get("method") == "session/prompt":
        label += ' · "' + m["params"]["prompt"][0]["text"][:48] + '"'
    if "result" in m and isinstance(m["result"], dict) and "stopReason" in m["result"]:
        label += " · stopReason=" + m["result"]["stopReason"]
    if u.get("sessionUpdate") == "agent_message_chunk":
        label += ' · "' + u.get("content", {}).get("text", "")[:40] + '"'
    compact.append(f'{w["t"]:>6}ms {"→" if w["dir"]=="SENT" else "←"} {label}')
print("\n".join(compact))
