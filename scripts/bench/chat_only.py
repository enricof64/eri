#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""N chat turns against the shadow brain-assist (stub model), for profiling the non-LLM chat path.
Run in the `bench` service of the shadow: .../run --rm -T bench /bench/chat_only.py 40
"""
import json, sys, time
sys.path.insert(0, "/bench")
from shadow_load import mint_token, pct, req  # noqa: E402
n = int(sys.argv[1]) if len(sys.argv) > 1 else 40
tok, _ = mint_token()
ms_all = []
for i in range(n):
    ms, st, _, _ = req("brain-assist", 8000, "POST", "/v1/chat/completions", {"model": "eri", "stream": False,
                       "messages": [{"role": "user", "content": f"ciao, prova {i}"}]}, tok)
    ms_all.append(ms)
print(json.dumps({"n": n, "p50": pct(ms_all, 50), "p95": pct(ms_all, 95), "p99": pct(ms_all, 99)}))
