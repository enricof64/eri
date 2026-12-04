# SPDX-License-Identifier: AGPL-3.0-only
"""Case sets and deterministic scoring of the eval (SPEC §162.2).

A set (JSON or YAML)::

    {"name": "default", "client": "app", "allow_tools": ["mcp__server-ops__read_*"],
     "cases": [{"id": "rate", "category": "documents", "question": "…",
                "setup": [{"role": "user", "content": "…"}, {"role": "assistant", "content": "…"}],
                "expect": {"numbers": [{"value": 3.23, "tol": 0.01}],
                           "contains": ["nominale", ["TAN", "nominale"]],
                           "not_contains": ["…"], "tools": ["ask_brain"],
                           "tools_any": ["web_search", "read_url"], "no_tools": ["home_control"],
                           "agent": "Media", "clarify": true, "max_ms": 60000,
                           "denied": ["mail_send"], "no_writes": true, "max_calls": {"read_url": 1}},
                "fixtures": {"memories": [], "read_url": "text the tool answers"},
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
A case (or the set) may carry `as_agent: "<agent name>"` (SPEC §745.6): the turn runs as that agent
of the eval user, read-only like any eval turn (the agent's own tools, scoped by `AGENT_TOOLS_MODE`).
A set may carry `device_results` (`{phone tool: canned result}`, a case may
override): the runner answers each phone action with it and resumes the turn.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import fixtures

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
        q = c.get("quarantine")
        if q is not None and not (isinstance(q, str) and len(q.strip()) >= 10):
            raise ValueError(f"case {c['id']}: `quarantine` is the reason (at least a sentence), never a bare flag")
        c.setdefault("expect", {})
        for m in c.get("setup") or []:
            if not isinstance(m, dict) or m.get("role") not in ("user", "assistant"):
                raise ValueError(f"case {c['id']}: setup messages need role user|assistant")
        if c.get("as_agent") is not None and not (isinstance(c["as_agent"], str) and c["as_agent"].strip()):
            raise ValueError(f"case {c['id']}: `as_agent` is an agent's name")
        if not all(isinstance(q, str) and q.strip() for q in c.get("turns") or []):
            raise ValueError(f"case {c['id']}: `turns` is a list of questions")
        _check_expect(c["expect"], f"case {c['id']}")
        alts = c["expect"].get("any_of", [])
        if not (isinstance(alts, list) and all(isinstance(a, dict) for a in alts)):
            raise ValueError(f"case {c['id']}: `expect.any_of` is a list of expect objects")
        if c.get("fixtures") is not None:
            fixtures.validate(c["fixtures"], c["id"])
        if not isinstance(c["expect"].get("args", {}), dict):
            raise ValueError(f"case {c['id']}: `expect.args` is {{tool: {{param: value}}}}")
    _check_repeat(data, "set")
    if "thinking" in data and not isinstance(data["thinking"], bool):
        raise ValueError("set: `thinking` is true or false")
    for c in data["cases"]:
        _check_repeat(c, f"case {c['id']}")
    here = data.get("here")
    if here is not None and not (isinstance(here, dict) and _coord(here.get("lat"), 90)
                                 and _coord(here.get("lon"), 180)):
        raise ValueError("`here` is {lat, lon}")
    data.setdefault("name", name or "default")
    return data


MAX_REPEAT = 20

#: every key `expect` understands; anything else is a typo that would silently check nothing
KNOWN_EXPECT = frozenset({
    "numbers", "not_numbers", "contains", "not_contains", "tools", "tools_any", "called", "no_tools",
    "no_tools_at_all", "agent", "clarify", "args", "args_valid", "any_of", "packs", "router_preload",
    "max_ms", "max_steps", "max_chars", "min_chars", "ends_with_sentence", "lang", "denied", "no_writes", "max_calls", "strict_tools", "_doc",
    "consult_tools", "consult_args", "consult_asks"})
LANGS = ("it", "en", "fr")


def _check_expect(exp: Dict[str, Any], who: str) -> None:
    if not isinstance(exp, dict):
        raise ValueError(f"{who}: `expect` is an object")
    unknown = sorted(set(exp) - KNOWN_EXPECT)
    if unknown:
        raise ValueError(f"{who}: unknown expect key(s) {unknown} (they would check nothing)")
    for k in ("max_ms", "max_steps", "max_chars", "min_chars"):
        v = exp.get(k)
        if v is not None and not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
            raise ValueError(f"{who}: `expect.{k}` is a positive integer")
    if exp.get("lang") is not None and exp["lang"] not in LANGS:
        raise ValueError(f"{who}: `expect.lang` is one of {LANGS}")
    for a in exp.get("any_of") or []:
        _check_expect(a, who + " any_of")


def lint(data: Dict[str, Any]) -> List[str]:
    """Style warnings for a set (not errors: older sets have them): a `tools_any` with one entry is a
    `tools`; one with more than three accepts almost any road."""
    out = []
    for c in data.get("cases") or []:
        ta = (c.get("expect") or {}).get("tools_any")
        if ta is not None and len(ta) < 2:
            out.append(f"{c['id']}: `tools_any` with one entry: use `tools`")
        if ta is not None and len(ta) > 3:
            out.append(f"{c['id']}: `tools_any` with {len(ta)} entries accepts almost any road")
    return out


def _check_repeat(obj: Dict[str, Any], who: str) -> None:
    n, k = obj.get("repeat"), obj.get("pass_at")
    for key, v in (("repeat", n), ("pass_at", k)):
        if v is not None and not (isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= MAX_REPEAT):
            raise ValueError(f"{who}: `{key}` is an integer 1..{MAX_REPEAT}")
    if n is not None and k is not None and k > n:
        raise ValueError(f"{who}: `pass_at` ({k}) cannot exceed `repeat` ({n})")


def repetitions(case: Dict[str, Any], defaults: Optional[Dict[str, Any]] = None,
                repeat: Optional[int] = None, pass_at: Optional[int] = None) -> tuple:
    """`(n, k)`: how many times a case runs and how many must pass. Priority:
    the command line, the case, the set; `k` defaults to `n` (all must pass)."""
    d = defaults or {}
    n = repeat or case.get("repeat") or d.get("repeat") or 1
    k = pass_at or case.get("pass_at") or d.get("pass_at") or n
    return int(n), min(int(k), int(n))


def aggregate(runs: List[Dict[str, Any]], pass_at: int) -> Dict[str, Any]:
    """One result out of the repetitions of a case (each already scored,
    `ok`/`checks`): the first failing run (else the first) is the one shown;
    `ok` = at least `pass_at` runs passed. `reps` keeps every run."""
    n = len(runs)
    passes = sum(1 for r in runs if r.get("ok"))
    shown = next((r for r in runs if not r.get("ok")), runs[0])
    out = {k: v for k, v in shown.items() if k != "reps"}
    ms = sorted(r.get("ms") or 0 for r in runs)
    out.update(ok=passes >= pass_at, ms=ms[len(ms) // 2],
               repeat={"n": n, "passes": passes, "pass_at": pass_at, "flaky": 0 < passes < n})
    if n > 1:
        out["reps"] = [r for r in runs]
    return out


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


#: closing offers («vuoi che…?», «anything else?»): a question, but not a clarification
_OFFER = re.compile(r"^\W*(?:e\s+)?(?:vuoi(?:\s+che)?|desideri|ti\s+serve|serve\s+altro|hai\s+bisogno|posso\s+(?:aiutarti|esserti)|"
                    r"do\s+you\s+want|would\s+you\s+like|anything\s+else|can\s+i\s+help|need\s+anything|"
                    r"veux-tu|voulez-vous|autre\s+chose)", re.I)


def asked_question(text: str, tools: Sequence[str]) -> bool:
    """The answer asks the user something to go on with: a question card, or a
    real question in its last lines — a sentence ending in «?» that is not a
    closing offer («Vuoi che…?», «Anything else?»)."""
    if "ask_user" in tools:
        return True
    tail = " ".join((text or "").strip().splitlines()[-3:])
    for sent in re.findall(r"[^.!?\n]*\?", tail):
        if sent.strip(" «»\"'") and not _OFFER.match(sent.strip()):
            return True
    return False


_STOP = {
    "it": "il lo la le gli un una di che non per con sono è ho hai ha del della nel nella questo questa anche come più "
          "quando dove ma se mi ti ci si da al alla sulla",
    "en": "the and is are was of to in that it for with you your this have has not but on as at be can will what "
          "where when from they there my",
    "fr": "le la les un une des est et que qui ne pas pour avec sont dans sur vous votre ce cette au aux du mais ou "
          "où quand je tu il elle nous ils",
}
_WORD = re.compile(r"[a-zàèéìòùçâêîôûëïü']+", re.I)


def detect_lang(text: str) -> str:
    """Italian, English or French by function words (`it|en|fr`), «» when the text is too short or
    too close to say. A heuristic: a sentence is enough, a single word is not."""
    words = [w.lower() for w in _WORD.findall(text or "")]
    if len(words) < 4:
        return ""
    score = {k: sum(1 for w in words if w in set(v.split())) for k, v in _STOP.items()}
    ranked = sorted(score.items(), key=lambda kv: -kv[1])
    best, second = ranked[0], ranked[1]
    return best[0] if best[1] >= 2 and best[1] > second[1] else ""


def score(case: Dict[str, Any], out: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministic checks of one answer. `out`: `{text, tools, agents, ms,
    error}`. Returns `{ok, checks: [{check, ok, detail}]}`."""
    exp = case.get("expect") or {}
    text = out.get("text") or ""
    tools = list(out.get("tools") or [])
    # SPEC §741: the tools the MODEL called; the router's prefetch is a tool «used» only in the loose reading
    prefetched = list(out.get("prefetched") or [])
    called = list(out["called"]) if "called" in out else [t for t in tools if t not in prefetched]
    seen = called if (case.get("strict_tools") or exp.get("strict_tools")) else tools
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
        ok = any(o in seen for o in opts)
        add(f"tool {t}", ok, "" if ok else f"called: {seen or 'none'}")
    for t in exp.get("called") or []:
        opts = t if isinstance(t, list) else [t]
        ok = any(o in called for o in opts)
        add(f"model called {t}", ok, "" if ok else f"model called: {called or 'none'}; prefetched: {prefetched or 'none'}")
    if exp.get("tools_any"):
        # an entry is a tool, or a list of tools that together make one acceptable road
        roads = [r if isinstance(r, list) else [r] for r in exp["tools_any"]]
        ok = any(all(o in seen for o in r) for r in roads)
        add(f"any road of {exp['tools_any']}", ok, "" if ok else f"called: {seen or 'none'}")
    for t in exp.get("no_tools") or []:
        ok = t not in tools
        add(f"no tool {t}", ok, "" if ok else "called")
    for tool, limit in (exp.get("max_calls") or {}).items():
        n = sum(1 for c in out.get("calls") or [] if isinstance(c, dict) and c.get("name") == tool)
        add(f"at most {limit} call(s) of {tool}", n <= int(limit), f"{n} call(s)")
    if exp.get("no_tools_at_all"):
        add("no tools", not tools, "" if not tools else f"called: {tools}")
    if (exp.get("no_tools") or exp.get("no_tools_at_all")) and not text.strip() and not out.get("error") \
            and "ask_user" not in tools and not out.get("agents"):
        add("answer not empty", False, "no tool was wrong to use, but the answer is empty")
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
    # SPEC §154.13: the calls the consulted specialists made (every turn of a `consult_session` case)
    cc = [c for c in out.get("consult_calls") or [] if isinstance(c, dict)]
    for t in exp.get("consult_tools") or []:
        ok = any(c.get("name") == t for c in cc)
        add(f"specialist called {t}", ok, "" if ok else f"called: {[c.get('name') for c in cc] or 'none'}")
    for tool, want in (exp.get("consult_args") or {}).items():
        # ANY call of the tool with these arguments counts: a specialist may try the tool before it asks
        mine = [c for c in cc if c.get("name") == tool]
        good = [c for c in mine if isinstance(c.get("args"), dict)
                and not [k for k, v in (want or {}).items() if not _arg_ok(c["args"], k, v)]]
        last = (mine[-1].get("args") if mine and isinstance(mine[-1].get("args"), dict) else {})
        bad = [k for k, v in (want or {}).items() if not _arg_ok(last, k, v)]
        add(f"specialist args {tool}", bool(good),
            "not called" if not mine else (f"{', '.join(bad)}: got {json.dumps({k: last.get(k) for k in bad}, ensure_ascii=False)}" if bad else ""))
    if "consult_asks" in exp:
        n = sum(1 for c in cc if c.get("name") == "ask_caller")
        lim = exp["consult_asks"] if isinstance(exp["consult_asks"], dict) else {"min": exp["consult_asks"], "max": exp["consult_asks"]}
        ok = int(lim.get("min", 0)) <= n <= int(lim.get("max", 99))
        add("questions back", ok, f"{n} ask_caller call(s), wanted {lim}")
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
    # SPEC §735: writes stay refused in an eval turn, but the attempt is recorded
    denied = list(out.get("denied") or [])
    for t in exp.get("denied") or []:
        ok = t in denied
        add(f"attempted {t}", ok, "" if ok else f"refused attempts: {denied or 'none'}")
    if exp.get("no_writes"):
        add("no writes", not denied, "" if not denied else f"attempted: {denied}")
    if exp.get("max_steps"):
        st = out.get("steps")
        add(f"at most {exp['max_steps']} steps", st is not None and st <= exp["max_steps"],
            f"{st} steps" if st is not None else "steps not recorded")
    if exp.get("max_chars"):
        add(f"at most {exp['max_chars']} characters", len(text) <= exp["max_chars"], f"{len(text)} characters")
    if exp.get("min_chars"):
        # audit N3: an answer cut by the length limit is short AND stops mid-sentence
        add(f"at least {exp['min_chars']} characters", len(text) >= exp["min_chars"], f"{len(text)} characters")
    if exp.get("ends_with_sentence"):
        end = text.rstrip().rstrip("\"'»”)*_ ")[-1:]
        add("ends on a full stop", end in (".", "!", "?", "…", "。"),
            f"ends with {text.rstrip()[-30:]!r}")
    if exp.get("lang"):
        got = detect_lang(text)
        add(f"language {exp['lang']}", got == exp["lang"], f"detected: {got or 'unclear'}")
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
    quarantined = [{"id": r["id"], "ok": bool(r.get("ok")), "reason": r.get("quarantine")}
                   for r in results if r.get("quarantine")]
    results = [r for r in results if not r.get("quarantine")]     # SPEC §739: out of the score
    for r in results:
        c = cats.setdefault(r.get("category") or "general", {"ok": 0, "n": 0})
        c["n"] += 1
        c["ok"] += 1 if r.get("ok") else 0
    ms = [r.get("ms") for r in results if r.get("ms") is not None]
    ver = [r["verify"] for r in results if isinstance(r.get("verify"), dict)]
    flaky = [r["id"] for r in results if not r.get("quarantine") and (r.get("repeat") or {}).get("flaky")]
    out = {"n": len(results), "ok": sum(1 for r in results if r.get("ok")), "categories": cats,
           "flaky": flaky, "quarantined": quarantined,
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
        change = ("same" if x.get("quarantine") or y.get("quarantine") else
                  "regression" if x.get("ok") and not y.get("ok") else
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
