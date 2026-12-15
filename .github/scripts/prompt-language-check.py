#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Model-facing text is English (rule of 2026-10-29).

Prompts, tool descriptions and agent instructions are written in English;
the model still replies in the user's language (Italian by default, see
`LANGUAGE` in brain-assist/assist/prompt.py). This check fails on the
openings that Italian system prompts had («Sei ERI…», «Sei un assistente…»,
«Sei l'assistente…») in the Python and JSON sources of brain-assist and of
the packaged agents (`integrations/*/agent/*.json`), and in the dashboard's JS
(`eri-brain-dashboard/js`: «Sei …», «Rispondi in italiano»). It also reads the
descriptions the model sees as tool descriptions: the `summary=` and
`description=` of the routes and fields of the domain agents (`integrations/*/server/**/*.py`,
FastAPI/OpenAPI) and the docstrings of their routes. Those must be English.
Tests are not scanned: a test may quote an old prompt on purpose.

Second pass (2026-12-02): the services that call a model OUTSIDE brain-assist, namely eri-brain-api,
eri-brain-ingest, eri-rag-api, packages/brain_core and scripts/. In every non-test file that contains an LLM
call, a string constant (not a docstring) fails when it
  * looks Italian or French (function-word heuristic, >= 40 chars), or
  * names Italian/French as the OUTPUT language of the model («Italian, concise», «Write in Italian»,
    «reply in French»): a prompt asks for «the language of the text/the person», never a fixed one.
The stored result of a prompt follows the language of the source text; the owner-facing result follows
the person's language (`lang.person_language`); JSON keys and enum values stay English.

Exceptions: put `prompt-lang:allow` on the line (for example the Italian variant of a user-editable
Studio template, a golden fixture, a data value that is not an instruction), or list the finding in
`.github/scripts/prompt-language-baseline.txt` (a ratchet: it may only shrink; a line that no longer
matches anything fails, so the list cannot rot). Standard library only.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATTERN = re.compile(r"\bSei (ERI\b|un assistente|l['’]assistente)")
JS_PATTERN = re.compile(r"\b(Sei (ERI|un |l['’]assistente|\$\{)|Rispondi (in italiano|nella lingua))")
ALLOW = "prompt-lang:allow"
BASELINE = ROOT / ".github" / "scripts" / "prompt-language-baseline.txt"
# Service code that may call a model but is not brain-assist (covered by the first pass).
SERVICE_DIRS = ("eri-brain-api", "eri-brain-ingest", "eri-rag-api", "packages/brain_core", "scripts")
SKIP_PARTS = {"connectors", "tests", "test", "eval", "evals", "fixtures", "node_modules", "__pycache__"}
LLM_CALL = re.compile(r"chat/completions|\"role\"\s*:\s*\"(system|user)\"|llm_conf\(|_llm\(|\.chat\(|\bmessages\s*=")
FIXED_LANG = re.compile(
    r"(?i)\b(?:write|written|reply|respond|answer|output|translate|translated|summar\w+)\s+(?:\w+\s+){0,2}(?:in|into)\s+(?:Italian|French)\b"
    r"|\((?:in\s+)?(?:Italian|French)\b|\b(?:Italian|French),\s+(?:concise|short|brief)"
    r"|\bin (?:Italian|French) only\b|\(nessuna ancora\)")
# brain-assist is full of Italian USER texts (fallback messages), so only an unmistakable Italian
# INSTRUCTION opening or a fixed output language is flagged there.
IT_INSTRUCTION = re.compile(r"^\s*(Elenca|Rispondi|Riassumi|Scrivi|Estrai|Restituisci|Analizza|Traduci|Genera|Classifica|Sei \{)\b")
FR_WORDS = re.compile(
    r"\b(les|des|une|est|pour|dans|avec|vous|nous|sont|cette|ces|aux|qui|être|très|où|votre|nos)\b", re.I)
# Italian function words / forms that do not exist in English; two of them (or one
# accented vowel with one of them) mark a description as Italian.
IT_WORDS = re.compile(
    r"\b(il|lo|gli|dei|del|della|delle|degli|con|che|nel|nella|sono|come|solo|anche|più|può|fra|tra|"
    r"sul|sulla|suo|sua|ogni|quando|dove|cosa|questo|questa|senza|fino|oppure|vuoto|tutti|tutte|"
    r"voci|giorni|mesi|conti|utensili|utensile|ricettario|ricetta|ricette|esami|farmaci|spesa|quelli|quelle|cerca|legge|aggiunge|toglie|elimina)\b|\bes\. ", re.I)
ITALIAN_VOWELS = re.compile(r"[àèìòù]")


def looks_italian(text: str) -> bool:
    words = re.findall(r"[A-Za-zÀ-ÿ']+", text)
    if len(words) < 2:
        return False
    n = len(IT_WORDS.findall(text))
    return n >= 2 or (n >= 1 and bool(ITALIAN_VOWELS.search(text)))


def looks_french(text: str) -> bool:
    return len(FR_WORDS.findall(text)) >= 3


def _is_docstring(tree: ast.AST) -> set:
    ids = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body \
                and isinstance(n.body[0], ast.Expr) and isinstance(getattr(n.body[0], "value", None), ast.Constant):
            ids.add(id(n.body[0].value))
    return ids


def service_files(dirs=SERVICE_DIRS):
    for d in dirs:
        base = ROOT / d
        if not base.exists():
            continue
        for p in sorted(base.rglob("*.py")):
            rel = p.relative_to(ROOT).parts
            if SKIP_PARTS & set(rel) or p.name.startswith("test_") or p.name == "conftest.py":
                continue
            yield p


def service_findings(path: Path, strict: bool = True):
    """(key, line, why) for the model-facing strings of one service file; `key` is stable across edits
    above it (file + the first 48 characters of the string), so the baseline survives line drift."""
    try:
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src)
    except (OSError, UnicodeDecodeError, SyntaxError):
        return
    if strict and not LLM_CALL.search(src):
        return
    lines = src.splitlines()
    docs = _is_docstring(tree)
    rel = path.relative_to(ROOT).as_posix()
    for n in ast.walk(tree):
        if not (isinstance(n, ast.Constant) and isinstance(n.value, str)) or id(n) in docs:
            continue
        text = n.value
        line = lines[n.lineno - 1] if n.lineno - 1 < len(lines) else ""
        end = lines[n.end_lineno - 1] if getattr(n, "end_lineno", None) and n.end_lineno - 1 < len(lines) else line
        if ALLOW in line or ALLOW in end:
            continue
        why = None
        if FIXED_LANG.search(text):
            why = "fixed output language " + repr(FIXED_LANG.search(text).group(0))
        elif not strict and IT_INSTRUCTION.search(text):
            why = "Italian instruction " + repr(" ".join(text.split())[:50])
        elif strict and len(text) >= 40 and (looks_italian(text) or looks_french(text)):
            why = "Italian/French text " + repr(" ".join(text.split())[:50])
        if why:
            key = f"{rel}::{' '.join(text.split())[:48].rstrip()}"
            yield key, n.lineno, why


