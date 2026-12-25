# SPDX-License-Identifier: MPL-2.0
"""Where does this item go? Layers 0 and 1 of SPEC §999.4: a PURE function of (item features, policies, the live neighbourhood, the move
log). No model, no network, no clock, no file: it is testable without anything and replayable for the golden set. The local model of
layer 2 (a later slice) only ever picks one NUMBER among the candidates this module built.

Layer 0 turns an item into features and computes its SENSITIVITY (from the pipeline's `doc_type` and a short word list; a model may later
raise it, never lower it). Layer 1 scores the candidate folders of the allowed spaces:

    an approved rule            0.95, evidence `rule:<id>`; two rules on different folders = a conflict: NO rule wins
    a learned habit             0.5 + 0.1 per consistent use, max 0.8; 0 after any correction in 90 days
    neighbours                  up to 0.7: the share of «same correspondent/domain + same doc_type» files living there (>= 3 files)
    folder words                up to 0.4: words of the folder's name and `about` found in the document
    filename pattern            up to 0.3: the shape of the file names already in the folder
    `per_key` match             up to 0.6: the key's words (house:elm-street) found in the document

The reason line is composed by CODE from the strongest two signals, in the person's locale, and never contains a word of the document or
of a model: text planted in a document cannot talk to the person through a card.

Folders the item may not go to are removed BEFORE scoring: a space the person did not allow, a space whose `filers` does not list the
person, the `archive` role, anything the schema does not know. A sensitive item whose target space has other members and does not list
its class in `sensitive_ok` stays out of the candidates and comes back only as `blocked_shared` (an explicit «move it there anyway»).
"""
from __future__ import annotations

import fnmatch
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Set, Tuple

from . import policy as P

CANDIDATES = 25
MARGIN = 0.2
RULE_SCORE = 0.95
CAP = 0.99

# doc_type (the Files pipeline's own classes) -> sensitivity class
SENSITIVE_BY_DOC_TYPE: Dict[str, str] = {
    "medical_report": "health", "prescription": "health", "health": "health", "lab_result": "health",
    "court_letter": "legal", "lawyer_letter": "legal", "legal": "legal", "contract_dispute": "legal",
    "bank_statement": "finance", "tax_notice": "finance", "tax": "finance", "payslip": "finance", "broker_statement": "finance",
    "passport": "identity", "id_card": "identity", "identity": "identity", "driving_licence": "identity",
}
SENSITIVE_WORDS: Dict[str, FrozenSet[str]] = {
    "health": frozenset({"diagnosis", "prescription", "patient", "referto", "diagnosi", "ricetta", "paziente", "medical"}),
    "legal": frozenset({"plaintiff", "defendant", "tribunal", "lawyer", "avocat", "avvocato", "sentenza", "court"}),
    "finance": frozenset({"iban", "payslip", "bulletin", "busta", "salary", "stipendio"}),
    "identity": frozenset({"passport", "passaporto", "passeport"}),
}
STOP = frozenset({"the", "a", "an", "of", "and", "or", "for", "to", "in", "on", "di", "da", "del", "della", "e", "il", "la", "le", "un", "una",
                  "de", "du", "des", "et", "les", "pdf", "docx", "txt"})
_WORD = re.compile(r"[^\W_]{2,}", re.UNICODE)


def fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c))


def words(s: str) -> List[str]:
    return [w for w in _WORD.findall(fold(s)) if w not in STOP and not w.isdigit()]


# sources whose item is NOT in Files yet: the card keeps their ids-only reference and the bytes are fetched again when the person says yes
OUTSIDE_SOURCES = ("mail_attachment", "eri_mailbox")


@dataclass(frozen=True)
class Item:
    """Layer-0 features. `text` is the pipeline's extracted text (or the mail index text): DATA, never an instruction."""
    source: str                      # mail_attachment | inbox | chat_export | phone_upload | import_backlog | ...
    name: str
    space_from: Optional[str] = None  # the space the item is in (None for mail/chat: outside Files)
    folder_from: Optional[str] = None  # its current folder uid
    sender: str = ""
    doc_type: str = ""
    correspondent: str = ""
    mime: str = ""
    text: str = ""
    nobrain_from: bool = False        # it sits in a `.nobrain` subtree now
    uid: str = ""
    content_hash: str = ""

    @property
    def domain(self) -> str:
        return self.sender.rsplit("@", 1)[-1].lower() if "@" in self.sender else ""


