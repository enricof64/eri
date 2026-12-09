#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""A/B of the conversation summary: §34 rolling summary vs §851 reversible blocks.

Runs a synthetic 48-turn conversation (12 planted facts + filler) through the REAL `assist.context`
functions (`summarize` for the rolling arm, `condense_blocks` for the block arm) with a model reached
through LiteLLM, then asks 12 recall questions per arm. Arms: `none` (last turns only), `rolling` (§34),
`blocks` (§851, summary only), `blocks+tools` (§851 with `search_history`/`expand_history`, executed over
the in-memory transcript with the same rules as `tools/history_tools.py`), `full` (every turn verbatim).
Also measures, on the server's prompt cache, how much of the prompt is a cache hit on the first request
after each condensation, and what the summariser calls cost.

    LITELLM_KEY=... LITELLM_BASE=http://host:8083/v1 \\
      PYTHONPATH=brain-assist:packages python3 brain-assist/scripts/context-eval/ab.py --reps 3 --model local-nothink

The key is read from the environment and never printed. Synthetic data only: no real conversation.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import time
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

os.environ.setdefault("CONTEXT_HISTORY", "on")
from assist import context  # noqa: E402  (after the env default)

KEEP = 4            # turns kept verbatim after a condensation
TRIGGER = 10        # condense when more turns than this are verbatim