# Literal model names in code (2026-12-02): code asks for a ROLE (brain_core.model_roles); the name is a setting, because
# another install names its models differently. A string that IS an alias or a model name fails, except in tests and
# `model-name:allow` lines (a built-in default VALUE of a setting, a registry of known models); old ones are in the baseline.
MODEL_NAME = re.compile(r"^(?:(?:eri|jar" r"vis|local|locale)-[a-z0-9][\w.-]*|(?:qwen|gemma|gpt|claude|llama|mistral)[\w.-]*\d[\w.-]*)$")
MODEL_ALLOW = "model-name:allow"
MODEL_DIRS = ("brain-assist/assist", "eri-brain-api", "eri-brain-ingest", "eri-rag-api", "packages", "scripts", "code-runner", "integrations")


def _in_model_context(node: ast.AST, parents: dict) -> bool:
    """The string is used AS a model name: a `model=`/`*_model=` keyword, the value of a «model» dict key, the default of a
    `*MODEL*` variable (`env.get("X_MODEL", "...")`, `Field("model_default", ..., "...")`), or assigned to a `*model*` name.
    Service, container and tool names that merely look like an alias (`eri-brain`, `eri-capture`) are not flagged."""
    par = parents.get(id(node))
    low = lambda x: str(x).lower()  # noqa: E731
    if isinstance(par, ast.keyword):
        return "model" in low(par.arg or "")
    if isinstance(par, ast.Dict):
        for k, v in zip(par.keys, par.values):
            if v is node and isinstance(k, ast.Constant) and "model" in low(k.value):
                return True
        return False
    if isinstance(par, ast.Call) and par.args and par.args[0] is not node:
        first = par.args[0]
        return isinstance(first, ast.Constant) and isinstance(first.value, str) and "model" in low(first.value)
    if isinstance(par, (ast.Tuple, ast.List, ast.Set)):
        gp = parents.get(id(par))
        return _in_model_context(par, parents) if isinstance(gp, (ast.keyword, ast.Dict, ast.Call, ast.Assign, ast.AnnAssign)) else False
    if isinstance(par, (ast.Assign, ast.AnnAssign)):
        targets = par.targets if isinstance(par, ast.Assign) else [par.target]
        return any("model" in low(getattr(t, "id", getattr(t, "attr", ""))) for t in targets)
    return False


