# SPDX-License-Identifier: AGPL-3.0-only
"""Document classifier: decides what the distiller may do with a document BEFORE any fact is extracted.

Two stages. (1) `heuristics()`: free, deterministic signals (path, extension, source, structure, statistics) that settle
the obvious cases without a model ("certain"). (2) `classify_document()`: for the rest, ONE short model call on the
head and tail of the text plus the statistics. The verdict is {doc_type, subject, author, mode, decision, confidence,
source, signals}; `decide()` turns the first four into the decision. Design: docs/design/2026-11-29-memories-from-documents.md.

Never fused with extraction: a model asked "what are the facts?" and "should this be mined?" in one prompt gets both wrong
in the same direction.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Awaitable, Callable, Optional
from urllib.parse import unquote

from ingest_core import fence, secrets

log = logging.getLogger("ingest")

CLASSIFIER_VERSION = "c2"
DOC_TYPES = ("personal_record", "personal_note", "third_party", "interview_survey", "reference",
             "template_example", "ui_capture", "credentials", "unknown")
MIN_CONFIDENCE = 0.7

_IMG_EXT = (".png", ".jpg", ".jpeg", ".webp", ".heic", ".tiff", ".gif")
_TABLE_EXT = (".csv", ".xlsx", ".xls", ".numbers")

_PATH_UI = re.compile(r"(?i)screen[ _-]?shots?|mock-?ups?|wireframes?|redesign|app[ _-]?screens?|figma|prototype|\bui[ _-]?(kit|design)\b")
_PATH_THIRD = re.compile(r"(?i)\bcontatt[io]\b|\bcontacts?\b|\bcrm\b|\bschede\b|\bpersone\b|\bpeople\b|\brecruit")
_PATH_NOTE = re.compile(r"(?i)\bnotes?\b|\bappunti\b|\bdiario\b|\bjournal\b|\bpromemoria\b|\bmemo\b")
_PATH_TEMPLATE = re.compile(r"(?i)\btemplates?\b|\bmodell[oi]\b|\bmod[eè]les?\b|\bforms?\b")
_PATH_REF = re.compile(r"(?i)\bcors[oi]\b|\bcourses?\b|\bcours\b|\blezion[ei]\b|\blectures?\b|\buniversit[yà]\b|\buniversity\b|\bguides?\b|\bguide\b|\btutorial\b|\bmanual[ei]?\b")
_PATH_SURVEY = re.compile(r"(?i)\bquiz\b|\bsurveys?\b|\bsondagg\w+|\binterviews?\b|\bintervist\w+|\bquestionn\w+|\bquestionari\w*|\bentretiens?\b")

_PLACEHOLDER = re.compile(
    r"\{\{[^}]{1,40}\}\}|\[(?:[A-ZÀ-Ü][A-Za-zÀ-ü' /_-]{2,30})\]|_{4,}|(?i:lorem ipsum)|\((?i:example|esempio|exemple)\)|"
    r"@example\.(?:com|org)|\b(?:Jane|John) Doe\b|(?i:\bplaceholder\b|\bdummy\b|esempio da adattare|\btemplate\b|\bmodello\b|\bmod[eè]le\b)")
_OPTION_LINE = re.compile(r"^\s*(?:[a-dA-D][\)\.]\s+\S|\[[ xX]?\]\s*\S|[☐□☑✓]\s*\S|[-•*]\s*\[[ xX]?\]\s*\S)")
_UI_WORD = re.compile(r"(?i)\b(?:save|cancel|settings|search|confirm|edit|log ?out|inbox|notifications?|profile|export|download|"
                      r"impostazioni|cerca|salva|annulla|modifica|conferma|rubrica|nuovo contatto|link account|add account)\b")
_UI_BUTTON = re.compile(r"\[ [A-Za-z+][A-Za-z+ ]{1,24} \]|\b\w+ \| \w+\b$|\bull\s+(?:LTE|5G|WiFi)\b|^\d{1,2}:\d{2}\s")
_FIRST_PERSON = re.compile(r"(?i)\b(?:i|i'm|i've|my|me|mine|io|mio|mia|miei|mie|mi|ho|sono|je|j'|mon|ma|mes|moi)\b")
_NAME = re.compile(r"\b[A-ZÀ-Ü][a-zà-ü]{2,}(?:\s+[A-ZÀ-Ü][a-zà-ü]{2,}){1,2}\b")
_STOP_NAMES = {"Net Worth", "Main Account"}


def path_of(source: str, doc_id: str) -> str:
    """The folder path to hint with: only Nextcloud ids are paths."""
    if source == "nextcloud":
        return unquote(str(doc_id or ""))
    return ""


def signals(text: str, title: str = "", path: str = "", source: str = "", owner_names: tuple = ()) -> dict:
    """Free statistics about a document (JSON-serialisable, no text inside)."""
    t = str(text or "")
    lines = [ln for ln in t.splitlines() if ln.strip()]
    n = max(1, len(lines))
    ext = ("." + (title or path).rsplit(".", 1)[-1].lower()) if "." in (title or path) else ""
    qlines = sum(1 for ln in lines if ln.rstrip().endswith("?"))
    opt = sum(1 for ln in lines if _OPTION_LINE.match(ln))
    # a question followed by two or more short unpunctuated lines: the options of an unmarked quiz
    opt_after_q = 0
    for i, ln in enumerate(lines[:-2]):
        if ln.rstrip().endswith("?"):
            nxt = lines[i + 1:i + 3]
            if all(len(x) < 70 and not x.rstrip().endswith((".", "?", ":")) for x in nxt):
                opt_after_q += 1
    head = t[:1500]
    low_head = head.lower()
    owner_hits = sum(low_head.count(o.lower()) for o in owner_names if o)
    names = {m.group() for m in _NAME.finditer(t)} - _STOP_NAMES
    words = re.findall(r"[\w']+", t[:3000])
    fp = sum(1 for w in words[:150] if _FIRST_PERSON.fullmatch(w))
    ui_lines = sum(1 for ln in lines if _UI_WORD.search(ln) or _UI_BUTTON.search(ln))
    sec_lines = secrets.count_secret_lines(t)
    return {
        "chars": len(t), "lines": len(lines), "ext": ext, "source": source,
        "q_ratio": round(qlines / n, 3), "option_lines": opt, "opt_after_q": opt_after_q,
        "placeholders": len(_PLACEHOLDER.findall(t)),
        "distinct_names": len(names), "owner_in_head": owner_hits,
        "first_person": round(fp / max(1, min(len(words), 150)), 3),
        "ui_ratio": round(ui_lines / n, 3),
        "secret_lines": sec_lines, "secret_classes": secrets.find_secrets(t),
        "path_ui": bool(_PATH_UI.search(path)), "path_third": bool(_PATH_THIRD.search(path)),
        "path_note": bool(_PATH_NOTE.search(path)), "path_template": bool(_PATH_TEMPLATE.search(path + " " + title)),
        "path_ref": bool(_PATH_REF.search(path)), "path_survey": bool(_PATH_SURVEY.search(path + " " + title)),
        "image": ext in _IMG_EXT, "table": ext in _TABLE_EXT,
    }


def heuristics(sig: dict) -> tuple[Optional[str], str, str]:
    """(doc_type, level, reason). level: certain (no model call), likely (the model confirms), unknown."""
    n = max(1, sig["lines"])
    if sig["secret_lines"] >= 2 and sig["secret_lines"] / n >= 0.3:
        return "credentials", "certain", "secret-lines"
    if sig["path_ui"] and (sig["image"] or sig["ui_ratio"] >= 0.08 or sig["placeholders"] >= 1 or sig["chars"] < 1500):
        return "ui_capture", "certain", "ui-path"
    if sig["ui_ratio"] >= 0.3 and sig["chars"] < 2500 and sig["lines"] >= 4:
        return "ui_capture", "likely", "ui-structure"
    if sig["placeholders"] >= 3:
        return "template_example", "certain", "placeholders"
    if sig["option_lines"] >= 6 and sig["q_ratio"] >= 0.15:
        return "interview_survey", "certain", "options"
    if sig["q_ratio"] >= 0.15 or sig["option_lines"] >= 4 or sig["opt_after_q"] >= 2 or sig["path_survey"]:
        return "interview_survey", "likely", "questions"
    if sig["path_ui"]:
        return "ui_capture", "likely", "ui-path-weak"
    if sig["path_third"] or (sig["table"] and sig["distinct_names"] >= 5) or sig["distinct_names"] >= 6:
        return "third_party", "likely", "names-or-contacts"
    if sig["path_template"] or sig["placeholders"] >= 1:
        return "template_example", "likely", "template-hint"
    if sig["source"] == "paperless" and sig["owner_in_head"] >= 1 and sig["placeholders"] == 0:
        return "personal_record", "likely", "archive-mentions-owner"
    if sig["path_note"] and sig["first_person"] >= 0.02:
        return "personal_note", "likely", "note-first-person"
    if sig["path_ref"]:
        return "reference", "likely", "course-or-guide-path"
    return None, "unknown", "no-signal"


def decide(doc_type: str, subject: str, mode: str, confidence: float, path_third: bool = False) -> str:
    """extract / propose / skip from the verdict fields.

    - about the owner and declarative -> extract;
    - about a member of the owner's family or household (partner, child, parent) -> propose (a person reviews it);
    - a declarative sheet about another person in a contacts/CRM folder -> propose (facts about THAT contact, never about the owner);
    - doubt (unknown, mixed, low confidence) -> propose; everything else -> skip."""
    if doc_type not in DOC_TYPES or doc_type == "unknown" or subject == "mixed" or confidence < MIN_CONFIDENCE:
        return "propose"
    if doc_type in ("personal_record", "personal_note"):
        if mode != "declarative":
            return "skip"
        if subject in ("owner", "household"):
            return "extract"
        return "propose" if subject == "family_member" else "skip"
    if doc_type == "third_party" and mode == "declarative" and path_third:
        return "propose"
    return "skip"


_PROMPT = """You triage ONE document before any memory is extracted from it. Decide what the document IS, not what it says.

