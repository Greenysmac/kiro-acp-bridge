#!/usr/bin/env python3
"""Hand-test the full ACP lifecycle against kiro-cli acp. Probe only, not the bridge."""
import json, os, queue, shutil, subprocess, sys, threading, time

BIN = os.environ.get("KIRO_ACP_BIN") or (os.path.abspath(_w) if (_w := shutil.which("kiro-cli")) else None)
if not BIN or not os.path.isfile(BIN):
    sys.exit("kiro-cli not found: set KIRO_ACP_BIN to its path or put kiro-cli on PATH")
CWD = os.getcwd()

p = subprocess.Popen([BIN, "acp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     stderr=subprocess.DEVNULL, cwd=CWD, text=True, bufsize=1)
lines = queue.Queue()
threading.Thread(target=lambda: [lines.put(l) for l in p.stdout], daemon=True).start()

def send(obj):
    p.stdin.write(json.dumps(obj) + "\n"); p.stdin.flush()

def wait_response(rid, budget):
    """Collect until the JSON-RPC response with id==rid arrives; return (resp, notifications)."""
    notes, deadline = [], time.time() + budget
    while time.time() < deadline:
        try:
            raw = lines.get(timeout=1)
        except queue.Empty:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            notes.append({"UNPARSEABLE": raw[:120]}); continue
        if msg.get("id") == rid and ("result" in msg or "error" in msg):
            return msg, notes
        notes.append(msg)
    return None, notes

send({"jsonrpc": "2.0", "id": 0, "method": "initialize",
      "params": {"protocolVersion": 1, "clientCapabilities": {},
                 "clientInfo": {"name": "kiro-acp-bridge-probe", "version": "0.0.2"}}})
init, _ = wait_response(0, 15)
print("INIT:", "ok" if init and "result" in init else init)

send({"jsonrpc": "2.0", "id": 1, "method": "session/new",
      "params": {"cwd": CWD, "mcpServers": []}})
new, pre = wait_response(1, 20)
print("SESSION/NEW raw:", json.dumps(new)[:400])
sid = (new or {}).get("result", {}).get("sessionId")
if not sid:
    print("no sessionId, aborting"); p.kill(); sys.exit(1)

send({"jsonrpc": "2.0", "id": 2, "method": "session/prompt",
      "params": {"sessionId": sid,
                 "prompt": [{"type": "text",
                             "text": "Reply with the single word OK. Use no tools."}]}})
resp, notes = wait_response(2, 90)
kinds = {}
text_chunks = []
for n in notes:
    u = n.get("params", {}).get("update", {}) if isinstance(n, dict) else {}
    k = u.get("sessionUpdate") or n.get("method") or "other"
    kinds[k] = kinds.get(k, 0) + 1
    if u.get("sessionUpdate") == "agent_message_chunk":
        c = u.get("content", {})
        if c.get("type") == "text":
            text_chunks.append(c.get("text", ""))
print("PROMPT RESPONSE raw:", json.dumps(resp)[:300])
print("NOTIFICATION KINDS:", json.dumps(kinds))
print("AGENT SAID:", "".join(text_chunks)[:200])
p.stdin.close(); p.wait(timeout=5)
print("CHILD EXIT:", p.returncode)
