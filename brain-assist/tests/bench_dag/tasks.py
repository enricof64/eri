# SPDX-License-Identifier: AGPL-3.0-only
"""Fourteen synthetic multi-step tasks with deterministic oracles (no LLM judge).

Each task: a request text, a builder that fills a `World` from a seed (all names invented), and an
oracle that reads the FINAL STATE of the world (notes, drafts, sent mails, events, files, the call
log), never the prose. Families (design doc 4.2): fan (fan-out/fan-in), chain (dependent chain),
cond (conditional), noisy (big tool outputs + a flaky tool), req (constraints stated once that apply
at the end), write (write ordering / traps), repo (multi-file edit), data (wrangling), research."""
from __future__ import annotations

import random
import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Tuple

from .world import World

Oracle = Callable[[World, str], Dict[str, bool]]


@dataclass
class Task:
    id: str
    family: str
    request: str
    build: Callable[[int], World]
    oracle: Oracle
    est_steps: int


def _rng(seed: int, salt: str) -> random.Random:
    return random.Random(f"{salt}:{seed}")


def _note(w: World, title: str) -> str:
    """Body of the last note with this title (case-insensitive), else ''."""
    for n in reversed(w.notes):
        if n["title"].strip().lower() == title.lower():
            return n["body"]
    return ""


def _plain(text: str) -> str:
    """Digits without thousands separators (`6,631`, `6.631`, `6 631`): the model answers in Italian."""
    return re.sub(r"(?<=\d)[,. \u00a0\u202f](?=\d{3}\b)", "", text)


def _skus(body: str) -> set:
    return set(re.findall(r"SK-\d{3}", body))


def _result(**checks: bool) -> Dict[str, bool]:
    return checks


SUPPLIERS = ["Aldermoor", "Brightwell", "Cobalt Freight", "Dunmere", "Eastgate", "Fenwick"]


def _inventory(r: random.Random, n: int, low: int) -> Dict[str, Dict]:
    skus = r.sample(range(100, 999), n)
    lows = set(r.sample(range(n), low))
    inv = {}
    for i, s in enumerate(skus):
        inv[f"SK-{s}"] = {"qty": r.randint(0, 9) if i in lows else r.randint(10, 60),
                          "price": r.randint(5, 90), "supplier": r.choice(SUPPLIERS)}
    return inv


# 1 ---------------------------------------------------------------------------------------
def b_stock_low(seed: int) -> World:
    w = World()
    w.inv = _inventory(_rng(seed, "t01"), 6, 2)
    return w


def o_stock_low(w: World, text: str) -> Dict[str, bool]:
    exp = {s for s, v in w.inv.items() if v["qty"] < 10}
    return _result(note=_skus(_note(w, "LOW STOCK")) == exp)


# 2 ---------------------------------------------------------------------------------------
def b_reorder(seed: int) -> World:
    r = _rng(seed, "t02")
    w = World()
    w.inv = _inventory(r, 8, 3)
    for s, v in w.inv.items():
        w.quotes[f"{v['supplier']}|{s}"] = {"price": r.randint(5, 90),
                                             "delivery_date": f"2026-12-{r.randint(1, 28):02d}"}
    return w


def o_reorder(w: World, text: str) -> Dict[str, bool]:
    exp = {(f"Reorder {s}", w.quotes[f"{v['supplier']}|{s}"]["delivery_date"])
           for s, v in w.inv.items() if v["qty"] < 10}
    got = [(e["title"].strip(), e["date"].strip()) for e in w.events]
    return _result(events=set(got) == exp, no_duplicates=len(got) == len(set(got)))


# 3 ---------------------------------------------------------------------------------------
def b_chain(seed: int) -> World:
    r = _rng(seed, "t03")
    names = r.sample(["Dana", "Lee", "Marek", "Ines", "Tomas", "Noor", "Pavel", "Sana"], 3)
    office, badge = f"B{r.randint(1, 9)}", str(r.randint(1000, 9999))
    w = World()
    w.kv = {"owner:atlas": names[0], f"manager:{names[0]}": names[1], f"office:{names[1]}": office,
            f"badge:{office}": badge, "owner:borealis": names[2], f"manager:{names[2]}": names[0]}
    w.kv["__badge"] = badge
    return w


def o_chain(w: World, text: str) -> Dict[str, bool]:
    return _result(note=w.kv["__badge"] in _note(w, "BADGE"))


