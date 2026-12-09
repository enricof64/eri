#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Why does the model not call `search_history` / `expand_history`? (SPEC §851)

Builds the §851 block summary of a synthetic conversation ONCE per repetition (same code as `ab.py`),
caches it, then asks every recall question under many "ask variants" over the SAME summary, so the only
thing that changes between two columns is the variant:

  weak      the tool descriptions `ab.py` used so far
  real      the descriptions the server really offers (`assist.tools.history_tools.SPECS`)
  strong    real + explicit triggers ("call this BEFORE answering when the question needs an exact value")
  sys       a one-line hint in the system prompt
  marks     the summary message lists the details the summary dropped, with the value masked
  prefetch  the harness searches the folded turns with the question and injects the hits (no model decision)
  think     reasoning on; dense: the dense model

For every question it records whether the answer was right, whether the summary itself contained the
answer, whether the model called a tool first, and, when it did not and was wrong, whether it said it did
not know or gave a wrong value.

    LITELLM_KEY=... LITELLM_BASE=http://host:8083/v1 PYTHONPATH=brain-assist:packages \\
      python3 brain-assist/scripts/context-eval/diagnose.py --set easy --reps 3 --cache /tmp/ctx-cache

Synthetic data only. The key is read from the environment and never printed.
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import re
import statistics
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ab  # noqa: E402
from assist import context  # noqa: E402
from assist.tools import history_tools  # noqa: E402

# --- a harder conversation: 96 turns, exact IDs/numbers, an update and two near-duplicates ---------------
HARD_FACTS: List[Tuple[int, str, str, str, str]] = [
    (3, "The standing desk order number is 7731-ZK, delivery slot 14 January between 8 and 12.",
     "Noted: order 7731-ZK, delivery 14 January in the 8 to 12 slot.",
     "What is the order number of the standing desk?", r"7731-?ZK"),
    (6, "Our router admin page is at 192.0.2.1 and the guest network is called Tintori-Guest.",
     "OK: admin at 192.0.2.1, guest network Tintori-Guest.",
     "What is the name of the guest wifi network?", r"Tintori-?Guest"),
    (9, "Chiara's outbound flight to Porto is FR 4821 on 3 April at 06:35.",
     "Saved: FR 4821, 3 April, 06:35.",
     "At what time does Chiara's flight to Porto leave?", r"0?6[:.]35"),
    (10, "The return flight from Porto is FR 4822 on 6 April at 19:50.",
     "Saved: return FR 4822, 6 April, 19:50.",
     "What is the number of the return flight from Porto?", r"4822"),
    (12, "The booking reference of the Porto hotel is HX93KQ, two nights, 212 euros in total.",
     "Hotel booking HX93KQ, 2 nights, 212 euros.",
     "What is the booking reference of the Porto hotel?", r"HX93KQ"),
    (15, "My accountant is Dott. Brambilla, phone 011 555 0142.",
     "Dott. Brambilla, 011 555 0142.",
     "What is the accountant's phone number?", r"555\s?0142"),
    (18, "The torque for the bike's rear axle is 12 Nm and the front axle is 9 Nm.",
     "Rear 12 Nm, front 9 Nm.",
     "What is the torque for the rear axle of the bike?", r"12\s?Nm"),
    (21, "Our monthly Hetzner invoice is 48.30 euros, paid on the 5th of each month.",
     "Hetzner: 48.30 euros monthly, paid on the 5th.",
     "How much is the monthly Hetzner invoice?", r"48[.,]30"),
    (24, "The vet appointment for Milo is on 22 February at 17:15 with Dr. Sala.",
     "Milo, 22 February 17:15, Dr. Sala.",
     "With which vet is Milo's appointment?", r"Sala"),
    (27, "The new router firmware is version 4.2.17-rc3.",
     "Firmware 4.2.17-rc3 noted.",
     "Which router firmware version did I mention?", r"4\.2\.17"),
    (30, "The vaccine batch number for Milo is EL0447.",
     "Batch EL0447 for Milo's vaccine.",
     "What is the vaccine batch number for Milo?", r"EL0447"),
    (33, "Our parking spot in the new building is B-31, on level minus 2.",
     "Spot B-31, level -2.",
     "Which parking spot do we have in the new building?", r"B-?31"),
    (36, "The sourdough starter is named Gigi and was fed at 07:20.",
     "Gigi, fed at 07:20.",
     "What did we name the sourdough starter?", r"Gigi"),
    (39, "The standing desk delivery moved to 16 January, in the afternoon.",
     "Updated: the standing desk arrives on 16 January in the afternoon.",
     "On which date will the standing desk be delivered now?", r"16"),
    (42, "The F24 tax code is 1792 and the amount is 640 euros.",
     "F24 code 1792, 640 euros.",
     "What is the F24 tax code?", r"1792"),
    (45, "My running shoes are the Brooks Ghost 16 in size 43.",
     "Brooks Ghost 16, size 43.",
     "Which running shoe model do I have?", r"Ghost\s?16"),
    (48, "My conference badge number is 55812.",
     "Badge 55812.",
     "What is my conference badge number?", r"55812"),
    (51, "The NAS sits in rack unit U7 and the switch in rack unit U9.",
     "NAS in U7, switch in U9.",
     "In which rack unit is the NAS?", r"U\s?7\b"),
    (54, "The cabin booking code is MONT-2291, three nights from 8 August.",
     "Cabin MONT-2291, 3 nights from 8 August.",
     "What is the cabin booking code?", r"MONT-?2291"),
    (57, "The dentist appointment moved: it is now Friday at 11:10 instead of Thursday.",
     "Updated: Friday 11:10.",
     "At what time is the dentist appointment now?", r"11[:.]10"),
    (60, "The new savings account IBAN ends with 5521.",
     "IBAN ending 5521 noted.",
     "What are the last four digits of the new savings account IBAN?", r"5521"),
]