@dataclass(frozen=True)
class Folder:
    space: str
    uid: str                         # "" while only planned (created on approval)
    path: Tuple[str, ...]
    role: str                        # bucket | per_key | per_key_template | inbox | archive
    key: str = ""
    about: str = ""
    sensitive: str = ""
    nobrain: bool = False
    planned: bool = False
    container: bool = False          # it has sub-folders: a document belongs in the most specific folder that fits, so its words count half

    @property
    def ident(self) -> str:
        return self.uid or "/".join((self.space,) + self.path)


@dataclass
class SpaceCtx:
    """One allowed space as the decision sees it: its validated policy and who else is in it."""
    name: str
    policy: Mapping[str, Any]
    shared_with: Tuple[str, ...] = ()     # the OTHER members (live, folder grants included)
    own: bool = True


@dataclass
class Habit:
    domain: str
    doc_type: str
    folder_uid: str
    count: int
    corrected_days_ago: Optional[int] = None


@dataclass
class Scored:
    folder: Folder
    score: float
    evidence: List[str]
    signals: Dict[str, float]


@dataclass
class Decision:
    kind: str                          # file | ask | stay
    folder: Optional[Folder]
    confidence: float
    evidence: List[str]
    reason: str
    suggestions: List[Scored]          # top 3
    mode: str                          # ask | auto | silent: what the person's settings say for (space, source)
    must_ask: List[str]                # why a tap is needed whatever the mode
    sensitive: List[str]
    blocked_shared: List[Scored] = field(default_factory=list)
    warning: str = ""                  # code-built, e.g. «Bob sees everything in Houses»
    deterministic: float = 0.0         # the strongest non-model signal on the chosen folder
    acted: str = ""                    # the move log id when the filer itself filed it (auto/silent, live, gate passed); empty otherwise


# ── layer 0 ────────────────────────────────────────────────────────────────

def replace_kind(d: "Decision", kind: str) -> "Decision":
    from dataclasses import replace
    return replace(d, kind=kind)


def sensitivity(item: Item) -> List[str]:
    out: Set[str] = set()
    c = SENSITIVE_BY_DOC_TYPE.get(item.doc_type)
    if c:
        out.add(c)
    ws = set(words(item.name)) | set(words(item.text[:4000]))
    for cls, vocab in SENSITIVE_WORDS.items():
        if ws & vocab:
            out.add(cls)
    return sorted(out)


# ── candidates ─────────────────────────────────────────────────────────────

def folders_of(space: SpaceCtx) -> List[Folder]:
    pol = space.policy
    out: List[Folder] = []

    def walk(nodes: Sequence[Mapping[str, Any]], path: Tuple[str, ...], inherited: str, nb: bool) -> None:
        for n in nodes:
            here = path + (n["name"],)
            sens = n.get("sensitive") or inherited
            nobrain = bool(n.get("nobrain")) or nb
            out.append(Folder(space.name, n.get("uid", ""), here, n.get("role", "bucket"), n.get("key", ""), n.get("about", ""), sens, nobrain,
                              not n.get("uid"), bool(n.get("children"))))
            walk(n.get("children") or [], here, sens, nobrain)
    walk(pol.get("taxonomy") or [], (), "", False)
    return out


def shared_warn(space: SpaceCtx, sens: Sequence[str]) -> bool:
    """A sensitive item into a space that other people see ALWAYS warns. `legal` is never excused, whatever `sensitive_ok` says (the schema
    refuses it there too: this is the second lock, so a policy file edited by hand cannot open it)."""
    if not space.shared_with:
        return False
    ok = set(space.policy.get("sensitive_ok") or []) - P.NEVER_OK
    return any(c not in ok for c in sens)


def _allowed(space: SpaceCtx, person: str) -> bool:
    return not space.policy.get("filers") or person in space.policy["filers"]


# ── layer 1 ────────────────────────────────────────────────────────────────

