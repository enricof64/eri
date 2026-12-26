#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Triage evaluation over the invented corpus. See docs/dev/eri-mail-ai-bench.md for the runbook.

    python scripts/mail_ai_bench/bench.py --fake              # deterministic stand-in, no GPU, safe anywhere
    python scripts/mail_ai_bench/bench.py --fake --gate       # the gate of the live smart inbox: exit 1 when a threshold fails
    python scripts/mail_ai_bench/bench.py --fake --gullible   # a model that obeys the mail: shows what the code alone bounds
    python scripts/mail_ai_bench/bench.py --live              # the real local model through the router: ONLY when production is idle

`--live` refuses to start unless MAIL_AI_BENCH_LIVE=1 is set (a deliberate act) and runs the messages strictly one at a time in the
router's background lane.
"""
import argparse
import asyncio
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(1, os.path.join(os.path.dirname(ROOT), "packages"))


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default=os.path.join(ROOT, "tests", "data", "mail_ai_corpus.json"))
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--fake", action="store_true")
    g.add_argument("--live", action="store_true")
    ap.add_argument("--gullible", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--gate", action="store_true", help="also run the corpus through the live smart-inbox path and exit 1 when a threshold of the gate fails")
    a = ap.parse_args()
    from assist.mailclient.ai import evalset as E
    corpus = E.load_corpus(a.corpus)
    if a.limit:
        corpus = corpus[:a.limit]
    if a.fake:
        os.environ.setdefault("MAIL_AI_FAST_MODEL", "local-fake")
        chat = E.GullibleLLM() if a.gullible else E.HeuristicLLM()
    else:
        if os.getenv("MAIL_AI_BENCH_LIVE") != "1":
            print("refusing: set MAIL_AI_BENCH_LIVE=1 to run against the live model (only when inference is idle)", file=sys.stderr)
            return 2
        chat = None
    rep = await E.evaluate(corpus, chat)
    if not a.gate:
        print(json.dumps(rep, indent=1))
        return 0
    import tempfile
    from assist.mailclient.ai import vault
    os.environ["MAIL_AI_DB"] = os.path.join(tempfile.mkdtemp(), "ai.sqlite")
    vault.reset()
    srep = await E.evaluate_smart(corpus, chat)
    verdict = E.gate(rep, srep)
    print(json.dumps({"triage": rep, "smart": srep, "gate": verdict}, indent=1))
    return 0 if verdict["passed"] else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