DONT_KNOW = re.compile(r"(do not|don't|no)\s+(have|recall|remember|know|see)|not sure|cannot find|can't find|"
                       r"not (mentioned|in (the|our) conversation)|no record|unable to|can't help|cannot help|"
                       r"didn't (mention|say|tell)|haven't (mentioned|told)|not provided|no information", re.I)


def build_hard(n: int = 96) -> List[Dict[str, str]]:
    fb = {t: (u, a) for t, u, a, _q, _r in HARD_FACTS}
    out = []
    for i in range(1, n + 1):
        if i in fb:
            u, a = fb[i]
        else:
            u, a = ab.FILLER_TOPICS[(i * 7) % len(ab.FILLER_TOPICS)]
            u = f"{u} (question {i})"
            a = a + f" That covers the basics for question {i}; ask if you want it more detailed."
        out.append({"user": u, "assistant": a})
    return out


SETS = {
    "easy": (lambda: ab.build_conversation(48), ab.FACTS),
    "hard": (lambda: build_hard(96), HARD_FACTS),
}

# --- the variants ------------------------------------------------------------------------------------
STRONG_SEARCH = ("Search the EARLIER part of this conversation (the part folded into the summary) by words. "
                 "CALL THIS FIRST, BEFORE ANSWERING, whenever the user asks for an exact value from earlier "
                 "(a number, code, date, time, name, command, price) or the summary does not show it. The "
                 "summary shortens exact values, so never answer such a question from the summary alone.")
STRONG_EXPAND = ("Get back the original messages (verbatim) of one block of the summary. Call it when the "
                 "summary mentions the topic but you need the exact wording or value, and before saying you "
                 "do not remember.")
SYS_LINE = ("Earlier parts of this conversation are folded into a summary that drops exact values. For any "
            "question about an exact detail from earlier (number, code, date, time, name) call "
            "search_history first, then answer from its result.")


