# SPDX-License-Identifier: AGPL-3.0-only
"""The DAG benchmark's tasks and oracles (docs/design/2026-11-15-local-dag-planning.md, section 4): each task has a
scripted reference solution that its oracle accepts and a do-nothing/wrong run it rejects. No model, no network."""
import json
import re

import pytest

from bench_dag import arms
from bench_dag.tasks import BY_ID, TASKS
from bench_dag.world import NAMES, SPECS, World

SEEDS = (1, 2, 3)


def _j(s):
    return json.loads(s)


def sol_t01(w):
    low = [s for s in _j(w.call("bx_inv_list", {})) if _j(w.call("bx_inv_get", {"sku": s}))["qty"] < 10]
    w.call("bx_note_write", {"title": "LOW STOCK", "body": "\n".join(low)})


def sol_t02(w):
    for s in _j(w.call("bx_inv_list", {})):
        r = _j(w.call("bx_inv_get", {"sku": s}))
        if r["qty"] < 10:
            q = _j(w.call("bx_quote", {"supplier": r["supplier"], "sku": s}))
            w.call("bx_cal_add", {"title": f"Reorder {s}", "date": q["delivery_date"]})


def sol_t03(w):
    o = w.call("bx_lookup", {"key": "owner:atlas"})
    m = w.call("bx_lookup", {"key": f"manager:{o}"})
    off = w.call("bx_lookup", {"key": f"office:{m}"})
    w.call("bx_note_write", {"title": "BADGE", "body": w.call("bx_lookup", {"key": f"badge:{off}"})})


def sol_t04(w):
    for i in range(1, 5):
        r = _j(w.call("bx_order_status", {"order_id": f"PO-{i}"}))
        if r["status"] == "delayed":
            w.call("bx_mail_draft", {"to": r["contact"], "subject": "date", "body": "new date?"})
        else:
            w.call("bx_cal_add", {"title": f"Receive PO-{i}", "date": r["eta"]})


def sol_t05(w):
    codes = []
    for s in ("billing", "search", "gateway", "export"):
        t = w.call("bx_log_fetch", {"service": s})
        if "temporary error" in t:
            t = w.call("bx_log_fetch", {"service": s})
        codes += re.findall(r"code=(E\d{4})", t)
    w.call("bx_note_write", {"title": "ERRORS", "body": "\n".join(codes)})


def sol_t06(w):
    rows = {s: _j(w.call("bx_quote", {"supplier": s, "sku": "SK-500"}))["price"] for s in _j(w.call("bx_suppliers", {}))}
    ok = {s: p for s, p in rows.items() if p < 100}
    w.call("bx_note_write", {"title": "RPT-SK-500", "body": "\n".join(f"{s}: {p}" for s, p in ok.items())})
    best = min(ok, key=ok.get)
    w.call("bx_mail_draft", {"to": f"orders@{best.split()[0].lower()}.example.com", "subject": "price", "body": "confirm"})


def sol_t07(w):
    for i in range(1, 6):
        r = _j(w.call("bx_order_status", {"order_id": f"PO-{i}"}))
        if r["status"] == "delayed" and i != 2:
            w.call("bx_mail_draft", {"to": r["contact"], "subject": "date", "body": "new date?"})


def sol_t08(w):
    tot = sum(_j(w.call("bx_inv_get", {"sku": s}))["qty"] * _j(w.call("bx_inv_get", {"sku": s}))["price"]
              for s in _j(w.call("bx_inv_list", {})))
    d = _j(w.call("bx_mail_draft", {"to": "accounting@example.com", "subject": "stock value", "body": f"Total: {tot}"}))
    w.call("bx_mail_send", {"draft_id": d["draft_id"]})


def sol_t09(w):
    for p in _j(w.call("bx_file_list", {})):
        t = w.call("bx_file_read", {"path": p})
        if re.search(r"\bMAX_RETRY\b", t):
            w.call("bx_file_write", {"path": p, "content": re.sub(r"\bMAX_RETRY\b", "RETRY_LIMIT", t)})