def model_name_findings(path: Path):
    try:
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src)
    except (OSError, UnicodeDecodeError, SyntaxError):
        return
    lines = src.splitlines()
    docs = _is_docstring(tree)
    parents = {id(c): n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
    rel = path.relative_to(ROOT).as_posix()
    for n in ast.walk(tree):
        if not (isinstance(n, ast.Constant) and isinstance(n.value, str)) or id(n) in docs:
            continue
        v = n.value.strip()
        if len(v) > 60 or not MODEL_NAME.match(v) or not _in_model_context(n, parents):
            continue
        line = lines[n.lineno - 1] if n.lineno - 1 < len(lines) else ""
        if MODEL_ALLOW in line:
            continue
        yield f"{rel}::model:{v}", n.lineno, f"literal model name {v!r} (ask the role: brain_core.model_roles)"


def read_baseline() -> set:
    if not BASELINE.exists():
        return set()
    return {l.strip() for l in BASELINE.read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.startswith("#")}


def agent_descriptions(path: Path):
    """(line, text) of the `summary=`/`description=` constants and route docstrings of a domain agent."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SyntaxError):
        return
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg in ("summary", "description"):
            for c in ast.walk(node.value):
                if isinstance(c, ast.Constant) and isinstance(c.value, str):
                    yield c.lineno, c.value
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                isinstance(d, ast.Call) and getattr(d.func, "attr", "") in ("get", "post", "put", "delete", "patch")
                for d in node.decorator_list):
            doc = ast.get_docstring(node)
            if doc:
                yield node.lineno, doc


def files():
    yield from sorted((ROOT / "brain-assist" / "assist").rglob("*.py"))
    yield from sorted((ROOT / "brain-assist" / "presets").glob("*.json"))
    for agent in sorted(ROOT.glob("integrations/*/agent")):
        svc = agent.parent
        yield from sorted(agent.glob("*.json"))
        yield from (p for p in sorted(svc.rglob("*.py")) if "tests" not in p.relative_to(svc).parts)


def agent_files():
    for agent in sorted(ROOT.glob("integrations/*/agent")):
        svc = agent.parent
        for p in sorted((svc / "server").rglob("*.py")):
            rel = p.relative_to(svc).parts
            if "tests" not in rel and "scripts" not in rel and "data" not in rel:
                yield p


def main() -> int:
    bad = []
    for path in sorted((ROOT / "eri-brain-dashboard" / "js").rglob("*.js")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if JS_PATTERN.search(line) and ALLOW not in line:
                bad.append(f"{path.relative_to(ROOT)}:{n}: {JS_PATTERN.search(line).group(0)!r}")
    for path in agent_files():
        lines = path.read_text(encoding="utf-8").splitlines()
        for n, text in agent_descriptions(path):
            line = lines[n - 1] if n - 1 < len(lines) else ""
            if looks_italian(text) and ALLOW not in line:
                bad.append(f"{path.relative_to(ROOT)}:{n}: Italian tool description {text[:50]!r}")
    for path in files():
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if PATTERN.search(line) and ALLOW not in line:
                bad.append(f"{path.relative_to(ROOT)}:{n}: {PATTERN.search(line).group(0)!r}")
    base = read_baseline()
    seen = set()
    for strict, dirs in ((True, SERVICE_DIRS), (False, ("brain-assist/assist",))):
        for path in service_files(dirs):
            for key, n, why in service_findings(path, strict):
                seen.add(key)
                if key not in base:
                    bad.append(f"{key.split('::')[0]}:{n}: {why}")
    for path in service_files(MODEL_DIRS):
        for key, n, why in model_name_findings(path):
            seen.add(key)
            if key not in base:
                bad.append(f"{key.split('::')[0]}:{n}: {why}")
    if "--update" in sys.argv:
        BASELINE.write_text("# Known non-English model-facing strings in the service code (ratchet: may only shrink).\n"
                            "# Fix the prompt (or mark a legitimate data value with `prompt-lang:allow`) and delete the line.\n"
                            + "".join(k + "\n" for k in sorted(seen)), encoding="utf-8")
        print(f"baseline written: {len(seen)} entries")
        return 0
    for stale in sorted(base - seen):
        bad.append(f"{BASELINE.relative_to(ROOT)}: stale baseline entry (fixed? delete the line): {stale}")
    if bad:
        print("Italian model-facing text found (write prompts and tool descriptions in English and "
              "keep the reply language as an instruction, e.g. prompt.LANGUAGE):")
        print("\n".join("  " + b for b in bad))
        return 1
    print("prompt-language-check: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