def tool_specs(kind: str) -> List[Dict[str, Any]]:
    if kind == "weak":
        return ab.TOOLS
    real = [{"type": "function", "function": {"name": n, "description": d, "parameters": p}}
            for (n, d, p, _h) in history_tools.SPECS]
    if kind == "real":
        return real
    out = json.loads(json.dumps(real))
    out[0]["function"]["description"] = STRONG_SEARCH
    out[1]["function"]["description"] = STRONG_EXPAND
    return out


_NUM = re.compile(r"[A-Za-z]*\d[\w.:/-]*")
_STOP = set("the what which how did was for and that this have with from when where much many does are our "
            "mine your you who whom last now still".split())


def marks(turns: List[Dict[str, str]], upto: int, summary: str, cap: int = 14) -> str:
    """Deterministic 'dropped details' index: folded user messages holding a value (digit-bearing token)
    that the summary does not repeat, with the value masked, so the model knows something is retrievable."""
    out = []
    low = summary.lower()
    for t in turns[:upto]:
        vals = [v for v in _NUM.findall(t["user"]) if len(v) > 1]
        lost = [v for v in vals if v.lower().strip(".,") not in low]
        if lost:
            s = t["user"]
            for v in lost:
                s = s.replace(v, "…")
            out.append("- " + s[:90])
    return "\n".join(out[:cap])


def prefetch(arm: ab.Arm, turns, question: str, k: int = 3) -> str:
    words = [w for w in re.findall(r"\w{3,}", question.lower()) if w not in _STOP][:8]
    scored = []
    for i, t in enumerate(turns[:arm.folded]):
        txt = f"user: {t['user']}\nassistant: {t['assistant']}"
        hit = {w for w in words if w in txt.lower()}
        if len(hit) >= 2:
            scored.append((len(hit), i, txt))
    scored.sort(key=lambda x: -x[0])
    return "\n".join(f"- {txt[:300]}".replace("\n", " ") for _s, _i, txt in scored[:k])


VARIANTS: Dict[str, Dict[str, Any]] = {
    "rolling": dict(arm="rolling"),
    "blocks": dict(arm="blocks"),
    "weak": dict(arm="blocks", tools="weak"),
    "real": dict(arm="blocks", tools="real"),
    "strong": dict(arm="blocks", tools="strong"),
    "strong+sys": dict(arm="blocks", tools="strong", sys=True),
    "marks": dict(arm="blocks", marks=True),
    "marks+strong+sys": dict(arm="blocks", tools="strong", sys=True, marks=True),
    "prefetch": dict(arm="blocks", prefetch=True),
    "prefetch+strong": dict(arm="blocks", tools="strong", sys=True, prefetch=True),
    "prefetch+real": dict(arm="blocks", tools="real", prefetch=True),
    "marks+real": dict(arm="blocks", tools="real", marks=True),
    "real+think": dict(arm="blocks", tools="real", model="local", thinking=True),
    "strong+think": dict(arm="blocks", tools="strong", sys=True, model="local", thinking=True),
    "real+dense": dict(arm="blocks", tools="real", model="local-dense"),
    "strong+dense": dict(arm="blocks", tools="strong", sys=True, model="local-dense"),
}


