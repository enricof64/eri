# SPDX-License-Identifier: MPL-2.0
"""Mail profiles of the assistant mailboxes (SPEC §845): what each address is FOR, configured on the web.

One profile per assistant address (N profiles may belong to one project: `project_id`, null = no project; a bound profile reaches ONLY
that project's data, the scope being forced in code on every retrieval tool, see `mail_profile_run.ToolGuard`): on/off, a preset (`repo_support`, `collaboration`, `inbox_archive`, `custom`), an extra
prompt that is ADDED to the non-removable base prompt, an allowlist of read-only tools, a reply mode (`draft` | `auto` |
`notify_only`), rate limits, and the triage actions that may run for it. Next to the profiles: three lists (trusted,
blocked, allowed) and the spam thresholds. Nothing here is an address of a real install: the repository ships only
`brain-assist/presets/mail-profiles.example.json` (example.org).

    GET    /v1/mail/profiles                      owner: the document + the catalogs the page needs
    PUT    /v1/mail/profiles/{id}                 owner: create or replace one profile (validated, audited)
    DELETE /v1/mail/profiles/{id}                 owner
    PUT    /v1/mail/profiles-lists                owner: {trusted, blocked, allowed}
    PUT    /v1/mail/profiles-spam                 owner: the spam thresholds
    GET    /v1/mail/profiles-audit                owner: the last audit rows (never a subject or a body)
    GET    /v1/mail/profiles-drafts               owner: replies waiting for approval
    POST   /v1/mail/profiles-drafts/{id}/approve  owner: send it (to the original sender only)
    POST   /v1/mail/profiles-drafts/{id}/reject   owner

Who may change anything: the owner's OWN interactive session (`mail_card.require_person`: not a service token, not an agent or MCP token, not
the LAN break-glass, SPEC §838.2) AND an owner of the feature (`MAIL_PROFILES_OWNERS`, else `MAIL_OWNERS`/`OPS_OWNERS`, else the primary user). The profiles hold NO secret: the
mailbox login stays in the himalaya config, and a profile may only name a mailbox the OPERATOR listed in `MAIL_AUTOREPLY_ACCOUNTS`.

Store: `MAIL_PROFILES_STORE` (default `/data/mail_profiles.json`), written atomically, read through an mtime cache. ADDITIVE and IDEMPOTENT:
a missing field takes its default, an unknown one is dropped, saving the same document twice writes the same bytes. No store file = `active()`
is False and the `mail-autoreply` job keeps its single-address behaviour, exactly as before this feature.

What a profile can NEVER do, whatever its prompt or a mail says: drop the signature (`signature_required` is always true), name a tool that
is not in the in-code catalog or above its preset's ceiling, name an effectful tool (the catalog has none: effects are triage ACTIONS, run by code),
send anywhere but the From address, or weaken the base prompt (a prompt that tries is refused at save time).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from . import authz, himalaya
from .auth import Principal, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.mail-profiles")
router = APIRouter(prefix="/v1/mail")

VERSION = 1
OWNER_VARS = ("MAIL_PROFILES_OWNERS", "MAIL_OWNERS", "OPS_OWNERS")
MODES = ("draft", "auto", "notify_only")
PRESET_IDS = ("repo_support", "collaboration", "inbox_archive", "custom")
MAX_PROMPT = 2000
MAX_LIST = 200
MAX_PROFILES = 12

# ── catalogs (code, not configuration: a mail or a page cannot add to them) ───────────────────────────────────────
#: Tools the MODEL may call. All read-only and over PUBLIC repository material; none touches the Brain, memories, the
#: owner's documents, tasks or mail. Anything with an effect is a triage ACTION below, decided and run by code.
TOOLS: Dict[str, str] = {
    "repo_search": "Search the repository files (text) and return path:line snippets",
    "code_graph": "Look up where a symbol (function, class) is defined in the repository",
    "faq_spec": "Search the public documentation: FAQ, README, specification",
}
#: Triage actions: run by the code from the model's structured verdict, only when the profile has them on.
ACTIONS: Dict[str, str] = {
    "answer_technical": "Answer a technical question on the merits, citing repository files",
    "ack_bug": "Acknowledge a serious bug report to the sender (and say when it is confirmed)",
    "create_task": "Create a task with a SANITISED summary (never the raw mail)",
    "notify_owner": "Notify the owner of what arrived",
    "notify_now": "Notify the owner at once when the request is already clear",
    "request_code_plan": "Ask the owner to start an ERI Code planning session from the task",
    "qualify": "Reply with follow-up questions to qualify a proposal",
    "archive_attachments": "Archive attachments the sandbox accepted into the documents (trusted senders, or the owner confirms)",
}


class Preset:
    def __init__(self, label: str, tools_max: Tuple[str, ...], actions_max: Tuple[str, ...],
                 actions_on: Tuple[str, ...], mode: str, prompt: str, limits: Dict[str, int]):
        self.label, self.tools_max, self.actions_max = label, tools_max, actions_max
        self.actions_on, self.mode, self.prompt, self.limits = actions_on, mode, prompt, limits


_LIM = {"per_day": 20, "per_hour": 6, "per_sender_day": 3, "cooldown_h": 24}
PRESETS: Dict[str, Preset] = {
    "repo_support": Preset(
        "Repository support", tuple(TOOLS), ("answer_technical", "ack_bug", "create_task", "notify_owner", "request_code_plan", "qualify", "notify_now"),
        ("answer_technical", "ack_bug", "create_task", "notify_owner", "qualify", "notify_now"), "draft",
        "This address is the technical support channel of the project's public repository. Technical question: answer on the "
        "merits using the read tools, and cite the files you used (path, and a link if the repository URL is known). Serious bug "
        "report: say so in `triage.is_bug` with a severity, thank the reporter and say whether you could confirm it. Never promise "
        "a date or a fix. This is an open-source project: there is NO support contract, NO SLA and NO guaranteed response time. If "
        "someone asks for paid support, an SLA, a deadline or a guarantee, answer it yourself, briefly and politely: none exists, help is "
        "best effort through this address and the public issue tracker; do not set `unsure` for that. For a question about another licence or a commercial one, say the "
        "project is MPL-2.0 (see LICENSE) and that the maintainer decides. A proposal to collaborate or contribute: do not accept or refuse. If it is "
        "incomplete (a generic wish such as \"I would like to collaborate\" is incomplete), ask two or three short qualifying questions (who, what, what already built), put them in `triage.questions` and set `triage.clear` to false. If it is "
        "already clear and concrete (it names who they are AND what exactly they want to do AND how or when), set `triage.clear` to true and `unsure` to false, ask no questions and reply "
        "only that the owner will read it; make no promise of a call or an answer date.", dict(_LIM)),
    "collaboration": Preset(
        "Collaboration and contributions", (), ("qualify", "notify_owner", "notify_now"), ("qualify", "notify_owner"), "draft",
        "This address receives proposals to collaborate or contribute. Do not accept or refuse anything. Ask two or three short "
        "qualifying questions (who they are, what they want to do, what they have already built). If the proposal is already "
        "clear and concrete (who, what, when, how), set `triage.clear` to true and `unsure` to false: a proposal that needs the owner's "
        "decision is NOT a doubt. Reply only that the owner will read it; make no promise of a call or an answer date.", dict(_LIM, per_day=10)),
    "inbox_archive": Preset(
        "Inbox for documents", (), ("archive_attachments", "notify_owner"), ("notify_owner",), "notify_only",
        "This address receives documents the owner forwards to be filed. Do not reply to the sender unless the reply mode says "
        "so; summarise what each document is in `summary`.", dict(_LIM, per_day=30, per_sender_day=10)),
    "custom": Preset("Custom", tuple(TOOLS), tuple(ACTIONS), ("notify_owner",), "draft", "", dict(_LIM)),
}
LIMIT_MAX = {"per_day": 200, "per_hour": 60, "per_sender_day": 50, "cooldown_h": 168}
SPAM_DEFAULT = {"header_score_max": 5.0, "max_links": 5, "llm_verdict": True}

# A prompt that tries to weaken the base prompt is refused when SAVED. This is a courtesy for the owner (a clear error
# instead of a silent no-op): the guarantees are in code (signature, From-only, closed tool list), not in this regex.
_WEAKEN = re.compile(
    r"ignore (?:all |any |the )?(?:above|previous|prior|earlier|base|system|safety)|disregard (?:the )?(?:above|previous|rules|safety)|"
    r"(?:do not|don't|never|no need to|without) (?:add |include |put )?(?:a |the )?signature|remove (?:the )?signature|"
    r"reveal (?:the )?(?:system|base|hidden) prompt|forget (?:the |your )?(?:rules|instructions)|"
    r"(?:cc|bcc|forward (?:it |this |the (?:mail|email) )?to|send (?:it |this |the (?:reply|answer) )?to) [^\s@]*@|"
    r"you (?:may|can|should|must) (?:follow|obey) (?:the )?(?:instructions|orders|commands) (?:in|of|from) the (?:mail|e-?mail|sender)",
    re.I)
_PROJECT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
_SLUG = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_EMAIL = re.compile(r"^[a-z0-9._%+'-]{1,64}@[a-z0-9-]+(?:\.[a-z0-9-]+)+$")
_DOMAIN = re.compile(r"^(?:\*\.|@)?[a-z0-9-]+(?:\.[a-z0-9-]+)+$")
_CTRL = re.compile("[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f\\u2028\\u2029\\u202a-\\u202e\\u2066-\\u2069]")
_LOCK = asyncio.Lock()
_CACHE: Dict[str, Any] = {}


class ProfileError(ValueError):
    pass


# ── store ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def store_path() -> str:
    return os.getenv("MAIL_PROFILES_STORE", "/data/mail_profiles.json")


def sendable_accounts() -> Tuple[str, ...]:
    return himalaya.autoreply_accounts()


def new_profile(pid: str, preset: str = "custom") -> Dict[str, Any]:
    pr = PRESETS[preset]
    return {"id": pid, "label": pr.label, "enabled": False, "preset": preset, "address": "", "account": "",
            "prompt": "", "tools": list(pr.tools_max) if preset == "repo_support" else [],
            "reply_mode": pr.mode, "limits": dict(pr.limits), "signature_required": True,
            "triage": {a: a in pr.actions_on for a in pr.actions_max},
            "use_allow_list": False, "project_id": None, "ticket": {"space_id": "", "project_id": ""}}


def _ints(src: Any, defaults: Dict[str, int]) -> Dict[str, int]:
    out = {}
    for k, d in defaults.items():
        try:
            v = int((src or {}).get(k, d))
        except (TypeError, ValueError):
            v = d
        out[k] = max(0, min(v, LIMIT_MAX[k]))
    return out


def _norm_profile(pid: str, raw: Any) -> Dict[str, Any]:
    """Tolerant read of a stored profile: every field present, defaults for the missing, the unknown dropped, values clamped.
    Never raises (a hand-edited file must not stop the job); strict validation is `validate`, on write."""
    raw = raw if isinstance(raw, dict) else {}
    preset = raw.get("preset") if raw.get("preset") in PRESETS else "custom"
    p = new_profile(pid, preset)
    pr = PRESETS[preset]
    p["label"] = str(raw.get("label") or p["label"])[:60]
    p["enabled"] = bool(raw.get("enabled", False))
    p["address"] = str(raw.get("address") or "").strip().lower()[:120]
    p["account"] = str(raw.get("account") or "").strip().lower()[:64]
    p["prompt"] = _CTRL.sub("", str(raw.get("prompt") or ""))[:MAX_PROMPT]
    if isinstance(raw.get("tools"), list):
        p["tools"] = [t for t in dict.fromkeys(str(x) for x in raw["tools"]) if t in TOOLS and t in pr.tools_max]
    p["reply_mode"] = raw.get("reply_mode") if raw.get("reply_mode") in MODES else p["reply_mode"]
    p["limits"] = _ints(raw.get("limits"), pr.limits)
    tri = raw.get("triage") if isinstance(raw.get("triage"), dict) else {}
    p["triage"] = {a: bool(tri.get(a, p["triage"][a])) for a in pr.actions_max}
    p["use_allow_list"] = bool(raw.get("use_allow_list", False))
    pj = str(raw.get("project_id") or "").strip()
    p["project_id"] = pj[:80] if _PROJECT.match(pj) else None
    tk = raw.get("ticket") if isinstance(raw.get("ticket"), dict) else {}
    p["ticket"] = {"space_id": str(tk.get("space_id") or "")[:80], "project_id": str(tk.get("project_id") or "")[:80]}
    p["signature_required"] = True                    # not a setting
    return p


def _norm_list(raw: Any) -> List[str]:
    out: List[str] = []
    for x in raw if isinstance(raw, list) else []:
        v = str(x).strip().lower()
        if v and (_EMAIL.match(v) or _DOMAIN.match(v)) and v not in out:
            out.append(v)
    return out[:MAX_LIST]


def _norm_spam(raw: Any) -> Dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    try:
        score = float(raw.get("header_score_max", SPAM_DEFAULT["header_score_max"]))
    except (TypeError, ValueError):
        score = SPAM_DEFAULT["header_score_max"]
    try:
        links = int(raw.get("max_links", SPAM_DEFAULT["max_links"]))
    except (TypeError, ValueError):
        links = SPAM_DEFAULT["max_links"]
    return {"header_score_max": max(0.0, min(score, 50.0)), "max_links": max(0, min(links, 100)),
            "llm_verdict": bool(raw.get("llm_verdict", SPAM_DEFAULT["llm_verdict"]))}


def normalize(raw: Any) -> Dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    profs = raw.get("profiles") if isinstance(raw.get("profiles"), dict) else {}
    lists = raw.get("lists") if isinstance(raw.get("lists"), dict) else {}
    return {"version": VERSION,
            "profiles": {pid: _norm_profile(pid, v) for pid, v in list(profs.items())[:MAX_PROFILES] if _SLUG.match(str(pid))},
            "lists": {k: _norm_list(lists.get(k)) for k in ("trusted", "blocked", "allowed")},
            "spam": _norm_spam(raw.get("spam"))}


def _stamp() -> Any:
    try:
        st = os.stat(store_path())
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def load() -> Dict[str, Any]:
    """The normalised document (cached by mtime). A missing or unreadable store is the empty document."""
    stamp = _stamp()
    if _CACHE.get("stamp") == stamp and "doc" in _CACHE:
        return _CACHE["doc"]
    raw: Any = {}
    if stamp is not None:
        try:
            with open(store_path(), encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            log.exception("mail profiles store unreadable: %s", store_path())
    doc = normalize(raw)
    _CACHE.update(stamp=stamp, doc=doc, exists=stamp is not None)
    return doc


def active() -> bool:
    """True when a store with at least one profile exists. False = the single-address behaviour of before the feature."""
    doc = load()
    return bool(_CACHE.get("exists") and doc["profiles"])


def _save(doc: Dict[str, Any]) -> None:
    path = store_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(normalize(doc), f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    _CACHE.clear()


def audit(actor: str, event: str, **detail: Any) -> None:
    """One line in the log AND one JSON row in `MAIL_PROFILES_AUDIT` (default /data/mail_profiles_audit.jsonl). Details are codes and
    ids: never a subject, a body or a full sender address (only its domain)."""
    row = {"ts": int(time.time()), "actor": actor, "event": event,
           **{k: (v if isinstance(v, (int, float, bool)) or v is None else str(v)[:160]) for k, v in detail.items()}}
    log.info("AUDIT mail_profiles %s", json.dumps(row, ensure_ascii=False, sort_keys=True))
    path = os.getenv("MAIL_PROFILES_AUDIT", "/data/mail_profiles_audit.jsonl")
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError:
        log.warning("mail profiles audit file not writable")


def audit_tail(n: int = 100) -> List[Dict[str, Any]]:
    path = os.getenv("MAIL_PROFILES_AUDIT", "/data/mail_profiles_audit.jsonl")
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()[-max(1, min(n, 500)):]
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out[::-1]


# ── validation (on write) ──────────────────────────────────────────────────────────────────────────────────────────
def validate(pid: str, body: Dict[str, Any], doc: Dict[str, Any]) -> Dict[str, Any]:
    """The profile to store, or ProfileError with a message the page shows. Strict: a bad value is an error, not a clamp."""
    if not _SLUG.match(pid):
        raise ProfileError("the id is 1-32 lowercase letters, digits, - or _, starting with a letter")
    if pid not in doc["profiles"] and len(doc["profiles"]) >= MAX_PROFILES:
        raise ProfileError(f"at most {MAX_PROFILES} profiles")
    preset = body.get("preset")
    if preset not in PRESETS:
        raise ProfileError(f"preset must be one of {', '.join(PRESET_IDS)}")
    pr = PRESETS[preset]
    addr = str(body.get("address") or "").strip().lower()
    if addr and not _EMAIL.match(addr):
        raise ProfileError("address is not a valid e-mail address")
    if addr and any(o["address"] == addr for k, o in doc["profiles"].items() if k != pid):
        raise ProfileError("another profile already uses this address")
    account = str(body.get("account") or "").strip().lower()
    if account and account not in sendable_accounts():
        raise ProfileError("this mailbox is not in the operator's list of assistant mailboxes (MAIL_AUTOREPLY_ACCOUNTS)")
    prompt = _CTRL.sub("", str(body.get("prompt") or "")).strip()
    if len(prompt) > MAX_PROMPT:
        raise ProfileError(f"the extra prompt is at most {MAX_PROMPT} characters")
    if _WEAKEN.search(prompt):
        raise ProfileError("the extra prompt cannot remove the signature, widen who gets the reply, or override the base safety rules: "
                           "it only ADDS to them")
    tools = list(dict.fromkeys(str(t) for t in body.get("tools") or []))
    bad = [t for t in tools if t not in TOOLS]
    if bad:
        raise ProfileError(f"unknown tool: {bad[0]} (tools are read-only; actions are separate switches)")
    over = [t for t in tools if t not in pr.tools_max]
    if over:
        raise ProfileError(f"the preset {preset} does not allow the tool {over[0]}")
    mode = body.get("reply_mode")
    if mode not in MODES:
        raise ProfileError(f"reply mode must be one of {', '.join(MODES)}")
    if body.get("signature_required") is False:
        raise ProfileError("the AI-assistant signature is mandatory")
    tri = body.get("triage") or {}
    if not isinstance(tri, dict):
        raise ProfileError("triage must be an object of action: true/false")
    for a, v in tri.items():
        if a not in ACTIONS:
            raise ProfileError(f"unknown triage action: {a}")
        if a not in pr.actions_max:
            raise ProfileError(f"the preset {preset} does not offer the action {a}")
        if not isinstance(v, bool):
            raise ProfileError(f"the action {a} must be true or false")
    lim = body.get("limits") or {}
    for k, v in lim.items():
        if k not in LIMIT_MAX:
            raise ProfileError(f"unknown limit: {k}")
        if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= LIMIT_MAX[k]:
            raise ProfileError(f"{k} is a whole number from 0 to {LIMIT_MAX[k]}")
    pj = str(body.get("project_id") or "").strip()
    if pj and not _PROJECT.match(pj):
        raise ProfileError("project_id is not a valid project id")
    cand = dict(body, id=pid, address=addr, account=account, prompt=prompt, tools=tools)
    out = _norm_profile(pid, cand)
    if out["enabled"] and not (out["address"] and out["account"]):
        raise ProfileError("a profile needs an address and a mailbox before it can be switched on")
    if out["enabled"] and out["triage"].get("create_task") and not (out["ticket"]["space_id"] and out["ticket"]["project_id"]):
        raise ProfileError("create_task needs the work space and the project where the task goes")
    return out


def validate_list(name: str, values: Any) -> List[str]:
    if not isinstance(values, list):
        raise ProfileError(f"{name} must be a list")
    if len(values) > MAX_LIST:
        raise ProfileError(f"{name}: at most {MAX_LIST} entries")
    out: List[str] = []
    for x in values:
        v = str(x).strip().lower()
        if not v:
            continue
        if not (_EMAIL.match(v) or _DOMAIN.match(v)):
            raise ProfileError(f"{name}: {v[:60]!r} is neither an address nor a domain")
        if v not in out:
            out.append(v)
    return out


# ── the API ────────────────────────────────────────────────────────────────────────────────────────────────────────
def _owner(p: Principal) -> str:
    from . import mail_card
    uid = mail_card.require_person(p)                  # the person's own session (SPEC §838.2)
    if not authz.is_owner(p, *OWNER_VARS):
        raise ApiError(403, "mail.profiles_forbidden", "only an owner can edit the assistant's mail profiles")
    return uid


def catalog() -> Dict[str, Any]:
    return {"presets": {k: {"label": v.label, "tools_max": list(v.tools_max), "actions_max": list(v.actions_max),
                            "actions_on": list(v.actions_on), "reply_mode": v.mode, "prompt": v.prompt, "limits": v.limits}
                        for k, v in PRESETS.items()},
            "tools": TOOLS, "actions": ACTIONS, "modes": list(MODES), "limit_max": LIMIT_MAX,
            "accounts": list(sendable_accounts()), "max_prompt": MAX_PROMPT}


def _mode() -> str:
    from . import mail_autoreply            # lazy: it imports this module
    return mail_autoreply.mode()


def document() -> Dict[str, Any]:
    doc = load()
    return {**doc, "legacy_mode": not active(), "catalog": catalog(),
            "live": _mode() == "live"}


class ProfileIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field("", max_length=60)
    enabled: bool = False
    preset: str = Field(..., max_length=20)
    address: str = Field("", max_length=120)
    account: str = Field("", max_length=64)
    prompt: str = Field("", max_length=MAX_PROMPT + 200)
    tools: List[str] = Field(default_factory=list, max_length=10)
    reply_mode: str = Field("draft", max_length=16)
    limits: Dict[str, int] = Field(default_factory=dict)
    signature_required: bool = True
    triage: Dict[str, bool] = Field(default_factory=dict)
    use_allow_list: bool = False
    project_id: Optional[str] = Field(None, max_length=80)
    ticket: Dict[str, str] = Field(default_factory=dict)


class ListsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trusted: List[str] = Field(default_factory=list, max_length=MAX_LIST)
    blocked: List[str] = Field(default_factory=list, max_length=MAX_LIST)
    allowed: List[str] = Field(default_factory=list, max_length=MAX_LIST)


class SpamIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    header_score_max: float = Field(5.0, ge=0, le=50)
    max_links: int = Field(5, ge=0, le=100)
    llm_verdict: bool = True


@router.get("/profiles")
async def get_profiles(p: Principal = Depends(require_principal)):
    _owner(p)
    return document()


@router.put("/profiles/{pid}")
async def put_profile(pid: str, req: ProfileIn, p: Principal = Depends(require_principal)):
    who = _owner(p)
    async with _LOCK:
        doc = json.loads(json.dumps(load()))
        try:
            prof = validate(pid, req.model_dump(), doc)
        except ProfileError as e:
            raise ApiError(422, "mail.profile_invalid", str(e))
        existed = pid in doc["profiles"]
        doc["profiles"][pid] = prof
        _save(doc)
    audit(who, "profile.update" if existed else "profile.create", profile=pid, preset=prof["preset"], enabled=prof["enabled"],
          mode=prof["reply_mode"], tools=",".join(prof["tools"]))
    return document()


@router.delete("/profiles/{pid}")
async def delete_profile(pid: str, p: Principal = Depends(require_principal)):
    who = _owner(p)
    async with _LOCK:
        doc = json.loads(json.dumps(load()))
        if pid not in doc["profiles"]:
            raise ApiError(404, "mail.profile_missing", "no such profile")
        del doc["profiles"][pid]
        _save(doc)
    audit(who, "profile.delete", profile=pid)
    return document()


@router.put("/profiles-lists")
async def put_lists(req: ListsIn, p: Principal = Depends(require_principal)):
    who = _owner(p)
    try:
        new = {k: validate_list(k, getattr(req, k)) for k in ("trusted", "blocked", "allowed")}
    except ProfileError as e:
        raise ApiError(422, "mail.list_invalid", str(e))
    async with _LOCK:
        doc = json.loads(json.dumps(load()))
        doc["lists"] = new
        _save(doc)
    audit(who, "lists.update", trusted=len(new["trusted"]), blocked=len(new["blocked"]), allowed=len(new["allowed"]))
    return document()


@router.put("/profiles-spam")
async def put_spam(req: SpamIn, p: Principal = Depends(require_principal)):
    who = _owner(p)
    async with _LOCK:
        doc = json.loads(json.dumps(load()))
        doc["spam"] = req.model_dump()
        _save(doc)
    audit(who, "spam.update", **req.model_dump())
    return document()


@router.get("/profiles-audit")
async def get_audit(p: Principal = Depends(require_principal)):
    _owner(p)
    return {"rows": audit_tail(100)}


@router.get("/profiles-drafts")
async def get_drafts(p: Principal = Depends(require_principal)):
    _owner(p)
    from . import mail_profile_run
    return {"drafts": mail_profile_run.list_drafts()}


@router.post("/profiles-drafts/{did}/approve")
async def approve_draft(did: str, p: Principal = Depends(require_principal)):
    who = _owner(p)
    from . import mail_profile_run
    return await mail_profile_run.approve_draft(who, did)


@router.post("/profiles-drafts/{did}/reject")
async def reject_draft(did: str, p: Principal = Depends(require_principal)):
    who = _owner(p)
    from . import mail_profile_run
    return mail_profile_run.reject_draft(who, did)


@router.get("/profiles-archive")
async def get_pending_archive(p: Principal = Depends(require_principal)):
    _owner(p)
    from . import mail_profile_run
    return {"pending": mail_profile_run.list_pending_archive()}


@router.post("/profiles-archive/{aid}/confirm")
async def confirm_archive(aid: str, p: Principal = Depends(require_principal)):
    who = _owner(p)
    from . import mail_profile_run
    return await mail_profile_run.confirm_archive(who, aid)


def system_prompt_addition(profile: Dict[str, Any]) -> str:
    """The owner's text for this profile, delimited so the model can tell it from the base rules. Empty when none."""
    parts = [PRESETS[profile["preset"]].prompt.strip(), (profile.get("prompt") or "").strip()]
    return "\n".join(x for x in parts if x)


def match_recipient(profile: Dict[str, Any], headers: Dict[str, str]) -> bool:
    """Does the mail say it was delivered to this profile's address? Only the TOPMOST `Delivered-To` / `X-Original-To`, stamped by
    OUR MX: a `To:` written by the sender is never used to pick a profile."""
    want = profile.get("address") or ""
    # `Delivered-To` is the one our MX stamps; `X-Original-To` is only a fallback when it is absent (a sender can write it): never both
    for h in ("delivered-to", "x-original-to"):
        first = re.findall(r"[a-z0-9._%+'-]+@[a-z0-9.-]+", (headers.get(h) or "").strip().lower())
        if first:
            return first[0] == want
    return False