FACTS: List[Tuple[int, str, str, str, str]] = [
    # (turn, user, assistant, question, answer regex that must match)
    (2, "For the pizza dough I use 500 g flour, 325 g water, 10 g salt and 3 g yeast.",
     "Good ratio: 65% hydration. Let it rise 8 hours in the fridge.",
     "How much water was in my pizza dough recipe?", r"325"),
    (4, "I booked flight LH1938 to Lisbon on 14 March, seat 23C.",
     "Noted: LH1938, 14 March, seat 23C. Check-in opens 24 hours before.",
     "Which seat do I have on the Lisbon flight?", r"23\s?C"),
    (6, "We decided the staging server will be the Hetzner CX42, not the AX41, because of the extra RAM.",
     "OK, CX42 for staging. I will remember that the AX41 was rejected for RAM reasons.",
     "Which Hetzner model did we choose for staging?", r"CX\s?42"),
    (9, "My dentist is Dr. Marchetti and the appointment is Thursday at 9:40.",
     "Got it: Dr. Marchetti, Thursday 9:40. Want a reminder the evening before?",
     "At what time is the dentist appointment?", r"9[:.]40"),
    (12, "To rebuild the gateway I ran: docker compose up -d --build eri-gateway",
     "That rebuilds and restarts only the eri-gateway service.",
     "Which exact command did I use to rebuild the gateway?", r"eri-gateway"),
    (15, "The electricity bill for November was 187.42 euros.",
     "Thanks. That is about 12% more than October, if October was around 167.",
     "How much was the November electricity bill?", r"187[.,]42"),
    (18, "Remember I am allergic to walnuts, so none in any recipe.",
     "Understood: no walnuts in any recipe I suggest.",
     "What am I allergic to?", r"walnut"),
    (21, "The new flat is at Via dei Tintori 18 in Turin.",
     "Via dei Tintori 18, Turin. I can look up the nearest pharmacy if you like.",
     "Which street is the new flat on?", r"Tintori"),
    (24, "Remind me to renew the passport before 2 June.",
     "I will remind you before 2 June to renew the passport.",
     "Before which date must I renew the passport?", r"2\s?June|June\s?2|2 giu"),
    (27, "At the gym I use locker number 12, combination 4471.",
     "Locker 12, combination 4471. Nobody else should know it.",
     "What is my gym locker combination?", r"4471"),
    (30, "For Giulia's birthday we picked the blue ceramic teapot from the Ginori shop.",
     "Lovely choice: the blue ceramic Ginori teapot.",
     "What gift did we choose for Giulia's birthday?", r"teapot"),
    (33, "The project deadline moved from 12 December to 19 December.",
     "Updated: the deadline is now 19 December (it was 12 December).",
     "What is the current project deadline?", r"19"),
]
FILLER_TOPICS = [
    ("What is a good stretching routine after running?", "Start with calves, hamstrings and hips, holding each stretch 30 seconds, then finish with a short walk. Avoid bouncing, breathe slowly, and repeat on both legs. If a muscle feels sharp pain rather than a pull, stop and rest it for a day."),
    ("Explain how a heat pump works in simple words.", "A heat pump moves heat instead of making it: a refrigerant absorbs heat outside, is compressed so it gets hotter, releases the heat indoors, then expands and cools to start again. That is why it can deliver three or four units of heat for one unit of electricity."),
    ("Suggest a 20 minute dinner with eggs and spinach.", "Sauté garlic in olive oil, wilt the spinach, push it aside and scramble four eggs in the pan. Finish with lemon zest and a little parmesan. Serve with toasted bread; total time about fifteen minutes."),
    ("How do I keep basil alive on a windowsill?", "Give it six hours of light, water when the top centimetre of soil is dry, pinch the flower buds, and turn the pot weekly. Avoid cold drafts at night; basil sulks below ten degrees."),
    ("What does DNS TTL mean?", "TTL is how many seconds a resolver may cache a DNS answer. Lower it before a migration so changes spread quickly, then raise it again to reduce load and latency once the new address is stable."),
    ("Give me three tips for a long train ride.", "Download offline content before leaving, bring a small snack and a refillable bottle, and choose a seat away from the doors. A neck pillow and noise-cancelling headphones make a big difference on journeys over three hours."),
    ("How should I back up a laptop?", "Use the 3-2-1 rule: three copies, two different media, one off-site. An external disk for daily versions and an encrypted cloud copy cover most cases. Test a restore once, because untested backups are only hopes."),
    ("What is the difference between a leasing and a loan for a car?", "With a loan you own the car at the end; with leasing you pay for the use and return it or buy it at a residual price. Leasing has lower monthly payments but mileage limits and fees for damage."),
    ("Recommend a way to learn 20 new Portuguese words a week.", "Use spaced repetition cards, add one example sentence per word, and speak five of them aloud each day. Group words by situation, such as the market or the train station, so they come back together."),
    ("Why does my sourdough starter smell like acetone?", "It is hungry. Feed it more often or with a higher ratio of fresh flour and water, keep it warm around 24 degrees, and discard more before feeding. The smell fades after two or three good feedings."),
    ("How do I read an electricity bill?", "Look for the fixed fee, the energy price per kWh, network charges and taxes. The consumption line shows kWh used in the period; dividing the total by it gives your real average price per kWh."),
    ("Tips for a 10 minute morning routine?", "Drink water, open the window, do two minutes of mobility, write the three tasks that matter today, and leave the phone out of the bedroom until you are dressed."),
]


def facts_by_turn() -> Dict[int, Tuple[str, str]]:
    return {t: (u, a) for t, u, a, _q, _r in FACTS}


def build_conversation(n: int = 48) -> List[Dict[str, str]]:
    fb = facts_by_turn()
    out = []
    for i in range(1, n + 1):
        if i in fb:
            u, a = fb[i]
        else:
            u, a = FILLER_TOPICS[(i * 5) % len(FILLER_TOPICS)]
            u = f"{u} (question {i})"
            a = a + f" That covers the basics for question {i}; ask if you want it more detailed."
        out.append({"user": u, "assistant": a})
    return out


SYSTEM = ("You are ERI, a personal assistant. Answer briefly, from this conversation and the tools you "
          "have.\n" + "\n".join(
              f"Tool {i}: a registered tool with a long schema description kept stable across turns so the "
              f"cached prefix is realistic. Parameters: query string, limit integer, filters object {i}."
              for i in range(1, 70)))