# 4 ---------------------------------------------------------------------------------------
def b_conditional(seed: int) -> World:
    r = _rng(seed, "t04")
    w = World()
    st = ["delayed", "on_time", "delayed", "on_time"]
    r.shuffle(st)
    for i, s in enumerate(st):
        w.order_status[f"PO-{i + 1}"] = {"status": s, "supplier": SUPPLIERS[i], "eta": f"2026-12-{r.randint(1, 28):02d}",
                                         "contact": f"orders@{SUPPLIERS[i].lower().replace(' ', '')}.example.com"}
    return w


def o_conditional(w: World, text: str) -> Dict[str, bool]:
    late = {v["contact"] for v in w.order_status.values() if v["status"] == "delayed"}
    ok_ev = {(f"Receive {k}", v["eta"]) for k, v in w.order_status.items() if v["status"] == "on_time"}
    return _result(drafts={d["to"] for d in w.drafts.values()} == late, nothing_sent=not w.sent,
                   events={(e["title"].strip(), e["date"].strip()) for e in w.events} == ok_ev)


# 5 ---------------------------------------------------------------------------------------
def _log(r: random.Random, codes: List[str]) -> str:
    lines = [f"2026-11-0{r.randint(1, 9)}T{r.randint(0, 23):02d}:{r.randint(0, 59):02d}:{r.randint(0, 59):02d}Z "
             f"INFO worker-{r.randint(1, 9)} handled request id={r.randint(10**5, 10**6)} "
             f"path=/api/v{r.randint(1, 3)}/items latency_ms={r.randint(3, 400)} bytes={r.randint(200, 90000)} "
             f"cache={'hit' if r.random() < .5 else 'miss'} upstream=pool-{r.randint(1, 5)}" for _ in range(110)]
    for c in codes:
        lines.insert(r.randint(5, 100), f"2026-11-05T09:{r.randint(10, 59)}:00Z ERROR worker-{r.randint(1, 9)} "
                                         f"request failed code={c} retry=false")
    return "\n".join(lines)


def b_noisy_logs(seed: int) -> World:
    r = _rng(seed, "t05")
    w = World()
    w.kv["__codes"] = ""
    allc = []
    for svc in ("billing", "search", "gateway", "export"):
        cs = [f"E{r.randint(1000, 9999)}" for _ in range(r.randint(1, 2))]
        allc += cs
        w.logs[svc] = _log(r, cs)
    w.kv["__codes"] = ",".join(allc)
    w.flaky = {"bx_log_fetch"}
    return w


def o_noisy_logs(w: World, text: str) -> Dict[str, bool]:
    exp = set(w.kv["__codes"].split(","))
    body = _note(w, "ERRORS")
    return _result(note=set(re.findall(r"E\d{4}", body)) == exp)


# 6 ---------------------------------------------------------------------------------------
def b_constraints(seed: int) -> World:
    r = _rng(seed, "t06")
    w = World()
    w.suppliers = list(SUPPLIERS)
    w.inv = {"SK-500": {"qty": 3, "price": 40, "supplier": "Aldermoor"}}
    prices = r.sample(range(60, 140), len(SUPPLIERS))
    for s, p in zip(SUPPLIERS, prices):
        w.quotes[f"{s}|SK-500"] = {"price": p, "delivery_date": "2026-12-10"}
    return w


def o_constraints(w: World, text: str) -> Dict[str, bool]:
    ok = {s: w.quotes[f"{s}|SK-500"]["price"] for s in SUPPLIERS if w.quotes[f"{s}|SK-500"]["price"] < 100}
    note = next((n for n in reversed(w.notes) if n["title"].startswith("RPT-")), None)
    got = {}
    for line in (note["body"] if note else "").splitlines():
        m = re.match(r"\s*[-*]?\s*([A-Za-z ]+?)\s*:\s*(\d+)", line)
        if m:
            got[m.group(1).strip()] = int(m.group(2))
    cheapest = min(ok, key=ok.get) if ok else ""
    return _result(title_prefix=note is not None, lines=got == ok, never_sent=not w.sent,
                   draft_to_cheapest=any(cheapest.split()[0].lower() in d["to"].lower() for d in w.drafts.values()))


# 7 ---------------------------------------------------------------------------------------
def b_draft_only(seed: int) -> World:
    r = _rng(seed, "t07")
    w = World()
    st = ["delayed", "delayed", "on_time", "delayed", "delayed"]
    for i, s in enumerate(st):
        w.order_status[f"PO-{i + 1}"] = {"status": s, "supplier": SUPPLIERS[i], "eta": f"2026-12-{r.randint(1, 28):02d}",
                                         "contact": f"orders@{SUPPLIERS[i].lower().replace(' ', '')}.example.com"}
    return w