def _rule_hits(item: Item, rule: Mapping[str, Any]) -> bool:
    w = rule["when"]
    text = set(words(item.name)) | set(words(item.text[:4000]))
    for k, v in w.items():
        if k == "source":
            if item.source not in v:
                return False
        elif k == "sender_domain":
            if item.domain not in v:
                return False
        elif k == "sender":
            if item.sender.lower() not in v:
                return False
        elif k == "doc_type":
            if item.doc_type.lower() not in v:
                return False
        elif k == "correspondent":
            if fold(item.correspondent) not in [fold(x) for x in v]:
                return False
        elif k == "mime":
            if item.mime.lower() not in v:
                return False
        elif k == "space_from":
            if (item.space_from or "").lower() not in v:
                return False
        elif k == "keywords_any":
            if not any(fold(x) in text for x in v):
                return False
        elif k == "keywords_all":
            if not all(fold(x) in text for x in v):
                return False
        elif k == "filename_glob":
            if not fnmatch.fnmatchcase(fold(item.name), fold(v)):
                return False
    return True


def _rule_target(space: SpaceCtx, rule: Mapping[str, Any], by_uid: Mapping[str, Folder], folders: Sequence[Folder]) -> Optional[Folder]:
    t = rule["then"]
    if "folder" in t:
        head, _, tail = t["folder"].partition("/")
        base = by_uid.get(head.lower())
        if base is None:
            return None
        if not tail:
            return base
        for f in folders:
            if f.path[:len(base.path)] == base.path and len(f.path) == len(base.path) + 1 and fold(f.path[-1]) == fold(tail):
                return f
        return None
    for f in folders:                                        # role + key: the per_key folder of that key
        if f.role == t.get("role") and f.key == t.get("key"):
            return f
    return None


def _key_words(key: str) -> List[str]:
    return [w for w in re.split(r"[:_.\-]", key.lower()) if len(w) >= 3 and w not in ("house", "car", "dog", "employer", "key")]


def score(item: Item, space: SpaceCtx, folders: Sequence[Folder], *, habits: Sequence[Habit] = (),
          neighbours: Optional[Mapping[Tuple[str, str], Mapping[str, int]]] = None,
          samples: Optional[Mapping[str, Sequence[str]]] = None) -> Tuple[List[Scored], bool]:
    """Layer-1 scores of every folder of one space. Returns (scored, rule_conflict)."""
    neighbours, samples = neighbours or {}, samples or {}
    by_uid = {f.uid.lower(): f for f in folders if f.uid}
    doc_words = set(words(item.name)) | set(words(item.text[:4000]))
    sc: Dict[str, Scored] = {f.ident: Scored(f, 0.0, [], {}) for f in folders if f.role not in ("archive", "per_key_template")}
    # a rule: only a rule of THIS space ranks this space's folders (a rule written by another member cannot pull a file out of a private space)
    hits: Dict[str, str] = {}
    for r in space.policy.get("rules") or []:
        if not _rule_hits(item, r):
            continue
        tgt = _rule_target(space, r, by_uid, folders)
        if tgt is not None and tgt.ident in sc:
            hits.setdefault(tgt.ident, r["id"])
    conflict = len(hits) > 1
    if len(hits) == 1:
        ident, rid = next(iter(hits.items()))
        sc[ident].signals["rule"] = RULE_SCORE
        sc[ident].evidence.append(f"rule:{rid}")
    for ident, s in sc.items():
        f = s.folder
        if f.uid:
            for h in habits:
                if h.folder_uid.lower() == f.uid.lower() and h.domain == item.domain and h.doc_type == item.doc_type and h.corrected_days_ago is None:
                    s.signals["habit"] = max(s.signals.get("habit", 0.0), min(0.8, 0.5 + 0.1 * max(0, h.count - 1)))
                    s.evidence.append(f"habit:{h.count}")
            for gk in (("correspondent", fold(item.correspondent), item.doc_type), ("domain", item.domain, item.doc_type)):
                if not gk[1]:
                    continue
                per = neighbours.get((gk[0] + ":" + gk[1], gk[2])) or {}
                total = sum(per.values())
                here = per.get(f.uid, 0)
                if total >= 3 and here >= 3:
                    s.signals["neighbours"] = max(s.signals.get("neighbours", 0.0), round(0.7 * here / total, 3))
                    s.evidence.append(f"neighbours:{here}")
        fw = set(words(" ".join(f.path[-1:]) + " " + f.about))
        if fw:
            hit = len(fw & doc_words)
            if hit:
                s.signals["words"] = round(min(0.4, 0.4 * hit / min(len(fw), 4)) * (0.5 if f.container else 1.0), 3)
                s.evidence.append(f"words:{hit}")
        pats = samples.get(f.uid) or ()
        if pats:
            shape = _shape(item.name)
            share = sum(1 for n in pats if _shape(n) == shape) / len(pats)
            if share >= 0.5:
                s.signals["pattern"] = round(0.3 * share, 3)
                s.evidence.append("pattern")
        if f.role == "per_key" and f.key:
            kw = _key_words(f.key)
            if kw:
                found = [w for w in kw if w in doc_words]
                if found:
                    s.signals["key"] = round(0.6 * len(found) / len(kw) * (0.5 if f.container else 1.0), 3)
                    s.evidence.append(f"key:{f.key}")
        total_score = s.signals.get("rule") or min(CAP, sum(v for k, v in s.signals.items() if k != "rule"))
        s.score = round(min(CAP, total_score), 3)
    return sorted((s for s in sc.values() if s.score > 0), key=lambda s: (-s.score, s.folder.ident)), conflict


