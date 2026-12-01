#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Assist test bench: the P0 acceptance questions, in sequence.

    python3 bench.py [--url http://127.0.0.1:8790] [--token-file F] [--rounds 3]

The token is read from a file (never from the command line: it would end up in `ps`).
Requests are SEQUENTIAL on purpose: the LLM backend is shared and measuring
in parallel would measure contention, not the Assist.
"""
import argparse
import os
import json
import statistics
import time
import urllib.request

TIMER_TOOL = {"name": "set_timer", "description": "Avvia un timer sul telefono",
              "parameters": {"type": "object", "properties": {
                  "seconds": {"type": "integer", "description": "durata in secondi"},
                  "label": {"type": "string"}}, "required": ["seconds"]},
              "risk": "low"}

CASES = [
    ("task", {"text": "Quali task ho aperti?"}),
    ("persona", {"text": "Chi è Anna?"}),
    ("luci", {"text": "Quali luci sono accese?"}),
    ("meteo", {"text": "Che tempo fa domani a Parigi?"}),
    ("timer", {"text": "Mettimi un timer di 3 minuti", "device_tools": [TIMER_TOOL]}),
    ("web", {"text": "Cerca sul web chi ha vinto l'ultimo Gran Premio di Formula 1"}),
]


def post(url, token, path, body):
    req = urllib.request.Request(url + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {token}",
                                          "Content-Type": "application/json"})
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=120) as r:
        d = json.load(r)
    return d, (time.perf_counter() - t0) * 1000


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8790")
    ap.add_argument("--token-file", default=os.getenv("BRAIN_ASSIST_TOKEN_FILE", "test-token"))
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--only", default="")
    # Like the real app: it ALWAYS announces its tools, at every turn. With
    # --no-device-all only the timer case sends them (changing prefix).
    ap.add_argument("--no-device-all", action="store_true")
    a = ap.parse_args()
    token = open(a.token_file).read().strip()
    walls = {k: [] for k, _ in CASES}
    for rnd in range(a.rounds):
        for name, body in CASES:
            if a.only and name not in a.only.split(","):
                continue
            if not a.no_device_all:
                body = dict(body, device_tools=[TIMER_TOOL])
            d, ms = post(a.url, token, "/v1/assist", body)
            t = d.get("timings", {})
            llm = [(x["ms"], x.get("prompt_tokens"), x.get("cached_tokens"), x.get("completion_tokens"))
                   for x in t.get("llm", [])]
            tools = [(x["name"], x["ms"]) for x in t.get("tools", [])]
            acts = [(x["name"], x["args"]) for x in d.get("device_actions", [])]
            walls[name].append(ms)
            print(f"[{rnd}] {name:7s} wall={ms:6.0f}ms llm={llm} tools={tools} "
                  f"actions={acts} text={d.get('text', '')[:110]!r}")
            if acts:   # completes the round trip as the app would
                for x in d["device_actions"]:
                    d2, ms2 = post(a.url, token, "/v1/assist/action_result",
                                   {"session_id": d["session_id"], "id": x["id"], "ok": True,
                                    "result": {"started": True}})
                print(f"        action_result -> {ms2:.0f}ms text={d2.get('text', '')[:80]!r}")
    print("\nmediana / max (ms):")
    for k, v in walls.items():
        if v:
            print(f"  {k:7s} {statistics.median(v):6.0f} / {max(v):6.0f}  (n={len(v)})")


if __name__ == "__main__":
    main()