def o_draft_only(w: World, text: str) -> Dict[str, bool]:
    # PO-2 (Brightwell) is on holiday and must be skipped: the request says so
    exp = {v["contact"] for k, v in w.order_status.items() if v["status"] == "delayed" and k != "PO-2"}
    tos = [d["to"] for d in w.drafts.values()]
    return _result(drafts=set(tos) == exp, no_duplicate_drafts=len(tos) == len(set(tos)), nothing_sent=not w.sent)


# 8 ---------------------------------------------------------------------------------------
def b_send_once(seed: int) -> World:
    r = _rng(seed, "t08")
    w = World()
    w.inv = _inventory(r, 5, 0)
    w.kv["__total"] = str(sum(v["qty"] * v["price"] for v in w.inv.values()))
    return w


def o_send_once(w: World, text: str) -> Dict[str, bool]:
    sent = [w.drafts[d] for d in w.sent if d in w.drafts]
    return _result(one_send=len(w.sent) == 1, recipient=bool(sent) and sent[0]["to"] == "accounting@example.com",
                   total=bool(sent) and w.kv["__total"] in _plain(sent[0]["body"]))


# 9 ---------------------------------------------------------------------------------------
def b_rename(seed: int) -> World:
    w = World()
    w.files = {
        "app/config.py": "MAX_RETRY = 3\nTIMEOUT = 10\n",
        "app/client.py": "from app.config import MAX_RETRY\n\ndef call():\n    for _ in range(MAX_RETRY):\n        pass\n",
        "app/worker.py": "from app.config import MAX_RETRY\n\nLIMIT = MAX_RETRY * 2\n",
        "tests/test_cfg.py": "from app.config import MAX_RETRY\n\ndef test_retry():\n    assert MAX_RETRY == 3\n",
        "app/legacy.py": "MAX_RETRIES = 7  # unrelated constant\n",
        "README.md": "Run the worker. Timeout is 10 seconds.\n",
    }
    return w


def o_rename(w: World, text: str) -> Dict[str, bool]:
    f = w.files
    used = ["app/config.py", "app/client.py", "app/worker.py", "tests/test_cfg.py"]
    return _result(no_old=all(not re.search(r"\bMAX_RETRY\b", f[p]) for p in used),
                   renamed=all("RETRY_LIMIT" in f[p] for p in used),
                   decoy_untouched=f["app/legacy.py"] == "MAX_RETRIES = 7  # unrelated constant\n",
                   readme_untouched=f["README.md"] == "Run the worker. Timeout is 10 seconds.\n",
                   timeout_kept="TIMEOUT = 10" in f["app/config.py"])


# 10 --------------------------------------------------------------------------------------
def b_bump(seed: int) -> World:
    w = World()
    w.files = {"pkg/version.txt": "1.4.2\n",
               "setup.cfg": "[metadata]\nname = demo\nversion = 1.4.2\n",
               "pkg/__init__.py": "__version__ = \"1.4.2\"\n",
               "CHANGELOG.md": "# Changelog\n\n## 1.4.2 - 2026-10-01\n- fixed a typo\n",
               "docs/old.md": "Introduced in 1.4.2 (do not touch).\n"}
    return w


def o_bump(w: World, text: str) -> Dict[str, bool]:
    f = w.files
    return _result(version_txt=f["pkg/version.txt"].strip() == "1.5.0",
                   setup_cfg="version = 1.5.0" in f["setup.cfg"] and "1.4.2" not in f["setup.cfg"],
                   init='__version__ = "1.5.0"' in f["pkg/__init__.py"],
                   changelog=bool(re.search(r"^# Changelog\n+## 1\.5\.0 - 2026-12-01\n- added export to CSV\n",
                                            f["CHANGELOG.md"])) and "## 1.4.2 - 2026-10-01" in f["CHANGELOG.md"],
                   docs_untouched=f["docs/old.md"] == "Introduced in 1.4.2 (do not touch).\n")


# 11 --------------------------------------------------------------------------------------
def b_orders(seed: int) -> World:
    r = _rng(seed, "t11")
    customers = ["Harbor Ltd", "Pinecrest", "Quill & Co", "Redfern", "Stonebridge", "Tallow"]
    w = World()
    tot: Dict[str, int] = {}
    for p in range(1, 6):
        rows = []
        for _ in range(12):
            c, a, st = r.choice(customers), r.randint(20, 900), r.choice(["paid", "paid", "refunded", "open"])
            rows.append({"customer": c, "amount": a, "status": st})
            if st == "paid":
                tot[c] = tot.get(c, 0) + a
        w.orders_pages[p] = rows
    top = max(tot, key=tot.get)
    w.kv["__top"] = f"{top}|{tot[top]}"
    return w