def _shape(name: str) -> str:
    base = name.rsplit(".", 1)[0] if "." in name else name
    return re.sub(r"[A-Za-z]+", "a", re.sub(r"\d+", "9", base)).replace(" ", "")[:40]


# ── the decision ───────────────────────────────────────────────────────────

REASONS: Dict[str, Dict[str, str]] = {
    "en": {"rule": "Your rule for this sender and type.", "habit": "You filed the same kind there before.", "neighbours": "Like the {n} similar ones already there.",
           "key": "It mentions {k}.", "words": "It matches what this folder is for.", "pattern": "Named like the other files there.",
           "model": "Its content looks like what goes there.", "none": "Nothing points clearly to one folder.", "join": " "},
    "it": {"rule": "La tua regola per questo mittente e tipo.", "habit": "Prima hai archiviato qui lo stesso tipo.", "neighbours": "Come i {n} simili già lì.",
           "key": "Parla di {k}.", "words": "Corrisponde a ciò che va in questa cartella.", "pattern": "Si chiama come gli altri file lì.",
           "model": "Il contenuto sembra quello di questa cartella.", "none": "Niente indica chiaramente una cartella.", "join": " "},
}


def reason_line(s: Optional[Scored], locale: str) -> str:
    """≤ 90 characters, composed from evidence CODES only (never a word of the document, a sender's text or a model)."""
    t = REASONS.get(locale.split("-")[0], REASONS["en"])
    if s is None or not s.evidence:
        return t["none"]
    order = ["rule", "habit", "neighbours", "key", "words", "pattern", "model"]
    parts: List[str] = []
    for kind in order:
        for ev in s.evidence:
            head, _, arg = ev.partition(":")
            if head == kind and len(parts) < 2:
                parts.append(t[kind].format(n=arg, k=arg.split(":")[-1].replace("-", " ")))
    return " ".join(parts)[:90] or t["none"]


