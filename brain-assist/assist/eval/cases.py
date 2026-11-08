"""Case sets and deterministic scoring of the eval (SPEC §162.2).

A set (JSON or YAML)::

    {"name": "default", "client": "app", "allow_tools": ["mcp__server-ops__read_*"],
     "cases": [{"id": "rate", "category": "documents", "question": "…",
                "setup": [{"role": "user", "content": "…"}, {"role": "assistant", "content": "…"}],
                "expect": {"numbers": [{"value": 3.23, "tol": 0.01}],
                           "contains": ["nominale", ["TAN", "nominale"]],
                           "not_contains": ["…"], "tools": ["ask_brain"],
                           "tools_any": ["web_search", "read_url"], "no_tools": ["home_control"],
                           "agent": "Media", "clarify": true, "max_ms": 60000},
                "judge": "optional rubric for the LLM judge (off by default)"}]}

`contains` items are case-insensitive; an item that is a list passes when ANY
of its strings is present. Pure functions: no I/O besides `load`.

Tool packs (SPEC §180.9): a set may carry `here: {lat, lon}` (a fixed public
position for place tools); a case may carry `turns` (earlier questions run as
real turns first) and expect `args` (`{tool: {param: value | [any of]}}`, the
first call of that tool, strings compared case-insensitively, `null` = only
present), `args_valid` (every call passes its schema check) and, scored only
when the run's tool-pack mode is not `off`, `packs` (pack ids loaded) and
`router_preload` (all of them preloaded by the router). `tools` names the
INNER tool of a `use_tool` call. `any_of` is a list of alternative `expect`
objects: it passes when every check of ONE of them passes (two right ways
to serve a request, e.g. switching a light off or seeing it is already off).
A set may carry `device_results` (`{phone tool: canned result}`, a case may
override): the runner answers each phone action with it and resumes the turn.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_NUM = re.compile(r"(?<![\w])[-−]?\d(?:\d|[.,'’   ](?=\d))*")


def load(path: str | Path) -> Dict[str, Any]:
    p = Path(path)
    raw = p.read_text(encoding="utf-8")
    if p.suffix.lower() in (".yaml", ".yml"):
        import yaml
        data = yaml.safe_load(raw) or {}
    else:
        data = json.loads(raw)
    return validate(data, p.stem)


def validate(data: Dict[str, Any], name: str = "") -> Dict[str, Any]:
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        raise ValueError("a case set is an object with a `cases` list")
    seen = set()
    for i, c in enumerate(data["cases"]):
        if not isinstance(c, dict) or not str(c.get("question") or "").strip():
            raise ValueError(f"case {i}: `question` is required")
        c.setdefault("id", f"case{i + 1}")
        if c["id"] in seen:
            raise ValueError(f"duplicate case id {c['id']!r}")
        seen.add(c["id"])
        c.setdefault("category", "general")
        c.setdefault("expect", {})
        for m in c.get("setup") or []:
            if not isinstance(m, dict) or m.get("role") not in ("user", "assistant"):
                raise ValueError(f"case {c['id']}: setup messages need role user|assistant")
        if not all(isinstance(q, str) and q.strip() for q in c.get("turns") or []):
            raise ValueError(f"case {c['id']}: `turns` is a list of questions")
        alts = c["expect"].get("any_of", [])
        if not (isinstance(alts, list) and all(isinstance(a, dict) for a in alts)):
            raise ValueError(f"case {c['id']}: `expect.any_of` is a list of expect objects")
        if not isinstance(c["expect"].get("args", {}), dict):
            raise ValueError(f"case {c['id']}: `expect.args` is {{tool: {{param: value}}}}")
    here = data.get("here")
    if here is not None and not (isinstance(here, dict) and _coord(here.get("lat"), 90)
                                 and _coord(here.get("lon"), 180)):
        raise ValueError("`here` is {lat, lon}")
    data.setdefault("name", name or "default")
    return data


def _coord(v: Any, lim: float) -> bool:
    try:
        return abs(float(v)) <= lim
    except (TypeError, ValueError):
        return False


# ── numbers ─────────────────────────────────────────────────────────────────

def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(ch for ch in s if not unicodedata.combining(ch)).casefold()


def parse_number(tok: str) -> List[float]:
    """The values a written number may stand for (Italian, French and English
    conventions): «1.580,35» → 1580.35; «3,23» → 3.23; «325.000» → 325000;
    «1,580.35» → 1580.35. An ambiguous token yields both readings."""
    t = tok.replace("−", "-").strip()
    neg = t.startswith("-")
    t = re.sub(r"[ '’  ]", "", t.lstrip("-"))
    if not t or not t[0].isdigit():
        return []
    outs: List[str] = []
    if "." in t and "," in t:
        dec = "," if t.rfind(",") > t.rfind(".") else "."
        th = "." if dec == "," else ","
        outs.append(t.replace(th, "").replace(dec, "."))
    elif "," in t:
        if re.fullmatch(r"\d{1,3}(,\d{3}){2,}", t):
            outs.append(t.replace(",", ""))
        elif re.fullmatch(r"\d{1,3},\d{3}", t):
            outs += [t.replace(",", "."), t.replace(",", "")]
        else:
            outs.append(t.replace(",", "."))
    elif "." in t:
        if re.fullmatch(r"\d{1,3}(\.\d{3})+", t):
            outs.append(t.replace(".", ""))
            if t.count(".") == 1:
                outs.append(t)
        else:
            outs.append(t if t.count(".") == 1 else t.replace(".", ""))
    else:
        outs.append(t)
    vals = []
    for o in outs:
        try:
            v = float(o)
        except ValueError:
            continue
        vals.append(-v if neg else v)
    return vals


def numbers_in(text: str) -> List[float]:
    out: List[float] = []
    for m in _NUM.finditer(text or ""):
        out += parse_number(m.group(0))
    return out


def _has_number(values: Sequence[float], want: float, tol: float) -> bool:
    return any(abs(v - want) <= tol for v in values)


# ── scoring ─────────────────────────────────────────────────────────────────

def _contains(text: str, item: Any) -> bool:
    opts = item if isinstance(item, list) else [item]
    t = _fold(text)
    return any(_fold(str(o)) in t for o in opts)


def asked_question(text: str, tools: Sequence[str]) -> bool:
    """The answer asks the user something: a question card, or a question
    mark in its last lines (a clarifying question before acting)."""
    if "ask_user" in tools:
        return True
    tail = "\n".join((text or "").strip().splitlines()[-3:])
    return "?" in tail


def score(case: Dict[str, Any], out: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministic checks of one answer. `out`: `{text, tools, agents, ms,
    error}`. Returns `{ok, checks: [{check, ok, detail}]}`."""
    exp = case.get("expect") or {}
    text = out.get("text") or ""
    tools = list(out.get("tools") or [])
    checks: List[Dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    if out.get("error"):
        add("error", False, str(out["error"]))
    vals = numbers_in(text)
    for n in exp.get("numbers") or []:
        want = float(n["value"])
        tol = float(n.get("tol", 0.005 if abs(want) < 100 else 0.5))
        ok = _has_number(vals, want, tol)
        near = sorted(vals, key=lambda v: abs(v - want))[:3]
        add(f"number {n.get('label') or want}", ok,
            "" if ok else f"expected {want} ±{tol}, nearest in answer: {near or 'none'}")
    for n in exp.get("not_numbers") or []:
        bad = float(n["value"])
        tol = float(n.get("tol", 0.005 if abs(bad) < 100 else 0.5))
        ok = not _has_number(vals, bad, tol)
        add(f"no number {n.get('label') or bad}", ok, "" if ok else f"answer states {bad}")
    for item in exp.get("contains") or []:
        ok = _contains(text, item)
        add(f"contains {item}", ok, "" if ok else "missing")
    for item in exp.get("not_contains") or []:
        ok = not _contains(text, item)
        add(f"not contains {item}", ok, "" if ok else "present")
    for t in exp.get("tools") or []:
        opts = t if isinstance(t, list) else [t]
        ok = any(o in tools for o in opts)
        add(f"tool {t}", ok, "" if ok else f"called: {tools or 'none'}")
    if exp.get("tools_any"):
        ok = any(o in tools for o in exp["tools_any"])
        add(f"any tool of {exp['tools_any']}", ok, "" if ok else f"called: {tools or 'none'}")
    for t in exp.get("no_tools") or []:
        ok = t not in tools
        add(f"no tool {t}", ok, "" if ok else "called")
    if exp.get("no_tools_at_all"):
        add("no tools", not tools, "" if not tools else f"called: {tools}")
    if exp.get("agent") is not None:
        want = str(exp["agent"]).casefold()
        agents = [a.casefold() for a in out.get("agents") or []]
        ok = (not agents) if not want else any(want in a for a in agents)
        add(f"agent {exp['agent'] or 'none'}", ok, "" if ok else f"consulted: {out.get('agents') or 'none'}")
    if "clarify" in exp:
        asked = asked_question(text, tools)
        ok = asked == bool(exp["clarify"])
        add("clarifying question" if exp["clarify"] else "no clarifying question", ok,
            "" if ok else ("did not ask" if exp["clarify"] else "asked instead of answering"))
    calls = [c for c in out.get("calls") or [] if isinstance(c, dict)]
    for tool, want in (exp.get("args") or {}).items():
        call = next((c for c in calls if c.get("name") == tool), None)
        got = (call or {}).get("args") if isinstance((call or {}).get("args"), dict) else {}
        bad = [k for k, v in (want or {}).items() if not _arg_ok(got, k, v)]
        add(f"args {tool}", call is not None and not bad,
            ("called, arguments not recorded (run predates device-action capture)"
             if tool in tools and "device_actions" not in out else "not called") if call is None else (f"{', '.join(bad)}: got {json.dumps({k: got.get(k) for k in bad}, ensure_ascii=False)}"
                                               if bad else ""))
    if "args_valid" in exp:
        errs = [f"{c.get('name')}: {'; '.join(c['errors'])}" for c in calls if c.get("errors")]
        ok = (not errs) == bool(exp["args_valid"])
        add("arguments valid", ok, "; ".join(errs)[:300])
    alts = exp.get("any_of") or []
    if alts:
        plain = {k: v for k, v in out.items() if k != "judge"}
        subs = [score({"expect": a}, plain) for a in alts]
        good = next((i for i, x in enumerate(subs) if x["ok"]), None)
        add("any of alternatives", good is not None,
            f"alternative {good + 1}" if good is not None else
            " | ".join(", ".join(f"{c['check']}: {c['detail']}" for c in x["checks"] if not c["ok"])
                       for x in subs)[:400])
    if out.get("tool_packs") not in (None, "", "off"):
        loaded = out.get("packs") or {}
        for pk in exp.get("packs") or []:
            add(f"pack {pk}", pk in loaded, "" if pk in loaded else f"loaded: {sorted(loaded) or 'none'}")
        if "router_preload" in exp:
            pre = router_preloaded(loaded)
            add("router preload" if exp["router_preload"] else "model load", pre == bool(exp["router_preload"]),
                json.dumps(loaded))
    if exp.get("max_ms"):
        ms = out.get("ms") or 0
        add(f"under {exp['max_ms']} ms", ms <= exp["max_ms"], f"{ms} ms")
    if "judge" in out:
        j = out["judge"] or {}
        add("judge", bool(j.get("ok")), str(j.get("why") or ""))
    return {"ok": bool(checks) and all(c["ok"] for c in checks), "checks": checks}


def _fresh(loaded: Dict[str, Any]) -> Dict[str, Any]:
    """The packs a turn brought in itself (router or model), not those an
    earlier turn of the conversation left in the history (`history`, `replay`)."""
    return {k: v for k, v in (loaded or {}).items() if v in ("router", "model", "skill")}


def router_preloaded(loaded: Dict[str, Any]) -> bool:
    """Every pack the turn brought in came from the router (none from the model)."""
    f = _fresh(loaded)
    return bool(f) and all(v == "router" for v in f.values())


def _arg_ok(got: Dict[str, Any], key: str, want: Any) -> bool:
    if key not in got:
        return False
    if want is None:
        return True
    opts = want if isinstance(want, list) else [want]
    v = got[key]
    if isinstance(v, str):
        return any(_fold(str(o)) == _fold(v) or (isinstance(o, str) and len(o) > 3 and _fold(o) in _fold(v))
                   for o in opts)
    return any(v == o or str(v).lower() == str(o).lower() for o in opts)


def percentile(values: Sequence[float], p: float) -> Optional[float]:
    v = sorted(x for x in values if x is not None)
    if not v:
        return None
    k = (len(v) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 1)


def totals(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Pass counts per category, latency p50/p95 and tokens of a run."""
    cats: Dict[str, Dict[str, int]] = {}
    for r in results:
        c = cats.setdefault(r.get("category") or "general", {"ok": 0, "n": 0})
        c["n"] += 1
        c["ok"] += 1 if r.get("ok") else 0
    ms = [r.get("ms") for r in results if r.get("ms") is not None]
    ver = [r["verify"] for r in results if isinstance(r.get("verify"), dict)]
    out = {"n": len(results), "ok": sum(1 for r in results if r.get("ok")), "categories": cats,
           "ms_p50": percentile(ms, 0.5), "ms_p95": percentile(ms, 0.95),
           "prompt_tokens": sum(r.get("prompt_tokens") or 0 for r in results),
           "completion_tokens": sum(r.get("completion_tokens") or 0 for r in results)}
    # SPEC §180.9: the figures each tool-pack arm is compared on
    ttft = [r.get("step1_first_token_ms") for r in results]
    steps = [r.get("steps") for r in results if r.get("steps") is not None]
    p_tok = sum(r.get("prompt_tokens") or 0 for r in results if r.get("cached_tokens") is not None)
    c_tok = sum(r.get("cached_tokens") or 0 for r in results if r.get("cached_tokens") is not None)
    valid = [r["args_valid"] for r in results if r.get("args_valid") is not None]
    loaded = [r.get("packs") or {} for r in results if r.get("tool_packs") not in (None, "", "off")]
    loaded = [x for x in loaded if x]
    out.update(step1_ttft_ms_p50=percentile(ttft, 0.5), step1_ttft_ms_p90=percentile(ttft, 0.9),
               steps_mean=round(sum(steps) / len(steps), 2) if steps else None,
               cache_ratio=round(c_tok / p_tok, 3) if p_tok else None,
               args_valid=f"{sum(valid)}/{len(valid)}" if valid else None)
    fresh = [x for x in loaded if _fresh(x)]
    if fresh:
        out["router_recall"] = round(sum(1 for x in fresh if router_preloaded(x)) / len(fresh), 3)
    errs = [r.get("use_tool_errors") for r in results if isinstance(r.get("use_tool_errors"), int)]
    if errs:
        out["use_tool_errors"] = sum(errs)
    if ver:
        vms = [v.get("ms") for v in ver if v.get("ms") is not None]
        out["verify"] = {"triggered": len(ver), "flagged": sum(1 for v in ver if v.get("issues")),
                         "errors": sum(1 for v in ver if v.get("error")),
                         "ms_p50": percentile(vms, 0.5), "ms_p95": percentile(vms, 0.95)}
    return out


def compare(a: Dict[str, Any], b: Dict[str, Any]) -> Dict[str, Any]:
    """Regressions (pass → fail) and improvements (fail → pass) from run `a`
    to run `b`, by case id, with the latency change."""
    ra = {r["id"]: r for r in a.get("results") or []}
    rb = {r["id"]: r for r in b.get("results") or []}
    rows = []
    for cid in [c for c in rb if c in ra]:
        x, y = ra[cid], rb[cid]
        change = ("regression" if x.get("ok") and not y.get("ok") else
                  "improvement" if not x.get("ok") and y.get("ok") else "same")
        rows.append({"id": cid, "category": y.get("category"), "change": change,
                     "before": bool(x.get("ok")), "after": bool(y.get("ok")),
                     "ms_before": x.get("ms"), "ms_after": y.get("ms"),
                     "failed_after": [c["check"] for c in (y.get("checks") or []) if not c["ok"]]})
    return {"a": a.get("run_id"), "b": b.get("run_id"), "rows": rows,
            "regressions": [r["id"] for r in rows if r["change"] == "regression"],
            "improvements": [r["id"] for r in rows if r["change"] == "improvement"],
            "only_a": [c for c in ra if c not in rb], "only_b": [c for c in rb if c not in ra],
            "totals_a": totals(list(ra.values())), "totals_b": totals(list(rb.values()))}
