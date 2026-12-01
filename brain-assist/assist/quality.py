# SPDX-License-Identifier: AGPL-3.0-only
"""Quality loop for big deliverables (SPEC §111).

Hint heuristic to suggest high-effort work, requirements ledger extracted from
user history, review by a reasoning model against those requirements, and one
optional revision. The coverage table appended to the draft lists which
requirements were met.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from . import llm
from .config import settings
from .errors import ApiError

log = logging.getLogger("brain-assist.quality")

DEFAULT_WORDS = (
    "progetto completo",
    "piano",
    "pianific*",
    "roadmap",
    "analizza tutto",
    "esamina tutto",
    "in dettaglio",
    "dettagliat*",
    "report",
    "relazione",
    "documento completo",
    "ricerca approfondita",
    "confronta",
    "alternative",
    "cosa esiste",
    "architettura",
    "specifica",
    "studio di fattibilità",
    "strategia",
)

LONG_JOB_NOTE = "Lavoro lungo ·"

LEDGER_PROMPT = (
    "Extract the user's EXPLICIT requests from their messages: what they want to achieve, constraints, "
    "format, things to include or to consider. Do not invent requests that are not there and do not "
    "add generic good practices. Weight \"high\" if the user marks it as the main point "
    "(«il vero focus», «soprattutto», «importante», «mi raccomando»), repeats it or writes it in "
    "CAPITALS; otherwise \"normal\". Write `req` in the user's language. Answer ONLY with JSON: "
    "{{\"requirements\":[{{\"req\":\"the request in a few words\",\"weight\":\"high|normal\","
    "\"quote\":\"the user's words\"}}]}}, at most {n} items."
)

RUBRIC = (
    "1. if the user asked to search or to look at what exists: real alternatives compared "
    "(pros, cons, licence, cost);\n"
    "2. for a plan: every phase has verifiable tests or completion criteria;\n"
    "3. main risks and how to reduce them;\n"
    "4. if code or libraries are reused: licences stated;\n"
    "5. no invented facts (names, numbers, versions that cannot be verified must be flagged as to "
    "be checked);\n"
    "6. requested format and language respected."
)

REVIEW_PROMPT = (
    "You are a strict reviewer. Evaluate the DRAFT ({kind}) against: (a) the user's listed "
    "requests: for each one say where it is covered and whether it really is (ok, partial or "
    "missing), repeating the request text exactly as it is; (b) this fixed rubric, applying only "
    "the relevant items:\n{rubric}\nA gap is \"high\" if it concerns a high request or makes the "
    "draft of little use. Write `where`, `issue` and `fix` in the draft's language. Answer ONLY "
    "with JSON: {{\"coverage\":[{{\"req\":\"...\",\"where\":\"section or "
    "point of the draft\",\"status\":\"ok|partial|missing\"}}],\"gaps\":[{{\"issue\":\"...\","
    "\"weight\":\"high|normal\",\"fix\":\"what to add or correct\"}}]}}"
)

REVISE_PROMPT = (
    "Rewrite the draft ({kind}) fixing the listed gaps, the high ones first. "
    "Keep everything that is already good, the same language and the same markdown format; do not "
    "invent facts: if a piece of data is missing, write that it must be checked. Answer with the "
    "COMPLETE document; at the end add a ```json block with {{\"coverage\":[{{\"req\":\"...\",\"where\":"
    "\"...\",\"status\":\"ok|partial|missing\"}}]}} updated for the user's requests."
)

HINT_BLOCK = (
    "[Note: the request looks like a big job with a deliverable. If the direction "
    "is not clear, first ask the targeted questions you need with ask_user. If it is clear and has "
    "several parts, consider piano_lavoro instead of answering in a single turn. It is only a "
    "suggestion: you decide.]"
)

ICON = {"ok": "✅", "partial": "⚠️", "missing": "❌"}
TABLE_TITLE = "## Richieste coperte"

FOCUS = re.compile(r"focus|soprattutto|importante|fondamentale|mi raccomando|priorit", re.I)
UPPER = re.compile(r"\b[A-ZÀ-Ý]{4,}\b")
DRAFT_CHARS = 40000


def _flag(name: str, default: str = "1") -> bool:
    """Read boolean flag from env (0, false, off, no -> False; else True)."""
    return os.environ.get(name, default).strip().lower() not in ("0", "false", "off", "no", "")


def _num(name: str, default: float) -> float:
    """Read float from env, return default on bad value."""
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return float(default)


def flags() -> Dict[str, Any]:
    """Runtime flags (read every call, never cached)."""
    return {
        "loop": _flag("QUALITY_LOOP"),
        "review": _flag("QUALITY_REVIEW"),
        "hint": _flag("QUALITY_HINT"),
        "min_chars": int(max(500, _num("QUALITY_MIN_CHARS", 2500))),
        "hint_min_chars": int(max(0, _num("QUALITY_HINT_MIN_CHARS", 150))),
        "ledger_max": int(max(3, min(30, _num("QUALITY_LEDGER_MAX", 12)))),
        "review_tokens": int(max(1000, _num("QUALITY_REVIEW_TOKENS", 8000))),
        "revise_tokens": int(max(1000, _num("QUALITY_REVISE_TOKENS", 8000))),
        "timeout": max(30.0, _num("QUALITY_TIMEOUT_S", 300)),
        "budget": max(60.0, _num("QUALITY_BUDGET_S", 600)),
        "on_update": _flag("QUALITY_ON_UPDATE"),
    }


def budget_s() -> float:
    """Budget for the whole improve() call in seconds."""
    return flags()["budget"]


def hint_words() -> List[str]:
    """Big request hint words (env override or defaults)."""
    env = os.environ.get("QUALITY_HINT_WORDS", "")
    if env:
        return [w.strip().lower() for w in env.split(",") if w.strip()]
    return list(DEFAULT_WORDS)


def big_request(text: str) -> bool:
    """True if the text looks like a big request (2+ distinct hint words matched,
    or 1+ with enough length). Empty text -> False."""
    if not text or not text.strip():
        return False

    patterns = []
    for w in hint_words():
        if w.endswith("*"):
            stem = w[:-1]
            pattern = re.compile(r"\b" + re.escape(stem), re.I)
        else:
            pattern = re.compile(r"\b" + re.escape(w) + r"\b", re.I)
        patterns.append(pattern)

    # Count distinct entries matched
    matched = set()
    for i, pat in enumerate(patterns):
        if pat.search(text):
            matched.add(i)

    k = len(matched)
    min_chars = flags()["hint_min_chars"]
    return k >= 2 or (k >= 1 and len(text.strip()) >= min_chars)


def hint_block(text: str) -> str:
    """Hint for big requests if enabled."""
    if flags()["hint"] and big_request(text):
        return HINT_BLOCK
    return ""


def user_texts(
    history: List[Dict[str, Any]], current: str = "", n: int = 12, chars: int = 2000
) -> List[str]:
    """String contents of user messages from history (skip non-str, skip long-job notes,
    skip blank), append current if non-blank and != last, keep last n, clip to chars."""
    texts: List[str] = []

    # Extract from history
    for msg in history:
        if msg.get("role") != "user":
            continue
        content = msg.get("content")
        if not isinstance(content, str):
            continue
        s = content.strip()
        if not s or s.startswith(LONG_JOB_NOTE):
            continue
        texts.append(s[:chars])

    # Append current if non-blank and different from last
    if current and current.strip():
        current_stripped = current.strip()[:chars]
        if not texts or texts[-1] != current_stripped:
            texts.append(current_stripped)

    return texts[-n:]


def _json(raw: str) -> Optional[Dict[str, Any]]:
    """Extract and parse first {...} JSON block from raw text."""
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
        return d if isinstance(d, dict) else None
    except ValueError:
        return None


def parse_ledger(raw: str, max_n: int = 12) -> List[Dict[str, str]]:
    """Parse ledger JSON, validate and upgrade weights, dedupe, cap."""
    d = _json(raw)
    if not d:
        return []

    items = d.get("requirements")
    if not isinstance(items, list):
        return []

    out: List[Dict[str, str]] = []
    seen_req: set = set()

    for it in items:
        if not isinstance(it, dict):
            continue

        req = " ".join(str(it.get("req") or "").split())[:200]
        if not req:
            continue

        quote = " ".join(str(it.get("quote") or "").split())[:200]
        weight = it.get("weight", "")

        # Upgrade weight to high if FOCUS or UPPER match the quote
        if weight != "high":
            if FOCUS.search(quote) or UPPER.search(quote):
                weight = "high"
            else:
                weight = "normal"
        else:
            weight = "high"

        req_key = req.lower()
        if req_key in seen_req:
            continue
        seen_req.add(req_key)

        out.append({"req": req, "weight": weight, "quote": quote})

        if len(out) >= max_n:
            break

    return out


async def extract_ledger(texts: List[str]) -> List[Dict[str, str]]:
    """Extract requirements ledger from user texts."""
    if not texts:
        return []

    f = flags()
    user_content = "The user's messages (oldest first):\n\n" + "\n---\n".join(texts)

    try:
        r = await llm.chat(
            [
                {"role": "system", "content": LEDGER_PROMPT.format(n=f["ledger_max"])},
                {"role": "user", "content": user_content},
            ],
            None,
            settings().model_default,
            900,
            timeout=60,
        )
        content = (r.get("message") or {}).get("content") or ""
        return parse_ledger(str(content), f["ledger_max"])
    except (ApiError, Exception) as e:
        if isinstance(e, ApiError):
            log.warning("extract_ledger llm_error=%s", e.code)
        else:
            log.warning("extract_ledger error", exc_info=False)
        return []


def _reqs_text(ledger: List[Dict[str, str]]) -> str:
    """Format ledger for review prompt."""
    lines = []
    for item in ledger:
        weight_prefix = "[high] " if item.get("weight") == "high" else ""
        req = item.get("req", "")
        quote = item.get("quote", "")
        if quote:
            lines.append(f"- {weight_prefix}{req} (« {quote} »)")
        else:
            lines.append(f"- {weight_prefix}{req}")
    return "\n".join(lines)


def _norm(s: str) -> str:
    """Normalize string for matching."""
    return " ".join(str(s).lower().split())


def parse_review(raw: str) -> Optional[Dict[str, Any]]:
    """Parse review JSON response."""
    d = _json(raw)
    if not isinstance(d, dict):
        return None

    coverage_raw = d.get("coverage")
    gaps_raw = d.get("gaps")

    # Neither list key present -> return None
    if not isinstance(coverage_raw, list) and not isinstance(gaps_raw, list):
        return None

    coverage = []
    if isinstance(coverage_raw, list):
        for it in coverage_raw:
            if not isinstance(it, dict):
                continue
            req = " ".join(str(it.get("req") or "").split())[:200]
            where = " ".join(str(it.get("where") or "").split())[:160]
            status = it.get("status", "partial")
            if status not in ("ok", "partial", "missing"):
                status = "partial"
            if req:
                coverage.append({"req": req, "where": where, "status": status})

    gaps = []
    if isinstance(gaps_raw, list):
        for it in gaps_raw:
            if not isinstance(it, dict):
                continue
            issue = " ".join(str(it.get("issue") or "").split())[:300]
            weight = "high" if it.get("weight") == "high" else "normal"
            fix = " ".join(str(it.get("fix") or "").split())[:300]
            if issue:
                gaps.append({"issue": issue, "weight": weight, "fix": fix})

    return {"coverage": coverage, "gaps": gaps}


def match(
    ledger: List[Dict[str, str]], coverage: List[Dict[str, str]]
) -> List[Optional[Dict[str, str]]]:
    """Match ledger items to coverage items by normalized req."""
    result = []
    for req_item in ledger:
        req_norm = _norm(req_item.get("req", ""))
        matched = None
        for cov_item in coverage:
            if _norm(cov_item.get("req", "")) == req_norm:
                matched = cov_item
                break
        if matched is None and len(coverage) == len(ledger):
            matched = coverage[len(result)]
        result.append(matched)
    return result


def needs_revision(review: Dict[str, Any], ledger: List[Dict[str, str]]) -> bool:
    """True if there are high gaps or high requirements not covered or not ok."""
    gaps = review.get("gaps", [])
    for gap in gaps:
        if gap.get("weight") == "high":
            return True

    coverage = review.get("coverage", [])
    matches = match(ledger, coverage)
    for i, req in enumerate(ledger):
        if req.get("weight") == "high":
            matched = matches[i] if i < len(matches) else None
            if matched is None or matched.get("status") != "ok":
                return True

    return False


async def review(draft: str, ledger: List[Dict[str, str]], kind: str) -> Optional[Dict[str, Any]]:
    """Review draft against ledger using reasoning model."""
    f = flags()
    reqs_text = _reqs_text(ledger)
    user_content = f"The user's requests:\n{reqs_text}\n\nDRAFT:\n{draft[:DRAFT_CHARS]}"

    try:
        r = await llm.chat(
            [
                {"role": "system", "content": REVIEW_PROMPT.format(kind=kind, rubric=RUBRIC)},
                {"role": "user", "content": user_content},
            ],
            None,
            settings().model_deep,
            f["review_tokens"],
            timeout=f["timeout"],
        )
        content = (r.get("message") or {}).get("content") or ""
        return parse_review(str(content))
    except (ApiError, Exception) as e:
        if isinstance(e, ApiError):
            log.warning("review llm_error=%s", e.code)
        else:
            log.warning("review error", exc_info=False)
        return None


def _unwrap(doc: str) -> str:
    """A whole document wrapped in a ```markdown / ```md fence, unwrapped."""
    doc = doc.strip()
    for fence in ("```markdown", "```md"):
        if doc.startswith(fence) and doc.endswith("```") and len(doc) > len(fence) + 3:
            return doc[len(fence):-3].strip()
    return doc


def split_revision(raw: str) -> Tuple[str, Optional[List[Dict[str, str]]]]:
    """(document, coverage) of a revision: the coverage is the LAST ```json block."""
    raw = raw or ""
    last_fence = raw.rfind("```json")
    if last_fence < 0:
        return _unwrap(raw), None
    doc = raw[:last_fence]
    json_text = raw[last_fence + len("```json"):]
    close = json_text.find("```")
    if close >= 0:
        json_text = json_text[:close]
    parsed = parse_review(json_text)
    return _unwrap(doc), (parsed or {}).get("coverage") if parsed else None