The folder owner is "{owner}". Answer with JSON only:
{{"doc_type": one of {types},
 "subject": "owner" | "family_member" | "third" | "mixed" | "none"   (whom the document is about; family_member = a partner, child, parent or other household member of the owner),
 "author": "owner" | "third" | "institution" | "unknown",
 "mode": "declarative" | "interrogative" | "exemplary" | "fictional",
 "confidence": 0..1,
 "reason": "<12 words"}}

doc_type guide:
- personal_record: a payslip, contract, loan, lease, bill, certificate or official letter ABOUT the owner (addressed to or concerning them).
- personal_note: a note, diary or memo written by the owner in the first person.
- third_party: a contact card, CRM row, persona sheet, CV of somebody else, a message from another person.
- interview_survey: a quiz, questionnaire, survey, form with answers, or an interview (answers of other people, or option lists).
- reference: a guide, course, article, book, policy draft, lecture notes, quotations, hypothetical or conditional text.
- template_example: a template, blank form, document with sample or placeholder data, a language exercise.
- ui_capture: text read from a screenshot or mock-up of an application (menus, buttons, demo data).
- credentials: passwords, recovery codes, licence keys, PINs.
mode: declarative = states facts; interrogative = questions or options; exemplary = examples, templates, placeholders; fictional = demo, persona, hypothetical.
subject: "mixed" only when the document is about several people with no clear main subject; a note the owner wrote about their own life that mentions relatives or friends is still about the owner.
A document in the owner's folder is NOT necessarily about the owner. When unsure, say "unknown" or lower the confidence.