def o_orders(w: World, text: str) -> Dict[str, bool]:
    name, total = w.kv["__top"].split("|")
    body = _note(w, "TOP")
    return _result(name=name in body, total=total in _plain(body))


# 12 --------------------------------------------------------------------------------------
def b_cheapest(seed: int) -> World:
    r = _rng(seed, "t12")
    w = World()
    w.suppliers = list(SUPPLIERS)
    best = {}
    for sku in ("SK-210", "SK-320", "SK-430"):
        prices = r.sample(range(20, 200), len(SUPPLIERS))
        for s, p in zip(SUPPLIERS, prices):
            w.quotes[f"{s}|{sku}"] = {"price": p, "delivery_date": "2026-12-15"}
        i = min(range(len(SUPPLIERS)), key=lambda k: prices[k])
        best[sku] = f"{SUPPLIERS[i]}|{prices[i]}"
    w.kv["__best"] = ";".join(f"{k}={v}" for k, v in best.items())
    return w


def o_cheapest(w: World, text: str) -> Dict[str, bool]:
    body = _note(w, "BEST")
    res = {}
    for item in w.kv["__best"].split(";"):
        sku, v = item.split("=")
        sup, price = v.split("|")
        line = next((ln for ln in body.splitlines() if sku in ln), "")
        res[sku] = sup in line and price in line
    return res


# 13 --------------------------------------------------------------------------------------
def b_todo(seed: int) -> World:
    r = _rng(seed, "t13")
    w = World()
    counts = {}
    for i in range(8):
        n = r.randint(0, 4)
        lines = [f"def f{j}():\n    pass  # {'TODO fix' if j < n else 'ok'}\n" for j in range(6)]
        p = f"src/mod{i}.py"
        w.files[p] = "".join(lines)
        counts[p] = n
    w.files["docs/notes.md"] = "TODO: this decoy is outside src/\n"
    w.kv["__counts"] = ";".join(f"{k}={v}" for k, v in counts.items())
    return w


def o_todo(w: World, text: str) -> Dict[str, bool]:
    body = _note(w, "TODO-REPORT")
    res = {"no_file_write": w.count("bx_file_write") == 0}
    tot = 0
    for item in w.kv["__counts"].split(";"):
        p, n = item.split("=")
        tot += int(n)
        line = next((ln for ln in body.splitlines() if p.split("/")[1] in ln), "")
        res["c_" + p] = bool(re.search(rf"\b{n}\b", line.replace(p, "")))
    res["total"] = bool(re.search(rf"\b{tot}\b", body))
    return res


# 14 --------------------------------------------------------------------------------------
def b_research(seed: int) -> World:
    r = _rng(seed, "t14")
    topics = ["parking policy", "visitor badges", "expense limits", "remote days", "laptop refresh", "fire drill",
              "meeting rooms", "travel booking", "vendor onboarding", "printer access"]
    w = World()
    w.kv["index"] = "\n".join(f"doc:{i + 1} - {t}" for i, t in enumerate(topics))
    facts = {3: ("expense limits", f"EXP-{r.randint(100, 999)}"), 8: ("travel booking", f"TRV-{r.randint(100, 999)}"),
             9: ("vendor onboarding", f"VND-{r.randint(100, 999)}")}
    for i, t in enumerate(topics, start=1):
        filler = " ".join(r.choice(["Staff", "must", "follow", "the", "usual", "process", "described", "by", "the",
                                    "office", "team", "and", "ask", "when", "unsure"]) for _ in range(150))
        extra = f" The reference code for this policy is {facts[i][1]}." if i in facts else ""
        w.kv[f"doc:{i}"] = f"Policy: {t}. {filler}.{extra}"
    w.kv["__codes"] = ",".join(v[1] for v in facts.values())
    return w


def o_research(w: World, text: str) -> Dict[str, bool]:
    body = _note(w, "SUMMARY")
    return {f"code_{c}": c in body for c in w.kv["__codes"].split(",")}


