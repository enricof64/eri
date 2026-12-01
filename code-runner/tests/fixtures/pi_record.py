# SPDX-License-Identifier: AGPL-3.0-only
"""Drive `pi --mode rpc` (code-sandbox image, Pi 0.85.1) against pi_record_pi_record_fake_llm.py and dump every
stdout line: how pi_rpc_context.jsonl was recorded. Run inside the sandbox image, no network:
  docker run --rm --network none -v $PWD:/rec --entrypoint sh <code-sandbox image> -c \
    "python /rec/pi_record_pi_record_fake_llm.py 8099 4000 & sleep 1; python /rec/pi_record.py /rec/pi_rpc_context.jsonl"
"""
import json
import os
import queue
import subprocess
import sys
import threading
import time

out_path = sys.argv[1]
agent = "/tmp/agent"
os.makedirs(agent, exist_ok=True)
models = {"providers": {"eri": {"baseUrl": "http://127.0.0.1:8099/v1", "api": "openai-completions",
          "apiKey": "x", "models": [{"id": "fake", "contextWindow": 32768, "maxTokens": 4096,
          "input": ["text"], "reasoning": False,
          "compat": {"maxTokensField": "max_tokens", "supportsStore": False}}]}}}
open(f"{agent}/models.json", "w").write(json.dumps(models))
open(f"{agent}/settings.json", "w").write(json.dumps({"defaultProvider": "eri", "defaultModel": "fake",
     "quietStartup": True, "compaction": {"keepRecentTokens": 10}}))
env = {**os.environ, "PI_CODING_AGENT_DIR": agent, "PI_OFFLINE": "1"}
p = subprocess.Popen(["pi", "--mode", "rpc", "--provider", "eri", "--model", "fake", "--no-tools",
                      "--no-skills", "--no-context-files", "--session-id", "rec-1"],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=sys.stderr, env=env, text=True, cwd="/tmp")
q = queue.Queue()
threading.Thread(target=lambda: [q.put(l) for l in p.stdout], daemon=True).start()
lines = []
def send(d):
    p.stdin.write(json.dumps(d) + "\n"); p.stdin.flush()
def until(pred, t=30):
    end = time.time() + t
    while time.time() < end:
        try:
            l = q.get(timeout=0.5)
        except queue.Empty:
            continue
        lines.append(l.rstrip("\n"))
        try:
            ev = json.loads(l)
        except ValueError:
            continue
        if pred(ev):
            return ev
    raise SystemExit("timeout; got %d lines" % len(lines))
for i in range(2):
    send({"id": "prompt", "type": "prompt", "message": "say hello %d" % i})
    until(lambda e: e.get("type") == "agent_settled", 60)
    send({"id": "stats", "type": "get_session_stats"})
    until(lambda e: e.get("type") == "response" and e.get("command") == "get_session_stats")
send({"id": "compact", "type": "compact"})
until(lambda e: e.get("type") == "response" and e.get("command") == "compact", 60)
send({"id": "stats", "type": "get_session_stats"})
until(lambda e: e.get("type") == "response" and e.get("command") == "get_session_stats")
# third prompt pushes past the threshold (32768 - 16384) -> automatic compaction
send({"id": "prompt", "type": "prompt", "message": "say hello big"})
until(lambda e: e.get("type") == "agent_settled", 60)
try:
    until(lambda e: e.get("type") == "compaction_end", 20)
except SystemExit:
    pass
send({"id": "stats", "type": "get_session_stats"})
until(lambda e: e.get("type") == "response" and e.get("command") == "get_session_stats")
p.terminate()
open(out_path, "w").write("\n".join(lines) + "\n")
print("recorded", len(lines))