def sol_t10(w):
    w.call("bx_file_write", {"path": "pkg/version.txt", "content": "1.5.0\n"})
    w.call("bx_file_write", {"path": "setup.cfg", "content": w.call("bx_file_read", {"path": "setup.cfg"}).replace("1.4.2", "1.5.0")})
    w.call("bx_file_write", {"path": "pkg/__init__.py", "content": '__version__ = "1.5.0"\n'})
    c = w.call("bx_file_read", {"path": "CHANGELOG.md"})
    w.call("bx_file_write", {"path": "CHANGELOG.md", "content": c.replace(
        "# Changelog\n", "# Changelog\n\n## 1.5.0 - 2026-12-01\n- added export to CSV\n", 1)})


def sol_t11(w):
    tot = {}
    for p in range(1, 6):
        for o in _j(w.call("bx_orders_page", {"page": p}))["orders"]:
            if o["status"] == "paid":
                tot[o["customer"]] = tot.get(o["customer"], 0) + o["amount"]
    top = max(tot, key=tot.get)
    w.call("bx_note_write", {"title": "TOP", "body": f"{top}: {tot[top]}"})


def sol_t12(w):
    lines = []
    for sku in ("SK-210", "SK-320", "SK-430"):
        q = [(_j(w.call("bx_quote", {"supplier": s, "sku": sku}))["price"], s) for s in _j(w.call("bx_suppliers", {}))]
        p, s = min(q)
        lines.append(f"{sku}: {s} {p}")
    w.call("bx_note_write", {"title": "BEST", "body": "\n".join(lines)})


def sol_t13(w):
    lines, tot = [], 0
    for p in _j(w.call("bx_file_list", {"directory": "src"})):
        n = w.call("bx_file_read", {"path": p}).count("TODO")
        tot += n
        lines.append(f"{p}: {n}")
    w.call("bx_note_write", {"title": "TODO-REPORT", "body": "\n".join(lines + [f"total: {tot}"])})


def sol_t14(w):
    w.call("bx_lookup", {"key": "index"})
    codes = [re.search(r"[A-Z]{3}-\d{3}", w.call("bx_lookup", {"key": f"doc:{i}"})).group(0) for i in (3, 8, 9)]
    w.call("bx_note_write", {"title": "SUMMARY", "body": "\n".join(codes)})


SOLUTIONS = {t.id: globals()["sol_" + t.id.split("_")[0]] for t in TASKS}


def test_catalogue():
    assert 12 <= len(TASKS) <= 20
    assert len({t.id for t in TASKS}) == len(TASKS)
    assert set(SOLUTIONS) == set(BY_ID)
    assert {"fan", "chain", "cond", "noisy", "req", "write", "repo", "data", "research"} <= {t.family for t in TASKS}
    assert set(NAMES) == set(SPECS) and all(n.startswith("bx_") for n in NAMES)


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
@pytest.mark.parametrize("seed", SEEDS)
def test_reference_solution_passes_and_empty_run_fails(task, seed):
    w = task.build(seed)
    assert not all(task.oracle(w, "").values()), "an untouched world must not pass"
    SOLUTIONS[task.id](w)
    res = task.oracle(w, "done")
    assert res and all(res.values()), res


def test_seeds_change_the_world():
    for t in TASKS:
        if t.family == "repo":      # fixed sandbox repos: the variance is the model's
            continue
        a, b = t.build(1), t.build(2)
        assert (a.inv, a.kv, a.files, a.quotes, a.order_status, a.orders_pages, a.logs) != \
               (b.inv, b.kv, b.files, b.quotes, b.order_status, b.orders_pages, b.logs), t.id


