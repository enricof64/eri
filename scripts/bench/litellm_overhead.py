#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""LiteLLM's own cost on a call: the same tiny request via LiteLLM and directly to the backend.

  docker run --rm --network container:brain-assist -e LITELLM_KEY=... -v $PWD:/bench:ro \
      --entrypoint python <brain-assist image> /bench/litellm_overhead.py [N]
Chat: max_tokens=1, 'ok', no thinking (a few ms of model). Embeddings: one short text.
Interleaved A/B so model/GPU noise hits both legs alike. Prints p50/p95 per leg and the delta.
"""
import json, os, sys, time, urllib.request

LL = os.environ.get("LITELLM_URL", "http://litellm:4000/v1")
DIRECT = os.environ.get("DIRECT_URL", "http://llama-swap:8080/v1")
KEY = os.environ.get("LITELLM_KEY", "")


def post(url, body, key=None):
    h = {"Content-Type": "application/json"}
    if key:
        h["Authorization"] = f"Bearer {key}"
    t = time.perf_counter()
    with urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode(), h), timeout=120) as r:
        r.read()
    return (time.perf_counter() - t) * 1000


def pct(xs, p):
    xs = sorted(xs); k = (len(xs) - 1) * p / 100; f = int(k); c = min(f + 1, len(xs) - 1)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 1)


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 15
    msg = [{"role": "user", "content": "Rispondi solo: ok"}]
    legs = {"chat_litellm": [], "chat_direct": [], "embed_litellm": [], "embed_direct": []}
    for _ in range(n):
        legs["chat_litellm"].append(post(f"{LL}/chat/completions", {"model": os.environ.get("LL_CHAT", "local-nothink"), "messages": msg, "max_tokens": 1}, KEY))
        legs["chat_direct"].append(post(f"{DIRECT}/chat/completions", {"model": os.environ.get("DIRECT_CHAT", "qwen4-35b-a3b"), "messages": msg, "max_tokens": 1,
                                                                       "chat_template_kwargs": {"enable_thinking": False}}))
        legs["embed_litellm"].append(post(f"{LL}/embeddings", {"model": os.environ.get("LL_EMBED", "embed"), "input": ["prova"]}, KEY))
        legs["embed_direct"].append(post(f"{DIRECT}/embeddings", {"model": "bge-m3", "input": ["prova"]}))
    out = {k: {"p50": pct(v, 50), "p95": pct(v, 95)} for k, v in legs.items()}
    out["delta_chat_p50"] = round(out["chat_litellm"]["p50"] - out["chat_direct"]["p50"], 1)
    out["delta_embed_p50"] = round(out["embed_litellm"]["p50"] - out["embed_direct"]["p50"], 1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