Title: {title}
Path: {path}
Source: {source}
Hint from free signals: {hint}
Statistics: {stats}

Document (head{tail_note}):
{text}
"""


def _excerpt(text: str) -> tuple[str, str]:
    t = str(text or "")
    if len(t) <= 2600:
        return t, ""
    return t[:2000] + "\n[...]\n" + t[-500:], " and tail, middle cut"


def _parse_verdict(out: str) -> dict:
    out = re.sub(r"```(?:json)?\s*|\s*```", "", out or "").strip()
    m = re.search(r"\{.*\}", out, re.DOTALL)
    if not m:
        raise RuntimeError("classifier: no JSON in the answer")
    v = json.loads(m.group())
    if not isinstance(v, dict):
        raise RuntimeError("classifier: not an object")
    return v


def _verdict(doc_type, subject, author, mode, conf, source, sig, reason) -> dict:
    return {"doc_type": doc_type, "subject": subject, "author": author, "mode": mode,
            "confidence": round(float(conf), 2), "decision": decide(doc_type, subject, mode, float(conf), bool(sig.get("path_third"))),
            "source": source, "reason": reason, "classifier_version": CLASSIFIER_VERSION,
            "signals": {k: v for k, v in sig.items() if k not in ("source",)}}


# what a "certain" heuristic implies for the other fields
_CERTAIN = {
    "credentials": ("none", "unknown", "declarative"),
    "ui_capture": ("none", "unknown", "fictional"),
    "template_example": ("none", "unknown", "exemplary"),
    "interview_survey": ("third", "third", "interrogative"),
    "personal_record": ("owner", "institution", "declarative"),
}

LLM = Callable[[str], Awaitable[str]]


async def classify_document(text: str, title: str, path: str, source: str, owner_names: tuple,
                            llm: Optional[LLM]) -> dict:
    """Classify one document. `llm` is an async callable prompt -> answer (None: heuristics only, unknown -> propose)."""
    sig = signals(text, title, path, source, owner_names)
    typ, level, reason = heuristics(sig)
    if level == "certain" and typ in _CERTAIN:
        subj, author, mode = _CERTAIN[typ]
        return _verdict(typ, subj, author, mode, 0.95, "heuristic", sig, reason)
    if llm is None:
        return _verdict(typ or "unknown", "none", "unknown", "declarative", 0.3 if typ is None else 0.6, "heuristic", sig, reason)
    head, tail_note = _excerpt(text)
    stats = {k: sig[k] for k in ("chars", "lines", "q_ratio", "option_lines", "opt_after_q", "placeholders", "distinct_names",
                                 "owner_in_head", "first_person", "ui_ratio", "image")}
    prompt = _PROMPT.format(owner=owner_names[0].title() if owner_names else "the owner", types=" | ".join(DOC_TYPES),
                            title=fence.clean_line(title), path=fence.clean_line(path) or "(none)", source=fence.clean_line(source, 40),
                            hint=f"{typ} ({reason})" if typ else "none", stats=json.dumps(stats), tail_note=tail_note,
                            text=fence.fence_document(head))      # V5-M4: title, path and text are attacker-written
    def valid(v: dict) -> bool:
        return v.get("doc_type") in DOC_TYPES and v.get("mode") in ("declarative", "interrogative", "exemplary", "fictional") \
            and v.get("subject", "none") in ("owner", "family_member", "third", "mixed", "none")

    v = _parse_verdict(await llm(prompt))
    if not valid(v):
        # seen in a long run: well-formed JSON whose fields were not single allowed values. Ask again, once.
        try:
            v2 = _parse_verdict(await llm(prompt + "\nAnswer with EXACTLY ONE allowed value per field, never a list or alternatives."))
            v = v2 if valid(v2) else v
        except RuntimeError:
            pass
    bad = not valid(v)
    doc_type = v.get("doc_type") if v.get("doc_type") in DOC_TYPES else "unknown"
    # a missing subject only matters for a document that could be about the owner: there it means "not sure"
    subject = v.get("subject") if v.get("subject") in ("owner", "family_member", "third", "mixed", "none") else (
        "mixed" if doc_type in ("personal_record", "personal_note") else "none")
    author = v.get("author") if v.get("author") in ("owner", "third", "institution", "unknown") else "unknown"
    mode = v.get("mode") if v.get("mode") in ("declarative", "interrogative", "exemplary", "fictional") else "declarative"
    try:
        conf = max(0.0, min(1.0, float(v.get("confidence"))))
    except (TypeError, ValueError):
        conf = 0.0
    if bad:
        # a verdict that is not a verdict: never trusted, whatever confidence it claims
        return _verdict("unknown", subject, author, mode, 0.0, "llm", sig, "invalid-verdict:" + str(v.get("doc_type"))[:30])
    return _verdict(doc_type, subject, author, mode, conf, "llm", sig, str(v.get("reason") or "")[:120])