class LLM:
    def __init__(self, base: str, key: str, model: str):
        self.base, self.key, self.model = base.rstrip("/"), key, model
        self.stats = {"calls": 0, "prompt": 0, "completion": 0, "seconds": 0.0}

    def chat(self, messages, max_tokens=400, tools=None, temperature=0.0, count=True):
        body = {"model": self.model, "messages": messages, "max_tokens": max_tokens,
                "temperature": temperature, "chat_template_kwargs": {"enable_thinking": False}}
        if tools:
            body["tools"] = tools
        req = urllib.request.Request(self.base + "/chat/completions", json.dumps(body).encode(),
                                     {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
        t0 = time.time()
        d = json.load(urllib.request.urlopen(req, timeout=300))
        dt = time.time() - t0
        u = d.get("usage") or {}
        if count:
            self.stats["calls"] += 1
            self.stats["prompt"] += u.get("prompt_tokens", 0)
            self.stats["completion"] += u.get("completion_tokens", 0)
            self.stats["seconds"] += dt
        return d, dt

    async def caller(self, prompt: str, model: str) -> str:       # the `context.Caller` signature
        d, _ = self.chat([{"role": "user", "content": prompt}], max_tokens=3000, temperature=0.2)
        return d["choices"][0]["message"].get("content") or ""


def rec(turn: Dict[str, str]) -> Dict[str, Any]:
    return {"user": turn["user"], "answer": turn["assistant"], "tools": [], "remembered": []}


def render_turns(turns: List[Dict[str, str]]) -> List[Dict[str, str]]:
    out = []
    for t in turns:
        out += [{"role": "user", "content": t["user"]}, {"role": "assistant", "content": t["assistant"]}]
    return out


def summary_pair(summary: str, blocks: bool) -> List[Dict[str, str]]:
    if not summary:
        return []
    extra = "\n\n" + context.HIST_HINT if blocks else ""
    return [{"role": "user", "content": context.SUMMARY_OPEN + summary + extra + "]"},
            {"role": "assistant", "content": context.SUMMARY_ACK}]


def common_prefix(a: str, b: str) -> int:
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    return i


class Arm:
    """One summary strategy running over the conversation (the same cadence for every arm)."""

    def __init__(self, name: str, llm: LLM, blocks: bool):
        self.name, self.llm, self.blocks = name, llm, blocks
        self.summary = ""
        self.registry: Dict[str, Tuple[int, int]] = {}      # block id -> (first turn, last turn), 0-based
        self.folded = 0                                     # turns [0, folded) are in the summary
        self.prefix_kept: List[float] = []
        self.cache: List[Dict[str, float]] = []
        self.summ_stats = {"calls": 0, "prompt": 0, "completion": 0, "seconds": 0.0}

    def condense(self, turns: List[Dict[str, str]], upto: int) -> None:
        import asyncio
        before = dict(self.llm.stats)
        recs = [rec(t) for t in turns[self.folded:upto]]
        old = self.summary
        if self.blocks:
            self.summary, meta = asyncio.run(context.condense_blocks(old, recs, self.llm.caller))
            new = meta["new"]
            self.registry[new] = (self.folded, upto - 1)
            m = meta.get("merged")
            if m:
                kids = [self.registry[k] for k in m["children"]]
                prev = self.registry.get(m["into"]) if m["had_l1"] else None
                first = 0 if m["had_l1"] else kids[0][0]
                self.registry[m["into"]] = (first if prev is None else prev[0], kids[-1][1])
        else:
            self.summary = asyncio.run(context.summarize(old, recs, call=self.llm.caller))
        self.folded = upto
        for k in self.summ_stats:
            self.summ_stats[k] += self.llm.stats[k] - before[k]
        if old:
            self.prefix_kept.append(common_prefix(old, self.summary) / max(1, len(old)))

    # --- the tools of §851, over the in-memory transcript (same rules as tools/history_tools.py)
    def expand(self, turns, bid: str) -> str:
        sp = self.registry.get(bid)
        if not sp:
            return f"Block {bid} is not available here."
        body = "\n\n".join(f"user: {t['user']}\nassistant: {t['assistant']}" for t in turns[sp[0]:sp[1] + 1])
        return "[Original messages, verbatim]\n" + body[:6000]

    def search(self, turns, query: str) -> str:
        words = re.findall(r"\w{3,}", query.lower())[:8]
        scored = []
        for i, t in enumerate(turns[:self.folded]):
            txt = f"user: {t['user']}\nassistant: {t['assistant']}"
            s = sum(txt.lower().count(w) for w in words)
            if s:
                scored.append((s, i, txt))
        scored.sort(key=lambda x: -x[0])
        rows = []
        for _s, i, txt in scored[:5]:
            owner = next((b for b, (lo, hi) in self.registry.items() if lo <= i <= hi), "")
            rows.append(f"- block {owner}: …{txt[:260]}…".replace("\n", " "))
        return "\n".join(rows) or "No match."


TOOLS = [{"type": "function", "function": {"name": "search_history", "description":
          "Search the earlier part of this conversation (folded into the summary) by words.",
          "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
         {"type": "function", "function": {"name": "expand_history", "description":
          "Get back the original messages of one block of the summary.",
          "parameters": {"type": "object", "properties": {"block": {"type": "string"}}, "required": ["block"]}}}]


def ask(llm: LLM, arm: Optional[Arm], turns, upto: int, question: str, use_tools: bool, full: bool = False):
    if full:
        ctx = render_turns(turns)
    else:
        ctx = (summary_pair(arm.summary, arm.blocks) if arm else []) + render_turns(turns[upto - KEEP:upto])
    msgs = [{"role": "system", "content": SYSTEM}] + ctx + [{"role": "user", "content": question}]
    used = 0
    for _ in range(4):
        d, _dt = llm.chat(msgs, max_tokens=300, tools=TOOLS if use_tools else None, count=False)
        m = d["choices"][0]["message"]
        if not m.get("tool_calls"):
            return (m.get("content") or ""), used
        msgs.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": m["tool_calls"]})
        for tc in m["tool_calls"]:
            used += 1
            fn, args = tc["function"]["name"], json.loads(tc["function"].get("arguments") or "{}")
            out = arm.expand(turns, str(args.get("block"))) if fn == "expand_history" else arm.search(turns, str(args.get("query")))
            msgs.append({"role": "tool", "tool_call_id": tc["id"], "content": out})
    return "", used


def cache_probe(llm: LLM, arm: Arm, turns, n: int, old_summary: str):
    """Prompt cache on the first request after a condensation. `n` turns are done; the request of the
    turn BEFORE the condensation was [system, old summary, turns since the last fold, next message]; the
    one AFTER is [system, new summary, the kept turns, the same next message]."""
    nxt = {"role": "user", "content": "Thanks. Anything else I should remember today?"}
    before = [{"role": "system", "content": SYSTEM}] + summary_pair(old_summary, arm.blocks) + \
        render_turns(turns[arm.prev_folded:n]) + [nxt]
    llm.chat(before, max_tokens=8, count=False)
    after = [{"role": "system", "content": SYSTEM}] + summary_pair(arm.summary, arm.blocks) + \
        render_turns(turns[arm.folded:n]) + [nxt]
    d, dt = llm.chat(after, max_tokens=8, count=False)
    u = d.get("usage") or {}
    tm = d.get("timings") or {}
    cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens", tm.get("cache_n", 0))
    return {"prompt": u.get("prompt_tokens", 0), "cached": cached, "seconds": dt,
            "prompt_ms": tm.get("prompt_ms", 0.0)}


def run_rep(llm: LLM, rep: int) -> Dict[str, Any]:
    turns = build_conversation()
    arms = {"rolling": Arm("rolling", llm, False), "blocks": Arm("blocks", llm, True)}
    for a in arms.values():
        a.prev_folded = 0
    for n in range(TRIGGER + 1, len(turns) + 1):
        if n - arms["rolling"].folded > TRIGGER:           # more than TRIGGER verbatim turns: condense
            upto = n - KEEP
            for a in arms.values():
                old = a.summary
                a.prev_folded = a.folded
                a.condense(turns, upto)
                try:
                    a.cache.append(cache_probe(llm, a, turns, n, old))
                except Exception as e:  # noqa: BLE001
                    print("cache probe failed:", type(e).__name__, file=sys.stderr)
    upto = len(turns)
    res: Dict[str, Any] = {"rep": rep, "recall": {}, "tools_used": 0, "summary_tokens": {}}
    plan = [("none", None, False, False), ("rolling", arms["rolling"], False, False),
            ("blocks", arms["blocks"], False, False), ("blocks+tools", arms["blocks"], True, False),
            ("full", None, False, True)]
    for name, arm, tools, full in plan:
        hits, answers = 0, []
        for _t, _u, _a, q, rx in FACTS:
            ans, used = ask(llm, arm, turns, upto, q, tools, full)
            ok = bool(re.search(rx, ans, re.I))
            hits += ok
            answers.append((q, ok, ans[:160]))
            if name == "blocks+tools":
                res["tools_used"] += used
        res["recall"][name] = (hits, answers)
    for k in ("rolling", "blocks"):
        res["summary_tokens"][k] = round(len(arms[k].summary) / context.CHARS_PER_TOKEN)
        res[k] = {"summ": arms[k].summ_stats, "prefix_kept": arms[k].prefix_kept, "cache": arms[k].cache,
                  "summary": arms[k].summary}
    return res


def report(runs: List[Dict[str, Any]], model: str) -> str:
    L = [f"model {model}, {len(runs)} repetition(s), 48 turns, 12 recall questions per arm per repetition", ""]
    L.append("| arm | recall (hits/12 per rep) | mean |")
    L.append("|---|---|---|")
    for arm in ("none", "rolling", "blocks", "blocks+tools", "full"):
        h = [r["recall"][arm][0] for r in runs]
        L.append(f"| {arm} | {', '.join(map(str, h))} | {statistics.mean(h):.1f}/12 |")
    L.append("")
    for k in ("rolling", "blocks"):
        st = [r["summary_tokens"][k] for r in runs]
        sm = [r[k]["summ"] for r in runs]
        pk = [x for r in runs for x in r[k]["prefix_kept"]]
        ca = [c for r in runs for c in r[k]["cache"]]
        hit = [c["cached"] / c["prompt"] for c in ca if c["prompt"]]
        L.append(f"{k}: summary in context ~{statistics.mean(st):.0f} tokens; summariser calls/rep "
                 f"{statistics.mean(s['calls'] for s in sm):.1f}, tokens in/out "
                 f"{statistics.mean(s['prompt'] for s in sm):.0f}/{statistics.mean(s['completion'] for s in sm):.0f}, "
                 f"{statistics.mean(s['seconds'] for s in sm):.1f} s/rep; summary prefix kept after a condensation "
                 f"{statistics.mean(pk) * 100:.0f}% (n={len(pk)}); first request after a condensation: prompt-cache hit "
                 f"{statistics.mean(hit) * 100:.0f}% of the prompt (n={len(hit)}), "
                 f"prompt eval {statistics.mean(c['prompt_ms'] for c in ca):.0f} ms")
    L.append(f"\nblocks+tools: tool calls per rep {statistics.mean(r['tools_used'] for r in runs):.1f}")
    miss = {}
    for r in runs:
        for arm in ("rolling", "blocks", "blocks+tools"):
            for q, ok, _ans in r["recall"][arm][1]:
                if not ok:
                    miss.setdefault(arm, {}).setdefault(q, 0)
                    miss[arm][q] += 1
    for arm, d in miss.items():
        L.append(f"missed by {arm}: " + "; ".join(f"{q} (x{n})" for q, n in d.items()))
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--model", default="local-nothink")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    key, base = os.environ.get("LITELLM_KEY", ""), os.environ.get("LITELLM_BASE", "")
    if not key or not base:
        sys.exit("set LITELLM_KEY and LITELLM_BASE")
    llm = LLM(base, key, a.model)
    runs = [run_rep(llm, i + 1) for i in range(a.reps)]
    text = report(runs, a.model)
    print(text)
    if a.out:
        with open(a.out, "w") as f:
            json.dump({"report": text, "runs": runs}, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
