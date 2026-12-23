# SPDX-License-Identifier: MPL-2.0
"""CLI of the answer-quality eval (SPEC §162). On demand only: no cron.

    python -m assist.eval run [--set NAME] [--case ID ...] [--user ID] [--verify off|on|shadow]
                              [--judge] [--compare RUN_ID] [--json]
                              [--model ALIAS] [--repeat N] [--pass-at K] [--seed S]   # SPEC §737
                              [--tool-packs off|dispatch|native]   # SPEC §180.9 arm, this process only
                              [--packs-placement head|tail]        # SPEC §180.15, this process only
    python -m assist.eval compare RUN_A RUN_B
    python -m assist.eval list
    python -m assist.eval verify-bench RUN_ID
    python -m assist.eval rescore RUN_ID          # after correcting an expectation, no model call
    python -m assist.eval cassettes [--dir DIR] [--case ID ...] [--user ID] [--json]   # SPEC §843.5: the LOOP, no live model
    python -m assist.eval check [--set NAME]      # validate a case file, no model call
    python -m assist.eval dump-prompt --out DIR [--surface chat|pill]   # the real system prompt + tools, for the A/B
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List, Optional, Sequence

from . import cases, runner


def _print_case(r: Dict[str, Any]) -> None:
    mark = "ok " if r.get("ok") else "NO "
    toks = f"{r.get('prompt_tokens') or 0}/{r.get('completion_tokens') or 0} tok"
    v = r.get("verify") or {}
    vtxt = (f" verify {v.get('ms')} ms {'!' + str(len(v['issues'])) if v.get('issues') else 'ok'}"
            if v else "")
    rep = r.get("repeat") or {}
    mark = mark if not rep.get("flaky") else "FLK"
    if r.get("quarantine"):
        mark = "QRT"
    print(f"{mark} {r['id']:<26} {str(r.get('category')):<12} {r.get('ms', 0):>7} ms  {toks}"
          f"  tools={','.join(r.get('tools') or []) or '-'}{vtxt}", flush=True)
    if rep.get("n", 1) > 1:
        print(f"      {rep['passes']}/{rep['n']} runs passed (need {rep['pass_at']})", flush=True)
    for c in r.get("checks") or []:
        if not c["ok"]:
            print(f"      x {c['check']}: {c['detail']}", flush=True)


def _print_totals(t: Dict[str, Any]) -> None:
    print(f"\nTOTAL {t['ok']}/{t['n']}  latency p50 {t['ms_p50']} ms  p95 {t['ms_p95']} ms  "
          f"tokens {t['prompt_tokens']} in / {t['completion_tokens']} out")
    if t.get("step1_ttft_ms_p50") is not None or t.get("args_valid"):
        print(f"  step 1 first token p50 {t.get('step1_ttft_ms_p50')} ms p90 {t.get('step1_ttft_ms_p90')} ms  "
              f"steps/turn {t.get('steps_mean')}  cache ratio {t.get('cache_ratio')}  "
              f"args valid {t.get('args_valid') or '-'}"
              + (f"  router recall {t['router_recall']}" if t.get("router_recall") is not None else ""))
    for q in t.get("quarantined") or []:
        print(f"  quarantined (not scored): {q['id']} {'ok' if q['ok'] else 'red'} — {q['reason']}")
    if t.get("flaky"):
        print(f"  flaky (some runs pass, some fail): {', '.join(t['flaky'])}")
    for name, c in sorted(t["categories"].items()):
        print(f"  {name:<14} {c['ok']}/{c['n']}")
    if t.get("verify"):
        v = t["verify"]
        print(f"  verify: triggered {v['triggered']}, flagged {v['flagged']}, errors {v['errors']}, "
              f"p50 {v['ms_p50']} ms, p95 {v['ms_p95']} ms")


def _print_compare(d: Dict[str, Any]) -> None:
    print(f"\nCOMPARE {d['a']} -> {d['b']}")
    for r in d["rows"]:
        if r["change"] == "same":
            continue
        print(f"  {r['change']:<12} {r['id']:<26} {r['ms_before']} -> {r['ms_after']} ms"
              + (f"  failed: {', '.join(r['failed_after'])}" if r["failed_after"] else ""))
    ta, tb = d["totals_a"], d["totals_b"]
    print(f"  pass {ta['ok']}/{ta['n']} -> {tb['ok']}/{tb['n']}   p50 {ta['ms_p50']} -> {tb['ms_p50']} ms"
          f"   p95 {ta['ms_p95']} -> {tb['ms_p95']} ms")
    print(f"  regressions: {d['regressions'] or '-'}   improvements: {d['improvements'] or '-'}")


def set_tool_packs(arm: str) -> None:
    """The A/B arm of SPEC §180.9 for THIS process only (the eval runs in
    its own `python -m`, the server keeps its configuration)."""
    import os
    from .. import config
    os.environ["TOOL_PACKS"] = "off" if arm == "off" else "on"
    if arm != "off":
        os.environ["TOOL_PACKS_MODE"] = arm
        # every surface: the set's client picks the profile (`assist` = the pill, P3)
        os.environ["TOOL_PACKS_SURFACES"] = "chat,pill"
    os.environ.pop("TOOL_PACKS_USERS", None)    # the arm applies to the eval user whoever it is
    config.reset()


def set_agent_tool_packs(arm: str, minimum: int = 0, subpacks: str = "") -> None:
    """SPEC §745 arm for THIS process only: `AGENT_TOOL_PACKS` and `AGENT_TOOL_PACKS_MIN` for `as_agent` turns;
    §745.8: `AGENT_TOOL_SUBPACKS` (the themed split of the connectors)."""
    import os
    from .. import config
    if arm:
        os.environ["AGENT_TOOL_PACKS"] = arm
    if subpacks:
        os.environ["AGENT_TOOL_SUBPACKS"] = subpacks
    if minimum:
        os.environ["AGENT_TOOL_PACKS_MIN"] = str(minimum)
    config.reset()


def set_code_mode(arm: str) -> None:
    """SPEC §997 arm for THIS process only: `CODE_MODE` (the `code_mode` pack with `run_code`), for every person of
    the run. It needs a tool-pack arm other than off and a configured code-runner sandbox."""
    import os
    from .. import config
    os.environ["CODE_MODE"] = arm
    os.environ.pop("CODE_MODE_USERS", None)
    config.reset()


def set_packs_placement(where: str) -> None:
    """SPEC §180.15: the pinned pack block at the head or the tail of the
    user message, for THIS process only."""
    import os
    from .. import config
    os.environ["TOOL_PACKS_PLACEMENT"] = where
    config.reset()


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m assist.eval", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run a case set against the live ERI (read-only)")
    r.add_argument("--set", default="default")
    r.add_argument("--case", action="append", default=[], help="only these case ids")
    r.add_argument("--user", default="")
    r.add_argument("--verify", choices=("off", "on", "shadow"), default="",
                   help="the pre-answer verification for this run (default: the server's)")
    r.add_argument("--judge", action="store_true", help="also grade `judge` rubrics with the LLM")
    r.add_argument("--compare", default="", help="a previous run id to compare with")
    r.add_argument("--json", action="store_true")
    r.add_argument("--model", default="", help="LiteLLM alias to answer with (default: the server's; SPEC §737)")
    r.add_argument("--repeat", type=int, default=0, help="run every case N times (SPEC §737)")
    r.add_argument("--pass-at", type=int, default=0, help="a case passes when K of its N runs pass (default N)")
    r.add_argument("--seed", type=int, default=None, help="base sampling seed (repetition i uses seed+i)")
    r.add_argument("--tool-packs", choices=("off", "dispatch", "native"), default="",
                   help="tool-pack arm for this run (SPEC §180.9; default: the server's TOOL_PACKS)")
    r.add_argument("--agent-tool-packs", choices=("off", "on"), default="",
                   help="SPEC §745 arm for the turns of agents (`as_agent`), this process only")
    r.add_argument("--agent-subpacks", choices=("off", "on"), default="",
                   help="SPEC §745.8 arm: themed sub-packs of the connectors (needs --agent-tool-packs on), this process only")
    r.add_argument("--agent-packs-min", type=int, default=0, help="AGENT_TOOL_PACKS_MIN for this process only")
    r.add_argument("--code-mode", choices=("off", "on"), default="",
                   help="SPEC §997 arm: offer `run_code` as the `code_mode` pack (dispatch tool packs and a code-runner needed), this process only")
    r.add_argument("--packs-placement", choices=("head", "tail"), default="",
                   help="pinned pack block placement for this run (SPEC §180.15; default: the server's)")
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    c.add_argument("--json", action="store_true")
    sub.add_parser("list")
    b = sub.add_parser("verify-bench", help="verification latency and catch rate on a saved run")
    b.add_argument("run_id")
    b.add_argument("--json", action="store_true")
    rs = sub.add_parser("rescore", help="score a saved run again with the current expectations")
    rs.add_argument("run_id")
    rs.add_argument("--set", default="")
    k = sub.add_parser("check", help="validate a case set (no model call)")
    k.add_argument("--set", default="default")
    cz = sub.add_parser("cassettes", help="score the agent loop on recorded runs: no live model, no GPU (SPEC §843.5)")
    cz.add_argument("--dir", default="", help="a folder of *.jsonl cassettes (default: brain-assist/tests/cassettes)")
    cz.add_argument("--case", action="append", default=[], help="only these cassette ids (file names without .jsonl)")
    cz.add_argument("--user", default="", help="the principal to run as (default: a synthetic one)")
    cz.add_argument("--json", action="store_true")
    dp = sub.add_parser("dump-prompt", help="write the real system prompt and tool schemas of a surface (no model call)")
    dp.add_argument("--out", required=True)
    dp.add_argument("--surface", choices=("chat", "pill"), default="chat")
    a = ap.parse_args(argv)

    if a.cmd == "cassettes":
        from . import cassettes as cz_mod
        from ..auth import Principal
        who = a.user or "eval"
        res = runner.run_sync(cz_mod.run_dir(Principal(who, (who,), "eval", who), a.dir or None, a.case or None))
        if a.json:
            print(json.dumps(res, ensure_ascii=False, indent=1, default=str))
        else:
            for r in res["results"]:
                _print_case(r)
            if res["results"]:
                _print_totals(res["totals"])
            else:
                print("no cassettes found")
        return 0 if res["ok"] else 1
    if a.cmd == "dump-prompt":
        from . import dump
        print(json.dumps(dump.write(a.out, a.surface), indent=1))
        return 0
    if a.cmd == "check":
        data = cases.load(runner.set_path(a.set))
        cats: Dict[str, int] = {}
        for x in data["cases"]:
            cats[x["category"]] = cats.get(x["category"], 0) + 1
        print(f"{data['name']}: {len(data['cases'])} cases {cats}")
        return 0
    if a.cmd == "list":
        for x in runner.list_runs():
            print(f"{x['run_id']:<40} {x['ok']}/{x['n']}  {x['model']}")
        return 0
    if a.cmd == "compare":
        d = cases.compare(runner.load_run(a.a), runner.load_run(a.b))
        print(json.dumps(d, ensure_ascii=False, indent=1)) if a.json else _print_compare(d)
        return 0
    if a.cmd == "rescore":
        run_ = runner.rescore(a.run_id, a.set)
        for r in run_["results"]:
            _print_case(r)
        _print_totals(run_["totals"])
        return 0
    if a.cmd == "verify-bench":
        d = runner.run_sync(runner.verify_bench(a.run_id))
        if a.json:
            print(json.dumps(d, ensure_ascii=False, indent=1))
        else:
            for x in d["rows"]:
                print(f"  {x['id']:<26} orig {x['orig_ms']} ms {'FLAG' if x['orig_flagged'] else 'ok'}"
                      + (f"   mutated {x.get('mut_ms')} ms {'caught' if x.get('mut_caught') else 'MISSED'}"
                         if "mut_caught" in x else ""))
            print(f"\nverify p50 {d['ms_p50']} ms p95 {d['ms_p95']} ms; mutated caught {d['caught']}/"
                  f"{d['mutated']}; flags on originals {d['orig_flagged']}/{d['n']} "
                  f"(on passing cases {d['false_alarms_on_passing']}/{d['passing']})")
        return 0

    only: List[str] = a.case
    if a.tool_packs:
        set_tool_packs(a.tool_packs)
    if a.agent_tool_packs or a.agent_packs_min or a.agent_subpacks:
        set_agent_tool_packs(a.agent_tool_packs, a.agent_packs_min, a.agent_subpacks)
    if a.code_mode:
        set_code_mode(a.code_mode)
    if a.packs_placement:
        set_packs_placement(a.packs_placement)
    run_ = runner.run_sync(runner.run(a.set, user=a.user, only=only or None, verify_mode=a.verify,
                                      use_judge=a.judge, on_case=None if a.json else _print_case,
                                      model=a.model, repeat=a.repeat or None, pass_at=a.pass_at or None,
                                      seed=a.seed))
    if a.json:
        print(json.dumps({k: v for k, v in run_.items() if k != "results"}, ensure_ascii=False, indent=1))
    else:
        _print_totals(run_["totals"])
        pol = run_["pollution"]
        print(f"\nhistory/memory pollution: {'none' if pol['ok'] else pol['hits']}")
        print(f"saved: {run_['path']}")
    if a.compare:
        d = cases.compare(runner.load_run(a.compare), run_)
        print(json.dumps(d, ensure_ascii=False, indent=1)) if a.json else _print_compare(d)
    return 0 if run_["pollution"]["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