async def revise(
    draft: str, rv: Dict[str, Any], ledger: List[Dict[str, str]], kind: str
) -> Tuple[str, Optional[List[Dict[str, str]]]]:
    """Revise draft based on review findings."""
    f = flags()
    reqs_text = _reqs_text(ledger)

    # Build gap lines
    gap_lines = []
    for gap in rv.get("gaps", []):
        weight_prefix = "[high] " if gap.get("weight") == "high" else ""
        issue = gap.get("issue", "")
        fix = gap.get("fix", "")
        gap_lines.append(f"- {weight_prefix}{issue} → {fix}")

    user_content = (
        f"The user's requests:\n{reqs_text}\n\n"
        f"Gaps to fix:\n" + "\n".join(gap_lines)
        + f"\n\nDRAFT:\n{draft[:DRAFT_CHARS]}"
    )

    try:
        r = await llm.chat(
            [
                {"role": "system", "content": REVISE_PROMPT.format(kind=kind)},
                {"role": "user", "content": user_content},
            ],
            None,
            settings().model_default,
            f["revise_tokens"],
            timeout=f["timeout"],
        )

        if r.get("finish_reason") == "length":
            return "", None

        content = (r.get("message") or {}).get("content") or ""
        doc, cov = split_revision(str(content))

        # If too short, discard
        if len(doc) < 0.6 * len(draft):
            return "", None

        return doc, cov
    except (ApiError, Exception) as e:
        if isinstance(e, ApiError):
            log.warning("revise llm_error=%s", e.code)
        else:
            log.warning("revise error", exc_info=False)
        return "", None


