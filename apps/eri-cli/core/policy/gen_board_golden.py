# SPDX-License-Identifier: MPL-2.0
"""Regenerate `board_golden.jsonl`: the session board's rules (SPEC §779.3), replayed by Python
(`code-runner/tests/test_board.py`) and by TypeScript (`apps/eri-cli/core/test/board.test.ts`).

    python3 apps/eri-cli/core/policy/gen_board_golden.py

The expected values come from `code_runner/board.py`; a rule changed there and not in
`apps/eri-cli/core/src/board/model.ts` fails the TypeScript test, and the other way round."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "code-runner"))
from code_runner import board as B  # noqa: E402


def call(b, st):
    """One step against the Python model; returns its output (or {error})."""
    fn = st["fn"]
    try:
        if fn == "ops":
            return B.apply_ops(b, st["rev"], st["ops"], st["now"], st.get("ids"), st.get("actor", "user"), st.get("env"))
        if fn == "next":
            return B.next_card(b)
        if fn == "start":
            return B.start(b, st["card"], st["now"])
        if fn == "step":
            return B.add_step(b, st["card"], st["text"])
        if fn == "file":
            return B.add_file(b, st["card"], st["path"], st.get("op", "edit"))
        if fn == "report_done":
            return B.report_done(b, st["card"], st["summary"])
        if fn == "verify":
            return B.verify_result(b, st["card"], st["ok"], st.get("text", ""))
        if fn == "block":
            return B.block(b, st["card"], st["reason"], st.get("text", ""), st.get("pause", True))
        if fn == "back":
            return B.back_to_todo(b, st["card"])
        if fn == "recover":
            return B.recover(b)
        if fn == "settle":
            return B.settle(b)
        if fn == "ledger":
            return B.ledger(b)
        if fn == "tasks":
            return B.from_tasks(b, st["tasks"], st["now"])
        if fn == "packet":
            return B.clean_packet(b, B.find(b, st["card"]))
        if fn == "packet_hash":
            return B.packet_hash(B.clean_packet(b, B.find(b, st["card"])))
        if fn == "delta":
            return B.delta(b, st.get("changed"), st.get("snapshot", False))
    except B.BoardError as e:
        return {"error": e.code}
    raise SystemExit(f"unknown step {fn}")


def add(rev, *titles, ids=None, **kw):
    rev = "cur" if rev == 0 else rev
    ids = ids or [f"c{i + 1}" for i in range(len(titles))]
    return {"fn": "ops", "rev": rev, "ops": [{"op": "add", "title": t, "prompt": f"do {t}"} for t in titles],
            "now": 1.0, "ids": ids, **kw}


ENV = {"model": "main-m", "models": {"main-m": {}, "local-m": {}, "cloud-m": {"cloud": True, "provider": "acme"}}}

KIDS = {**ENV, "kids": True}
PRIV = {**KIDS, "private": True}

SCEN = {
    "add_run_one_at_a_time": [
        add(0, "A", "B", "C"),
        {"fn": "next"},                                   # nothing runs until the person starts it
        {"fn": "ops", "rev": "cur", "ops": [{"op": "run"}], "now": 2.0},
        {"fn": "next"},
        {"fn": "start", "card": "c1", "now": 3.0},
        {"fn": "next"},                                   # one writing card at a time
        {"fn": "step", "card": "c1", "text": "edit a.py"},
        {"fn": "file", "card": "c1", "path": "a.py"},
        {"fn": "report_done", "card": "c1", "summary": "A done"},
        {"fn": "verify", "card": "c1", "ok": True, "text": "tests pass"},
        {"fn": "next"},
        {"fn": "ledger"},
    ],
    "deps_and_rank": [
        add(0, "A", "B", "C"),
        {"fn": "ops", "rev": "cur", "ops": [{"op": "deps", "card": "c1", "deps": ["c2"]}], "now": 2.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "deps", "card": "c2", "deps": ["c1"]}], "now": 2.0},     # cycle
        {"fn": "ops", "rev": "cur", "ops": [{"op": "run"}], "now": 2.0},
        {"fn": "next"},                                   # c1 waits for c2
        {"fn": "ops", "rev": "cur", "ops": [{"op": "pause"}], "now": 3.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "move", "card": "c3", "before": "c2"}], "now": 3.0},
        {"fn": "ops", "rev": 0, "ops": [{"op": "move", "card": "c3", "before": "c2"}], "now": 3.0},         # stale
        {"fn": "ops", "rev": "cur", "ops": [{"op": "resume"}], "now": 4.0},
        {"fn": "next"},
    ],
    "verify_fail_blocks_and_retry": [
        add(0, "A", "B"),
        {"fn": "ops", "rev": "cur", "ops": [{"op": "run"}], "now": 2.0},
        {"fn": "start", "card": "c1", "now": 3.0},
        {"fn": "report_done", "card": "c1", "summary": "A"},
        {"fn": "verify", "card": "c1", "ok": False, "text": "2 tests failed"},
        {"fn": "next"},                                   # the board paused: nothing resumes by itself
        {"fn": "ops", "rev": "cur", "ops": [{"op": "retry", "card": "c1", "note": "mind the edge case"}], "now": 4.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "skip", "card": "c1"}], "now": 4.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "resume"}], "now": 5.0},
        {"fn": "next"},
    ],
    "review_each_waits_for_approve": [
        add(0, "A", "B"),
        {"fn": "ops", "rev": "cur", "ops": [{"op": "review_each", "on": True}, {"op": "run"}], "now": 2.0},
        {"fn": "start", "card": "c1", "now": 3.0},
        {"fn": "report_done", "card": "c1", "summary": "A"},
        {"fn": "verify", "card": "c1", "ok": None},
        {"fn": "next"},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "approve", "card": "c1"}], "now": 4.0},
        {"fn": "next"},
    ],
    "pause_now_and_stop": [
        add(0, "A", "B"),
        {"fn": "ops", "rev": "cur", "ops": [{"op": "run"}], "now": 2.0},
        {"fn": "start", "card": "c1", "now": 3.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "pause", "now": True}], "now": 4.0},
        {"fn": "back", "card": "c1"},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "run", "card": "c2"}], "now": 5.0},
        {"fn": "start", "card": "c2", "now": 5.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "stop", "card": "c2", "continue": False}], "now": 6.0},
        {"fn": "block", "card": "c2", "reason": "stopped", "text": "stopped by the person"},
    ],
    "crash_recovery": [
        add(0, "A", "B"),
        {"fn": "ops", "rev": "cur", "ops": [{"op": "run"}], "now": 2.0},
        {"fn": "start", "card": "c1", "now": 3.0},
        {"fn": "recover"},
        {"fn": "recover"},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "retry", "card": "c1"}], "now": 4.0},
    ],
    "closed_set_and_limits": [
        add(0, "A"),
        {"fn": "ops", "rev": "cur", "ops": [{"op": "rm", "card": "c1"}], "now": 2.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "add", "title": "x" * 121}], "now": 2.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "edit", "card": "c1", "verify": {"kind": "command"}}], "now": 2.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "edit", "card": "c1", "title": "A2", "verify": {"kind": "project_check"},
                                         "limits": {"max_steps": 9}}], "now": 2.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "run"}], "now": 3.0},
        {"fn": "start", "card": "c1", "now": 3.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "edit", "card": "c1", "prompt": "changed"}], "now": 4.0},   # running
        {"fn": "ops", "rev": "cur", "ops": [{"op": "move", "card": "c1", "after": "c1"}], "now": 4.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "run"}], "now": 4.0},                                   # one is running
    ],
    "agent_adds_are_capped": [
        add(0, "A", "B", "C", "D", "E", "F"),
        {"fn": "ops", "rev": "cur", "ops": [{"op": "add", "title": "g1"}], "now": 2.0, "ids": ["g1"], "actor": "agent"},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "add", "title": "g2"}], "now": 2.0, "ids": ["g2"], "actor": "agent"},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "add", "title": "g3"}], "now": 2.0, "ids": ["g3"], "actor": "agent"},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "add", "title": "g4"}], "now": 2.0, "ids": ["g4"], "actor": "agent"},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "skip", "card": "c1"}], "now": 2.0, "actor": "agent"},
    ],
    "delegation_needs_preview_and_confirmation": [
        add(0, "A", "B"),
        {"fn": "ops", "rev": "cur", "ops": [{"op": "delegate", "card": "c1", "to": "cloud-m"}], "now": 2.0, "env": ENV},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "delegate", "card": "c1", "to": "cloud-m", "confirm": True}], "now": 2.0, "env": ENV},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "delegate", "card": "c2", "to": "cloud-m"}], "now": 2.0, "env": ENV},   # remembered
        {"fn": "ops", "rev": "cur", "ops": [{"op": "delegate", "card": "c2", "to": "nowhere"}], "now": 2.0, "env": ENV},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "delegate", "card": "c2", "to": "local-m"}], "now": 2.0, "env": ENV},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "delegate", "card": "c2", "to": "local-m", "confirm_swap": True}], "now": 2.0, "env": ENV},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "delegate", "card": "c2", "to": "session"}], "now": 2.0, "env": ENV},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "delegate", "card": "c1", "to": "cloud-m", "confirm": True}], "now": 2.0,
         "env": {**ENV, "private": True}},                                 # private data never goes to a cloud model
        {"fn": "ops", "rev": "cur", "ops": [{"op": "run"}], "now": 3.0},
        {"fn": "start", "card": "c1", "now": 4.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "delegate", "card": "c1", "to": "session"}], "now": 5.0, "env": ENV},   # started
    ],
    "parallel_flag_and_clean_packet": [
        add(0, "A", "B", "C"),
        {"fn": "ops", "rev": "cur", "ops": [{"op": "edit", "card": "c1", "parallel_ok": True}], "now": 2.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "edit", "card": "c1", "parallel_ok": False}], "now": 2.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "delegate", "card": "c2", "to": "cloud-m", "clean": True, "confirm": True}], "now": 2.0, "env": ENV},   # no children
        {"fn": "ops", "rev": "cur", "ops": [{"op": "delegate", "card": "c2", "to": "cloud-m", "clean": True}], "now": 2.0, "env": PRIV},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "deps", "card": "c2", "deps": ["c1"]}], "now": 2.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "delegate", "card": "c2", "to": "cloud-m", "clean": True, "confirm": True}], "now": 2.0, "env": PRIV},   # dep not done
        {"fn": "ops", "rev": "cur", "ops": [{"op": "run"}], "now": 3.0},
        {"fn": "start", "card": "c1", "now": 4.0},
        {"fn": "report_done", "card": "c1", "summary": "A done, token=placeholdervalue1"},
        {"fn": "verify", "card": "c1", "ok": True, "text": ""},
        {"fn": "packet", "card": "c2"},
        {"fn": "packet_hash", "card": "c2"},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "delegate", "card": "c2", "to": "cloud-m", "clean": True, "confirm": True}], "now": 5.0, "env": PRIV},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "delegate", "card": "c3", "to": "local-m", "clean": True, "confirm_swap": True}], "now": 5.0, "env": KIDS},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "delegate", "card": "c3", "to": "session"}], "now": 5.0, "env": KIDS},
    ],
    "subagents_are_opt_in": [
        {"fn": "ops", "rev": "cur", "ops": [{"op": "subagents", "on": True}], "now": 1.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "subagents", "on": True, "cap": 9}], "now": 1.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "subagents", "on": False, "cap": 0}], "now": 1.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "subagents", "on": True, "cap": "x"}], "now": 1.0},
    ],
    "agent_plan_is_whole": [
        {"fn": "ops", "rev": "cur", "ops": [{"op": "add", "title": f"t{i}"} for i in range(5)], "now": 1.0,
         "ids": [f"g{i}" for i in range(5)], "actor": "agent_plan"},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "add", "title": "more"}], "now": 2.0, "ids": ["g9"], "actor": "agent"},
    ],
    "view_cards_are_not_run": [
        add(0, "A"),
        {"fn": "ops", "rev": "cur", "ops": [{"op": "add", "title": "mirrored", "source": "import"}], "now": 2.0, "ids": ["t_1"]},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "run", "card": "t_1"}], "now": 3.0},
        {"fn": "ops", "rev": "cur", "ops": [{"op": "run"}], "now": 3.0},
        {"fn": "start", "card": "c1", "now": 4.0},
        {"fn": "report_done", "card": "c1", "summary": "A"},
        {"fn": "verify", "card": "c1", "ok": None},
        {"fn": "next"},
    ],
    "secrets_masked_in_the_log": [
        add(0, "A"),
        {"fn": "ops", "rev": "cur", "ops": [{"op": "run"}], "now": 2.0},
        {"fn": "start", "card": "c1", "now": 3.0},
        {"fn": "step", "card": "c1", "text": "config api_key=notarealvalue123 loaded"},
        {"fn": "report_done", "card": "c1", "summary": "set password: placeholdervalue done"},
        {"fn": "delta", "changed": ["c1"]},
    ],
    "openspec_projection": [
        {"fn": "tasks", "now": 1.0, "tasks": [{"id": "1.1", "text": "Schema", "done": True},
                                              {"id": "1.2", "text": "Handler", "done": False, "current": True},
                                              {"id": "2.1", "text": "Docs", "done": False}]},
        {"fn": "tasks", "now": 2.0, "tasks": [{"id": "1.1", "text": "Schema", "done": True},
                                              {"id": "1.2", "text": "Handler", "done": True},
                                              {"id": "2.1", "text": "Docs", "done": False}]},
    ],
}


def main():
    out = []
    for name, steps in SCEN.items():
        b = B.new_board("golden")
        rec = []
        for st in steps:
            if st.get("rev") == "cur":
                st = {**st, "rev": b["rev"]}
            o = call(b, st)
            rec.append({**st, "out": o, "board": json.loads(json.dumps(b))})
        out.append({"name": name, "steps": rec})
    path = Path(__file__).resolve().parent / "board_golden.jsonl"
    path.write_text("".join(json.dumps(o, sort_keys=True, ensure_ascii=False) + "\n" for o in out), encoding="utf-8")
    print(f"{len(out)} scenarios, {sum(len(o['steps']) for o in out)} steps -> {path}")


if __name__ == "__main__":
    main()
