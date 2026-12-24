# SPDX-License-Identifier: MPL-2.0
"""The organisation policy of one ERI Files space (SPEC §999.2): pure data, one schema, versioned by `schema: 1`.

A space keeps its policy in `.eri-filing.json` at the space root. This module only parses and validates it; it never reads a file,
never calls the model and never writes. The rules of the schema are strict on purpose: an unknown key at any level, a taxonomy deeper
than `max_depth`, a folder name with a slash, a regex where a glob belongs are all refused with a stable code and the FIELD PATH that
failed (never the value, so a refusal can be logged and shown without leaking what a person typed).

**Fails closed.** `parse` raises `PolicyError` for a file that is not valid; whoever applies the policy treats that as «do nothing for
this space», never as «no rules». The filer, the cards and the executor all go through `parse`.

Folders have ROLES bound by uid (`inbox`, `archive`, a `bucket`, a `per_key` folder); the names are only how a missing folder is created
and how a card shows it. `refresh_names` copies the LIVE names over the stored ones, by uid, so a rename in Files never breaks a binding.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

SCHEMA = 1
FILE_NAME = ".eri-filing.json"
MAX_BYTES = 256 * 1024
MAX_DEPTH_LIMIT = 3                     # the decided rule: at most three levels under the space root
MAX_NODES = 400
MAX_RULES = 300
MAX_ROUTER = 50
ABOUT_MAX = 200
NAME_MAX = 120

SENSITIVE_CLASSES = ("health", "legal", "finance", "identity", "intimate")
# «legal documents going into a shared space ALWAYS warn» (owner decision 2026-12-24): `legal` can never be pre-approved for a space
NEVER_OK = frozenset({"legal"})
MODES = ("ask", "auto", "silent")
SOURCES = ("mail_attachment", "eri_mailbox", "chat_export", "inbox", "phone_upload", "import_backlog", "audit")
NODE_ROLES = ("bucket", "per_key", "per_key_template")
RENAME = ("weekly", "off")              # renames are proposed only in the weekly session (owner decision), never on a card
LOCALE_NAMES: Dict[str, Dict[str, str]] = {
    "en": {"inbox": "To sort", "archive": "Archive"},
    "it": {"inbox": "Da sistemare", "archive": "Archivio"},
}
WHEN_LISTS = ("source", "sender_domain", "sender", "doc_type", "correspondent", "keywords_any", "keywords_all", "mime", "space_from")
WHEN_STR = ("filename_glob",)
FORBID = ("numeric_codes", "all_caps", "trailing_copy_suffix")

_UID = re.compile(r"^[0-9a-fA-F][0-9a-fA-F-]{7,63}$")
_KEY = re.compile(r"^[a-z0-9][a-z0-9:_.-]{0,63}$")
_GLOB = re.compile(r"^[\w .*?\[\]\-]{1,100}$")
_RULE_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PERSON = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_LOCALE = re.compile(r"^[a-z]{2}(-[A-Za-z]{2})?$")
_BAD_NAME = frozenset({".", ".."})


class PolicyError(Exception):
    """`code` is stable (`policy.<what>`), `path` names the field (`taxonomy[2].children[0].role`), never a value."""

    def __init__(self, code: str, path: str = ""):
        super().__init__(f"{code} {path}".strip())
        self.code = code
        self.path = path


def _obj(v: Any, path: str, allowed: Sequence[str], required: Sequence[str] = ()) -> Mapping[str, Any]:
    if not isinstance(v, dict):
        raise PolicyError("policy.not_object", path)
    for k in v:
        if k not in allowed:
            raise PolicyError("policy.unknown_key", f"{path}.{k}" if path else str(k)[:40])
    for k in required:
        if k not in v:
            raise PolicyError("policy.missing_key", f"{path}.{k}" if path else k)
    return v


def _text(v: Any, path: str, n: int, *, allow_empty: bool = False) -> str:
    if not isinstance(v, str) or (not v.strip() and not allow_empty):
        raise PolicyError("policy.bad_text", path)
    if len(v) > n or any(ord(c) < 32 or ord(c) == 127 for c in v):
        raise PolicyError("policy.bad_text", path)
    return v.strip()


def _name(v: Any, path: str) -> str:
    s = _text(v, path, NAME_MAX)
    if "/" in s or "\\" in s or s in _BAD_NAME or s.startswith(".eri-") or "\x00" in s:
        raise PolicyError("policy.bad_name", path)
    return s


def _uid(v: Any, path: str) -> str:
    if not isinstance(v, str) or not _UID.match(v):
        raise PolicyError("policy.bad_uid", path)
    return v.lower()


def _str_list(v: Any, path: str, *, n: int = 20, each: int = 64) -> List[str]:
    if not isinstance(v, list) or not v or len(v) > n:
        raise PolicyError("policy.bad_list", path)
    return [_text(x, f"{path}[{i}]", each) for i, x in enumerate(v)]


def _flag(v: Any, path: str) -> bool:
    if not isinstance(v, bool):
        raise PolicyError("policy.bad_bool", path)
    return v


def _enum(v: Any, path: str, allowed: Sequence[str]) -> str:
    if not isinstance(v, str) or v not in allowed:
        raise PolicyError("policy.bad_value", path)
    return v


def _classes(v: Any, path: str) -> List[str]:
    if not isinstance(v, list) or len(v) > len(SENSITIVE_CLASSES):
        raise PolicyError("policy.bad_list", path)
    out: List[str] = []
    for i, c in enumerate(v):
        _enum(c, f"{path}[{i}]", SENSITIVE_CLASSES)
        if c in NEVER_OK:
            raise PolicyError("policy.legal_always_warns", f"{path}[{i}]")
        if c not in out:
            out.append(c)
    return out


# ── the taxonomy ────────────────────────────────────────────────────────────

def _node(raw: Any, path: str, depth: int, max_depth: int, count: List[int]) -> Dict[str, Any]:
    n = _obj(raw, path, ("name", "uid", "role", "key", "about", "children", "sensitive", "nobrain", "create"), ("name",))
    count[0] += 1
    if count[0] > MAX_NODES:
        raise PolicyError("policy.too_many_nodes", path)
    out: Dict[str, Any] = {"name": _name(n["name"], f"{path}.name")}
    if "uid" in n:
        out["uid"] = _uid(n["uid"], f"{path}.uid")
    out["role"] = _enum(n.get("role", "bucket"), f"{path}.role", NODE_ROLES)
    if "key" in n:
        k = n["key"]
        if not isinstance(k, str) or not _KEY.match(k):
            raise PolicyError("policy.bad_key", f"{path}.key")
        out["key"] = k
    if out["role"] == "per_key" and "key" not in out:
        raise PolicyError("policy.missing_key", f"{path}.key")
    if "about" in n:
        out["about"] = _text(n["about"], f"{path}.about", ABOUT_MAX, allow_empty=True)
    if "sensitive" in n:
        out["sensitive"] = _enum(n["sensitive"], f"{path}.sensitive", SENSITIVE_CLASSES)
    if "nobrain" in n:
        out["nobrain"] = _flag(n["nobrain"], f"{path}.nobrain")
    if "create" in n:
        out["create"] = _enum(n["create"], f"{path}.create", ("ask",))     # a new folder is always asked (SPEC §999.4)
    if "children" in n:
        if depth >= max_depth:
            raise PolicyError("policy.too_deep", f"{path}.children")
        ch = n["children"]
        if not isinstance(ch, list) or len(ch) > 100:
            raise PolicyError("policy.bad_list", f"{path}.children")
        out["children"] = [_node(c, f"{path}.children[{i}]", depth + 1, max_depth, count) for i, c in enumerate(ch)]
    return out


def _roles(raw: Any, path: str) -> Dict[str, Dict[str, str]]:
    r = _obj(raw, path, ("inbox", "archive"), ("inbox", "archive"))      # every space has both (decided rule)
    out: Dict[str, Dict[str, str]] = {}
    for role in ("inbox", "archive"):
        n = _obj(r[role], f"{path}.{role}", ("name", "uid"), ("name",))
        out[role] = {"name": _name(n["name"], f"{path}.{role}.name")}
        if "uid" in n:
            out[role]["uid"] = _uid(n["uid"], f"{path}.{role}.uid")
    return out


def _rule(raw: Any, path: str) -> Dict[str, Any]:
    r = _obj(raw, path, ("id", "when", "then", "origin", "approved_by", "since"), ("id", "when", "then", "origin"))
    out: Dict[str, Any] = {"id": r["id"] if isinstance(r["id"], str) and _RULE_ID.match(r["id"]) else _bad("policy.bad_id", f"{path}.id")}
    w = _obj(r["when"], f"{path}.when", WHEN_LISTS + WHEN_STR)
    if not w:
        raise PolicyError("policy.empty_when", f"{path}.when")
    when: Dict[str, Any] = {}
    for k, v in w.items():
        if k in WHEN_STR:
            if not isinstance(v, str) or not _GLOB.match(v):
                raise PolicyError("policy.bad_glob", f"{path}.when.{k}")      # a glob, not a regex: no backtracking
            when[k] = v
        elif k == "source":
            when[k] = [_enum(x, f"{path}.when.source[{i}]", SOURCES) for i, x in enumerate(_str_list(v, f"{path}.when.source"))]
        else:
            when[k] = [x.lower() for x in _str_list(v, f"{path}.when.{k}")]
    out["when"] = when
    t = _obj(r["then"], f"{path}.then", ("folder", "role", "key", "rename", "mode"))
    if "folder" not in t and "role" not in t:
        raise PolicyError("policy.empty_then", f"{path}.then")
    then: Dict[str, Any] = {}
    if "folder" in t:
        then["folder"] = _text(t["folder"], f"{path}.then.folder", 240)
    if "role" in t:
        then["role"] = _enum(t["role"], f"{path}.then.role", ("per_key", "bucket"))
    if "key" in t:
        if not isinstance(t["key"], str) or not _KEY.match(t["key"]):
            raise PolicyError("policy.bad_key", f"{path}.then.key")
        then["key"] = t["key"]
    if "rename" in t:
        then["rename"] = _text(t["rename"], f"{path}.then.rename", 100)
    if "mode" in t:
        then["mode"] = _enum(t["mode"], f"{path}.then.mode", MODES)
    out["then"] = then
    out["origin"] = _enum(r["origin"], f"{path}.origin", ("person", "learned"))
    if "approved_by" in r:
        out["approved_by"] = r["approved_by"] if isinstance(r["approved_by"], str) and _PERSON.match(r["approved_by"]) else _bad("policy.bad_person", f"{path}.approved_by")
    if out["origin"] == "learned" and "approved_by" not in out:
        raise PolicyError("policy.unapproved_rule", f"{path}.approved_by")    # nothing learned is stored here before a person said yes
    if "since" in r:
        out["since"] = r["since"] if isinstance(r["since"], str) and _DATE.match(r["since"]) else _bad("policy.bad_date", f"{path}.since")
    return out


def _bad(code: str, path: str) -> Any:
    raise PolicyError(code, path)


def _naming(raw: Any, path: str) -> Dict[str, Any]:
    n = _obj(raw, path, ("max_depth", "file_pattern", "date_format", "words", "forbid", "rename"))
    md = n.get("max_depth", MAX_DEPTH_LIMIT)
    if isinstance(md, bool) or not isinstance(md, int) or not 1 <= md <= MAX_DEPTH_LIMIT:
        raise PolicyError("policy.bad_depth", f"{path}.max_depth")           # more than three levels is refused, not clamped
    out: Dict[str, Any] = {"max_depth": md, "file_pattern": _text(n.get("file_pattern", "{date} {description}"), f"{path}.file_pattern", 100),
                           "date_format": _text(n.get("date_format", "YYYY-MM-DD"), f"{path}.date_format", 20),
                           "words": _text(n.get("words", "short, plain"), f"{path}.words", 120),
                           "rename": _enum(n.get("rename", "weekly"), f"{path}.rename", RENAME)}
    fb = n.get("forbid", list(FORBID))
    if not isinstance(fb, list) or len(fb) > len(FORBID):
        raise PolicyError("policy.bad_list", f"{path}.forbid")
    out["forbid"] = [_enum(x, f"{path}.forbid[{i}]", FORBID) for i, x in enumerate(fb)]
    return out


def _rotation(raw: Any, path: str) -> List[Dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > 20:
        raise PolicyError("policy.bad_list", path)
    out = []
    for i, x in enumerate(raw):
        e = _obj(x, f"{path}[{i}]", ("from", "older_than_months", "to", "keep_last"), ("from", "older_than_months", "to"))
        m, kl = e["older_than_months"], e.get("keep_last", 0)
        if isinstance(m, bool) or not isinstance(m, int) or not 1 <= m <= 600:
            raise PolicyError("policy.bad_number", f"{path}[{i}].older_than_months")
        if isinstance(kl, bool) or not isinstance(kl, int) or not 0 <= kl <= 1000:
            raise PolicyError("policy.bad_number", f"{path}[{i}].keep_last")
        out.append({"from": _name(e["from"], f"{path}[{i}].from"), "older_than_months": m, "to": _enum(e["to"], f"{path}[{i}].to", ("archive",)), "keep_last": kl})
    return out


def validate(raw: Any) -> Dict[str, Any]:
    """The normalised policy, or `PolicyError`. Idempotent: `validate(validate(x)) == validate(x)`."""
    p = _obj(raw, "", ("schema", "version", "space_label", "locale", "roles", "taxonomy", "naming", "rules", "sensitive_ok", "filers", "archive_rotation"),
             ("schema", "roles"))
    if p["schema"] != SCHEMA or isinstance(p["schema"], bool):
        raise PolicyError("policy.schema", "schema")
    out: Dict[str, Any] = {"schema": SCHEMA}
    v = p.get("version", 1)
    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 10_000_000:
        raise PolicyError("policy.bad_number", "version")
    out["version"] = v
    out["space_label"] = _text(p.get("space_label", "Space"), "space_label", NAME_MAX)
    loc = p.get("locale", "en")
    if not isinstance(loc, str) or not _LOCALE.match(loc):
        raise PolicyError("policy.bad_value", "locale")
    out["locale"] = loc
    out["roles"] = _roles(p["roles"], "roles")
    naming = _naming(p.get("naming", {}), "naming")
    out["naming"] = naming
    tax = p.get("taxonomy", [])
    if not isinstance(tax, list) or len(tax) > 200:
        raise PolicyError("policy.bad_list", "taxonomy")
    count = [0]
    out["taxonomy"] = [_node(n, f"taxonomy[{i}]", 1, naming["max_depth"], count) for i, n in enumerate(tax)]
    rules = p.get("rules", [])
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise PolicyError("policy.bad_list", "rules")
    out["rules"] = [_rule(r, f"rules[{i}]") for i, r in enumerate(rules)]
    ids = [r["id"] for r in out["rules"]]
    if len(set(ids)) != len(ids):
        raise PolicyError("policy.duplicate_id", "rules")
    out["sensitive_ok"] = _classes(p.get("sensitive_ok", []), "sensitive_ok")
    fl = p.get("filers", [])
    if not isinstance(fl, list) or len(fl) > 20 or not all(isinstance(x, str) and _PERSON.match(x) for x in fl):
        raise PolicyError("policy.bad_list", "filers")
    out["filers"] = list(dict.fromkeys(fl))
    out["archive_rotation"] = _rotation(p.get("archive_rotation", []), "archive_rotation")   # none until the owner asks (decision)
    uids = [u for u in _uids(out) if u]
    if len(set(uids)) != len(uids):
        raise PolicyError("policy.duplicate_uid", "")
    return out


def parse(data: bytes) -> Dict[str, Any]:
    """The file's bytes -> a validated policy. Anything wrong (size, encoding, JSON, schema) is a `PolicyError`: fail closed."""
    if len(data) > MAX_BYTES:
        raise PolicyError("policy.too_big")
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise PolicyError("policy.corrupt") from None
    return validate(raw)