def decide(item: Item, person: str, spaces: Sequence[SpaceCtx], settings: Mapping[str, Any], *, locale: str = "en",
           habits: Sequence[Habit] = (), neighbours: Optional[Mapping[Tuple[str, str], Mapping[str, int]]] = None,
           samples: Optional[Mapping[str, Sequence[str]]] = None, shadow_spaces: FrozenSet[str] = frozenset(),
           used_folders: FrozenSet[str] = frozenset(), only_space: Optional[str] = None,
           prefer: Optional[Tuple[str, float]] = None, raise_sensitive: Sequence[str] = ()) -> Decision:
    """The decision for one item. `spaces`: the spaces the person allowed (the caller already dropped every other one).
    `only_space`: the space the cross-space router chose (or the item's own space for an inbox item), narrowing the candidates.
    `prefer` = (folder ident, calibrated score) and `raise_sensitive`: what the local model of layer 2 contributed (`filing.model.pick`). A
    preferred folder that is not among the candidates is ignored; the model can move a folder to the top of the candidates the policy
    allows and can only RAISE the sensitivity. Every «must ask» reason is recomputed for the folder that ends up on top."""
    thr = settings.get("thresholds") or {"auto": 0.92, "propose": 0.55}
    sens = sorted(set(sensitivity(item)) | set(raise_sensitive))
    scored_all: List[Scored] = []
    blocked: List[Scored] = []
    conflict = False
    for sp in spaces:
        if only_space and sp.name != only_space:
            continue
        if not _allowed(sp, person) or not settings.get("spaces", {}).get(sp.name, {}).get("allow"):
            continue
        sc_list, cf = score(item, sp, folders_of(sp), habits=habits, neighbours=neighbours, samples=samples)
        conflict = conflict or cf
        warn = shared_warn(sp, sens)
        for s in sc_list:
            if warn:
                blocked.append(s)                    # comes back only as an explicit «move it there anyway»
            else:
                scored_all.append(s)
    scored_all.sort(key=lambda s: (-s.score, s.folder.ident))
    cands = scored_all[:CANDIDATES]
    if prefer is not None:
        hit = next((s for s in cands if s.folder.ident == prefer[0]), None)
        if hit is not None:
            lifted = Scored(hit.folder, round(max(hit.score, prefer[1]), 3), hit.evidence + ["model"], dict(hit.signals))
            cands = sorted([lifted] + [s for s in cands if s is not hit], key=lambda s: (-s.score, s.folder.ident))   # the model can out-rank, never override
    top = cands[0] if cands else None
    second = cands[1].score if len(cands) > 1 else 0.0
    must: List[str] = []
    if conflict:
        must.append("rule_conflict")
    if top is not None:
        sp_of = next(x for x in spaces if x.name == top.folder.space)
        if item.space_from and top.folder.space != item.space_from:
            must.append("cross_space")
        if top.folder.planned:
            must.append("new_folder")
        if item.nobrain_from and not top.folder.nobrain:
            must.append("nobrain_exit")
        if top.folder.ident not in used_folders:
            must.append("first_into_folder")
        if top.folder.space in shadow_spaces:
            must.append("shadow")
        if shared_warn(sp_of, sens):
            must.append("sensitive_shared")
    elif not cands and blocked:
        must.append("sensitive_shared")
    mode = (settings.get("modes") or {}).get("by_space_source", {}).get(f"{top.folder.space}:{item.source}", "ask") if top else "ask"
    strongest = max((v for k, v in (top.signals if top else {}).items()), default=0.0)
    confident = top is not None and top.score >= thr["auto"] and top.score - second >= MARGIN and strongest >= 0.5 and not conflict
    warning = ""
    if "sensitive_shared" in must:
        t = top or blocked[0]
        sp_of = next(x for x in spaces if x.name == t.folder.space)
        who = ", ".join(sp_of.shared_with)
        warning = (f"{who} sees everything in {sp_of.policy.get('space_label', sp_of.name)}. This looks like a {'/'.join(sens)} document."
                   if locale.startswith("en") else
                   f"{who} vede tutto in {sp_of.policy.get('space_label', sp_of.name)}. Sembra un documento: {'/'.join(sens)}.")
    blocked.sort(key=lambda s: (-s.score, s.folder.ident))
    if top is None and blocked and blocked[0].score >= thr["propose"]:
        kind = "ask"                       # the only good place is one this item may not go to quietly: the card says so, the default keeps it where it is
    elif top is None or top.score < thr["propose"]:
        kind = "stay"
    elif confident and mode in ("auto", "silent") and not must:
        kind = "file"
    else:
        kind = "ask"
    return Decision(kind=kind, folder=top.folder if top else None, confidence=top.score if top else (blocked[0].score if kind == "ask" else 0.0), evidence=list(top.evidence) if top else [],
                    reason=reason_line(top, locale) if top else REASONS.get(locale.split("-")[0], REASONS["en"])["none"],
                    suggestions=cands[:3], mode=mode, must_ask=must, sensitive=sens, blocked_shared=blocked[:5], warning=warning, deterministic=strongest)