_TABLE_RE = re.compile(r"^##\s+Richieste coperte\s*$", re.M)


def strip_table(doc: str) -> str:
    """The document without its «Richieste coperte» section (SPEC §113: a
    rewrite carries the previous version's table, stale; the review redoes it)."""
    m = _TABLE_RE.search(doc or "")
    if not m:
        return doc
    rest = doc[m.end():]
    nxt = re.search(r"^#{1,2}\s", rest, re.M)
    tail = rest[nxt.start():] if nxt else ""
    return (doc[:m.start()].rstrip() + ("\n\n" + tail if tail else "")).rstrip() + "\n"


def coverage_table(
    ledger: List[Dict[str, str]], coverage: Optional[List[Dict[str, str]]]
) -> str:
    """Generate coverage table for appending to document."""
    if not ledger:
        return ""

    if coverage is None:
        coverage = []

    matches = match(ledger, coverage)

    rows = []
    for i, req in enumerate(ledger):
        matched = matches[i] if i < len(matches) else None

        # Prefix with ★ if high weight
        req_text = req.get("req", "")
        if req.get("weight") == "high":
            req_text = "★ " + req_text

        # Where
        where_text = matched.get("where", "non verificato") if matched else "non verificato"

        # Icon
        if matched:
            status = matched.get("status", "missing")
            icon = ICON.get(status, "⚠️")
        else:
            icon = "⚠️"

        # Escape pipes, replace newlines
        req_text = req_text.replace("|", "/").replace("\n", " ")
        where_text = where_text.replace("|", "/").replace("\n", " ")

        rows.append(f"| {req_text} | {where_text} | {icon} |")

    header = (
        "\n\n" + TABLE_TITLE + "\n\n"
        "| Richiesta | Dove | Esito |\n"
        "|---|---|---|\n"
    )
    return header + "\n".join(rows)


async def improve(draft: str, ledger: List[Dict[str, str]], kind: str) -> Tuple[str, Dict[str, Any]]:
    """Main quality improvement pipeline."""
    record: Dict[str, Any] = {"ledger": ledger, "review": None, "revised": False, "calls": 0, "coverage": []}

    f = flags()
    if not (f["loop"] and f["review"] and ledger and draft.strip()):
        return draft, record

    # Never review twice
    if TABLE_TITLE in draft:
        return draft, record

    # First review
    rv = await review(draft, ledger, kind)
    record["calls"] = 1
    if rv is None:
        return draft, record

    record["review"] = rv
    text = draft
    cov = rv.get("coverage", [])

    # Decide if revision needed
    if needs_revision(rv, ledger):
        new, cov2 = await revise(draft, rv, ledger, kind)
        record["calls"] = 2
        if new:
            text = new
            record["revised"] = True
            if cov2:
                cov = cov2

    record["coverage"] = cov
    return text.rstrip() + coverage_table(ledger, cov), record