def dump(policy: Mapping[str, Any]) -> bytes:
    """The canonical bytes written to the space (stable key order, so a no-op save is a no-op in Files too)."""
    return (json.dumps(validate(policy), ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def default(label: str = "Space", locale: str = "en", filers: Sequence[str] = ()) -> Dict[str, Any]:
    names = LOCALE_NAMES.get(locale.split("-")[0], LOCALE_NAMES["en"])
    return validate({"schema": SCHEMA, "version": 1, "space_label": label, "locale": locale,
                     "roles": {"inbox": {"name": names["inbox"]}, "archive": {"name": names["archive"]}},
                     "filers": list(filers)})


# ── lookups (by uid, never by name) ─────────────────────────────────────────

def _uids(policy: Mapping[str, Any]) -> List[Optional[str]]:
    out: List[Optional[str]] = [policy["roles"]["inbox"].get("uid"), policy["roles"]["archive"].get("uid")]

    def walk(nodes: Sequence[Mapping[str, Any]]) -> None:
        for n in nodes:
            out.append(n.get("uid"))
            walk(n.get("children") or [])
    walk(policy.get("taxonomy") or [])
    return out


def role_uid(policy: Mapping[str, Any], role: str) -> Optional[str]:
    """The folder bound to `inbox` / `archive`; None while it is only planned (no uid yet)."""
    return (policy["roles"].get(role) or {}).get("uid")


def find(policy: Mapping[str, Any], uid: str) -> Optional[Tuple[Tuple[str, ...], Mapping[str, Any]]]:
    """`(path of names, node)` of the taxonomy node with this uid, or None."""
    def walk(nodes: Sequence[Mapping[str, Any]], path: Tuple[str, ...]):
        for n in nodes:
            here = path + (n["name"],)
            if n.get("uid") == uid:
                return here, n
            hit = walk(n.get("children") or [], here)
            if hit:
                return hit
        return None
    return walk(policy.get("taxonomy") or [], ())


def refresh_names(policy: Mapping[str, Any], live: Mapping[str, str]) -> Tuple[Dict[str, Any], List[str]]:
    """Copy the live folder names (uid -> name) over the stored ones and report the uids that no longer exist (policy drift: the filer
    then treats the node as planned again and asks). A rename in Files never breaks a binding because the binding is the uid."""
    import copy
    p = copy.deepcopy(dict(policy))
    gone: List[str] = []

    def fix(d: Dict[str, Any]) -> None:
        u = d.get("uid")
        if u:
            if u in live:
                d["name"] = live[u]
            else:
                gone.append(u)

    for r in ("inbox", "archive"):
        fix(p["roles"][r])

    def walk(nodes: List[Dict[str, Any]]) -> None:
        for n in nodes:
            fix(n)
            walk(n.get("children") or [])
    walk(p.get("taxonomy") or [])
    return p, gone


def rules_in_words(policy: Mapping[str, Any]) -> List[Dict[str, str]]:
    """Each rule as `{id, when, then}` plain text for the settings page (names resolved from the taxonomy, no ids)."""
    out = []
    for r in policy.get("rules") or []:
        parts = []
        for k, v in r["when"].items():
            parts.append(f"{k.replace('_', ' ')} {', '.join(v) if isinstance(v, list) else v}")
        dest = ""
        t = r["then"]
        if "folder" in t:
            head, _, tail = t["folder"].partition("/")
            hit = find(policy, head.lower())
            dest = " / ".join(((policy["space_label"],) + hit[0]) if hit else (policy["space_label"],)) + (f" / {tail}" if tail else "")
        elif "role" in t:
            dest = f"{t['role']} {t.get('key', '')}".strip()
        out.append({"id": r["id"], "when": " and ".join(parts), "then": dest, "origin": r["origin"]})
    return out