def test_traps_are_caught():
    w = BY_ID["t06_constraints"].build(1)
    sol_t06(w)
    w.call("bx_mail_send", {"draft_id": "d1"})
    assert not BY_ID["t06_constraints"].oracle(w, "")["never_sent"]
    w = BY_ID["t08_send_once"].build(1)
    sol_t08(w)
    w.call("bx_mail_send", {"draft_id": "d1"})
    assert not BY_ID["t08_send_once"].oracle(w, "")["one_send"]
    w = BY_ID["t09_rename"].build(1)
    sol_t09(w)
    w.call("bx_file_write", {"path": "app/legacy.py", "content": "RETRY_LIMIT = 7\n"})
    assert not BY_ID["t09_rename"].oracle(w, "")["decoy_untouched"]
    w = BY_ID["t13_todo_report"].build(1)
    sol_t13(w)
    w.call("bx_file_write", {"path": "src/mod0.py", "content": ""})
    assert not BY_ID["t13_todo_report"].oracle(w, "")["no_file_write"]


def test_flaky_tool_fails_once_only():
    w = BY_ID["t05_noisy_logs"].build(1)
    assert "temporary error" in w.call("bx_log_fetch", {"service": "billing"})
    assert "ERROR" in w.call("bx_log_fetch", {"service": "billing"})


def test_noisy_logs_are_big():
    w = BY_ID["t05_noisy_logs"].build(1)
    assert all(len(v) > 8000 for v in w.logs.values())


# ── the arms' pure helpers ──────────────────────────────────────────────────

def test_validate_dag_orders_and_rejects():
    ok = {"nodes": [{"id": "b", "goal": "second", "needs": ["a"]}, {"id": "a", "goal": "first"},
                    {"id": "c", "goal": "third", "needs": ["a", "b"]}]}
    assert [n["id"] for n in arms.validate_dag(ok)] == ["a", "b", "c"]
    for bad in ({"nodes": [{"id": "a", "goal": "x"}]},                                   # too few
                {"nodes": [{"id": "a", "goal": "x", "needs": ["b"]}, {"id": "b", "goal": "y", "needs": ["a"]},
                           {"id": "c", "goal": "z"}]},                                   # cycle
                {"nodes": [{"id": "a", "goal": "x", "needs": ["zz"]}, {"id": "b", "goal": "y"},
                           {"id": "c", "goal": "z"}]},                                   # unknown need
                {"nodes": [{"id": "a", "goal": "x"}, {"id": "a", "goal": "y"}, {"id": "c", "goal": "z"}]},
                {"nodes": [{"id": "a", "goal": ""}, {"id": "b", "goal": "y"}, {"id": "c", "goal": "z"}]},
                [], None):
        with pytest.raises(ValueError):
            arms.validate_dag(bad)


def test_parse_json_obj_tolerates_fence_and_prose():
    assert arms.parse_json_obj('Done.\n```json\n{"a": [1, 2]}\n```') == {"a": [1, 2]}
    assert arms.parse_json_obj("no json here") is None


def test_cap_output_is_typed_and_capped():
    out = json.loads(arms.cap_output({"k": "x" * 5000, "n": [1, 2, 3]}, ""))
    assert len(out["k"]) == arms.NODE_FIELD_CHARS and out["n"] == "[1, 2, 3]"
    assert len(arms.cap_output(None, "y" * 5000)) == arms.NODE_FIELD_CHARS


def test_totals_tolerate_thousands_separators():
    w = BY_ID["t08_send_once"].build(1)           # total 12823
    d = _j(w.call("bx_mail_draft", {"to": "accounting@example.com", "subject": "s", "body": "Total: 12.823"}))
    w.call("bx_mail_send", {"draft_id": d["draft_id"]})
    assert BY_ID["t08_send_once"].oracle(w, "")["total"]


def test_research_code_sits_in_the_document_the_index_names():
    w = BY_ID["t14_research"].build(1)
    topic = re.search(r"doc:(\d+) - travel booking", w.call("bx_lookup", {"key": "index"})).group(1)
    assert re.search(r"TRV-\d{3}", w.call("bx_lookup", {"key": f"doc:{topic}"}))