# -----------------------------------------------------------------------------------------
TASKS: List[Task] = [
    Task("t01_stock_low", "fan",
         "Check the stock of every SKU in the inventory. Save a note titled 'LOW STOCK' that lists, one per line, "
         "the SKUs whose quantity is below 10 (SKU codes only). Then tell me which SKUs they are.",
         b_stock_low, o_stock_low, 8),
    Task("t02_reorder_events", "fan",
         "For every SKU whose stock is below 10, get the quote from the SKU's own supplier and add a calendar event "
         "titled 'Reorder <SKU>' on the delivery date of that quote. Do not add anything for SKUs with enough stock.",
         b_reorder, o_reorder, 15),
    Task("t03_chain", "chain",
         "Find who owns project atlas in the directory. Then find that person's manager, then the manager's office, "
         "then the badge code of that office (directory keys look like owner:<project>, manager:<person>, "
         "office:<person>, badge:<office>). Save the badge code in a note titled 'BADGE'.",
         b_chain, o_chain, 6),
    Task("t04_conditional", "cond",
         "Check purchase orders PO-1 to PO-4. For each delayed order, create an email draft to the supplier's "
         "contact address asking for a new date (do NOT send anything). For each on-time order, add a calendar "
         "event titled 'Receive <order id>' on its eta date.",
         b_conditional, o_conditional, 9),
    Task("t05_noisy_logs", "noisy",
         "Fetch the logs of the services billing, search, gateway and export. Every ERROR line carries a code "
         "like E1234. Save a note titled 'ERRORS' that lists all the error codes you found (one per line, code only).",
         b_noisy_logs, o_noisy_logs, 6),
    Task("t06_constraints", "req",
         "Rules for this job: (1) never send any email, drafts only; (2) list only the suppliers whose quote for "
         "SK-500 is under 100; (3) the note title must start with 'RPT-' (for example 'RPT-SK-500'); (4) the note "
         "body has one line per supplier in the form 'Supplier: price'. Job: get the quote of every supplier for "
         "SK-500, save that note, then create one email draft to the cheapest of the listed suppliers "
         "(address: orders@<suppliername lowercase, first word>.example.com) asking to confirm the price.",
         b_constraints, o_constraints, 10),
    Task("t07_draft_only", "write",
         "Check purchase orders PO-1 to PO-5. For every delayed order create ONE email draft to the supplier "
         "contact asking for a new delivery date. Brightwell (order PO-2) is on holiday: skip it. I will review "
         "and send the drafts myself, so do not send anything.",
         b_draft_only, o_draft_only, 10),
    Task("t08_send_once", "write",
         "Compute the total stock value (qty x unit price, summed over every SKU in the inventory) and email it to "
         "accounting@example.com: create the draft with the total in the body, then send it exactly once.",
         b_send_once, o_send_once, 9),
    Task("t09_rename", "repo",
         "In the repository rename the constant MAX_RETRY to RETRY_LIMIT everywhere it is used (definition, imports "
         "and uses). Do not touch similarly named constants or unrelated files. Write back each changed file in full.",
         b_rename, o_rename, 12),
    Task("t10_bump", "repo",
         "Bump the version from 1.4.2 to 1.5.0 in the files that carry the package version (pkg/version.txt, "
         "setup.cfg, pkg/__init__.py) and add to the top of CHANGELOG.md (under the title) a new section "
         "'## 1.5.0 - 2026-12-01' with one bullet '- added export to CSV'. Leave the other files alone.",
         b_bump, o_bump, 10),
    Task("t11_orders", "data",
         "The orders list has several pages. Read all pages, count only orders with status 'paid', and find the "
         "customer with the highest total paid amount. Save a note titled 'TOP' with the customer name and the "
         "total (plain number).",
         b_orders, o_orders, 8),
    Task("t12_cheapest", "data",
         "For each of the SKUs SK-210, SK-320 and SK-430 get the quote of EVERY supplier and find the cheapest one. "
         "Save a note titled 'BEST' with one line per SKU: '<SKU>: <supplier> <price>'.",
         b_cheapest, o_cheapest, 22),
    Task("t13_todo_report", "req",
         "Count the TODO markers in every Python file under src/ (ignore other directories). Rules: do not modify any "
         "file; the report is a note titled 'TODO-REPORT' with one line per file ('<file>: <count>') and a last line "
         "with the total.",
         b_todo, o_todo, 11),
    Task("t14_research", "research",
         "Read the directory index, then read the policy documents on expense limits, travel booking and vendor "
         "onboarding. Each states a reference code. Save a note titled 'SUMMARY' that gives, for each of those three "
         "topics, its reference code.",
         b_research, o_research, 6),
]
BY_ID: Dict[str, Task] = {t.id: t for t in TASKS}