class LLM2(ab.LLM):
    def chat(self, messages, max_tokens=400, tools=None, temperature=0.0, count=True, model=None, thinking=False):
        body = {"model": model or self.model, "messages": messages, "max_tokens": max_tokens,
                "temperature": temperature, "chat_template_kwargs": {"enable_thinking": bool(thinking)}}
        if tools:
            body["tools"] = tools
        req = ab.urllib.request.Request(self.base + "/chat/completions", json.dumps(body).encode(),
                                        {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
        t0 = time.time()
        d = json.load(ab.urllib.request.urlopen(req, timeout=600))
        dt = time.time() - t0
        u = d.get("usage") or {}
        if count:
            self.stats["calls"] += 1
            self.stats["prompt"] += u.get("prompt_tokens", 0)
            self.stats["completion"] += u.get("completion_tokens", 0)
            self.stats["seconds"] += dt
        return d, dt


def build_state(llm: LLM2, turns: List[Dict[str, str]]) -> Dict[str, Any]:
    arms = {"rolling": ab.Arm("rolling", llm, False), "blocks": ab.Arm("blocks", llm, True)}
    for n in range(ab.TRIGGER + 1, len(turns) + 1):
        if n - arms["rolling"].folded > ab.TRIGGER:
            for a in arms.values():
                a.condense(turns, n - ab.KEEP)
    return {k: dict(summary=a.summary, registry=a.registry, folded=a.folded, blocks=a.blocks,
                    summ=a.summ_stats) for k, a in arms.items()}


def arm_from(state: Dict[str, Any], name: str, llm: LLM2) -> ab.Arm:
    a = ab.Arm(name, llm, state["blocks"])
    a.summary, a.registry, a.folded = state["summary"], state["registry"], state["folded"]
    return a


# Questions whose answer pattern is too generic to remove from a summary without hitting other text.
NO_ABLATE = ("project deadline", "standing desk be delivered now")


def ablate(summary: str, rx: str, mode: str) -> str:
    """Simulate a lossy summary: `mask` replaces the value with an ellipsis (the topic stays, the value is
    gone: the usual way a summary loses a detail); `drop` removes every line that holds it (no trace)."""
    out = []
    for ln in summary.split("\n"):
        if re.search(rx, ln, re.I):
            if mode == "drop":
                continue
            ln = re.sub(rx, "…", ln, flags=re.I)
        out.append(ln)
    return "\n".join(out)


def ask_variant(llm: LLM2, st: Dict[str, Any], turns, question: str, v: Dict[str, Any],
                rx: str = "", mode: str = "none") -> Dict[str, Any]:
    arm = arm_from(st[v["arm"]], v["arm"], llm)
    if mode != "none" and rx:
        arm.summary = ablate(arm.summary, rx, mode)
    upto = len(turns)
    extra = ""
    if v.get("marks"):
        m = marks(turns, arm.folded, arm.summary)
        if m:
            extra += "\n\nDetails the summary does not keep (ask search_history for the value):\n" + m
    if v.get("prefetch"):
        p = prefetch(arm, turns, question)
        if p:
            extra += "\n\nEarlier messages that look related to the new question:\n" + p
    pair = ab.summary_pair(arm.summary + extra, arm.blocks) if arm.summary else []
    system = ab.SYSTEM + ("\n" + SYS_LINE if v.get("sys") else "")
    msgs = [{"role": "system", "content": system}] + pair + ab.render_turns(turns[upto - ab.KEEP:upto]) + \
        [{"role": "user", "content": question}]
    tools = tool_specs(v["tools"]) if v.get("tools") else None
    used, first_tool, ptoks, secs = 0, None, 0, 0.0
    ans = ""
    for step in range(4):
        d, dt = llm.chat(msgs, max_tokens=1500 if v.get("thinking") else 300, tools=tools, count=False,
                         model=v.get("model"), thinking=v.get("thinking", False))
        secs += dt
        ptoks += (d.get("usage") or {}).get("prompt_tokens", 0)
        m = d["choices"][0]["message"]
        if not m.get("tool_calls"):
            ans = m.get("content") or ""
            break
        if first_tool is None:
            first_tool = step == 0
        msgs.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": m["tool_calls"]})
        for tc in m["tool_calls"]:
            used += 1
            fn = tc["function"]["name"]
            args = json.loads(tc["function"].get("arguments") or "{}")
            out = arm.expand(turns, str(args.get("block"))) if fn == "expand_history" else \
                arm.search(turns, str(args.get("query")))
            msgs.append({"role": "tool", "tool_call_id": tc["id"], "content": out})
    return dict(ans=ans, used=used, ptoks=ptoks, secs=secs, summary=arm.summary, first_tool=bool(first_tool))


def run(args) -> None:
    key, base = os.environ.get("LITELLM_KEY", ""), os.environ.get("LITELLM_BASE", "")
    if not key or not base:
        sys.exit("set LITELLM_KEY and LITELLM_BASE")
    llm = LLM2(base, key, args.model)
    mk, facts = SETS[args.set]
    turns = mk()
    os.makedirs(args.cache, exist_ok=True)
    names = args.variants.split(",") if args.variants else list(VARIANTS)
    rows: List[Dict[str, Any]] = []
    for rep in range(1, args.reps + 1):
        cf = os.path.join(args.cache, f"{args.set}-{args.model}-{rep}.pkl")
        if os.path.exists(cf):
            st = pickle.load(open(cf, "rb"))
        else:
            st = build_state(llm, turns)
            pickle.dump(st, open(cf, "wb"))
        for vn in names:
            v = VARIANTS[vn]
            for _t, _u, _a, q, rx in facts:
                if args.ablate != "none" and any(k in q for k in NO_ABLATE):
                    continue
                r = ask_variant(llm, st, turns, q, v, rx, args.ablate)
                ok = bool(re.search(rx, r["ans"], re.I))
                in_sum = bool(re.search(rx, r["summary"], re.I))
                kind = "ok" if ok else ("dontknow" if DONT_KNOW.search(r["ans"]) else "wrong")
                rows.append(dict(rep=rep, variant=vn, q=q, ok=ok, in_summary=in_sum, used=r["used"],
                                 kind=kind, ptoks=r["ptoks"], secs=r["secs"], ans=r["ans"][:200]))
            print(f"rep {rep} {vn} done", file=sys.stderr, flush=True)
    if args.out:
        json.dump(rows, open(args.out, "w"), ensure_ascii=False, indent=1)
    print(report(rows, names, len(facts), args))


def report(rows, names, nq, args) -> str:
    L = [f"set={args.set} model={args.model} reps={args.reps} questions={nq}", "",
         "| variant | recall/q (mean) | summary had answer | called a tool | wrong w/o tool: dontknow / wrong | prompt tok/q | s/q |",
         "|---|---|---|---|---|---|---|"]
    for vn in names:
        rs = [r for r in rows if r["variant"] == vn]
        reps = sorted({r["rep"] for r in rs})
        rec = statistics.mean(sum(r["ok"] for r in rs if r["rep"] == p) for p in reps)
        insum = statistics.mean(sum(r["in_summary"] for r in rs if r["rep"] == p) for p in reps)
        tool = 100 * sum(1 for r in rs if r["used"]) / len(rs)
        nt = [r for r in rs if not r["ok"] and not r["used"]]
        dk = sum(r["kind"] == "dontknow" for r in nt)
        L.append(f"| {vn} | {rec:.1f}/{nq} | {insum:.1f}/{nq} | {tool:.0f}% | {dk} / {len(nt) - dk} | "
                 f"{statistics.mean(r['ptoks'] for r in rs):.0f} | {statistics.mean(r['secs'] for r in rs):.1f} |")
    # the key diagnosis: questions whose answer is NOT in the summary
    L.append("")
    L.append("Questions whose answer is NOT in the block summary (the cases where a tool is needed):")
    for vn in names:
        rs = [r for r in rows if r["variant"] == vn and not r["in_summary"]]
        if rs:
            L.append(f"- {vn}: n={len(rs)}, right {100 * sum(r['ok'] for r in rs) / len(rs):.0f}%, "
                     f"tool called {100 * sum(1 for r in rs if r['used']) / len(rs):.0f}%")
    return "\n".join(L)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=list(SETS), default="easy")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--model", default="local-nothink")
    ap.add_argument("--variants", default="")
    ap.add_argument("--cache", default="/tmp/ctx-cache")
    ap.add_argument("--ablate", choices=("none", "mask", "drop"), default="none",
                    help="remove the answer from the block summary to force a lossy summary")
    ap.add_argument("--out", default="")
    run(ap.parse_args())
