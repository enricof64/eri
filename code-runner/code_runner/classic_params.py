# SPDX-License-Identifier: MPL-2.0
"""The parameters of what Classic does without asking, in ONE place (SPEC §856).

ERI Chat, ERI Code and QuERI (the `eri` CLI) share these semantics. This module is the canonical definition: the
defaults, the bounded choices, the validation and the shipped minimum that no setting can lower. `apps/eri-cli/core/policy/classic.json`
is generated from it (`python3 apps/eri-cli/core/policy/gen_classic.py`) and read by the CLI's TypeScript port; a pytest fails when
they diverge, and `classic_golden.jsonl` (rows produced here, run on both sides) fails when the two implementations disagree.

Pure: no I/O. The person's values live in brain-assist (`/v1/app/settings/safety`); the runner receives them with the session
(`meta.classic_params`) and validates them again here, so a value that is not valid is never applied.
"""
from __future__ import annotations

import contextvars
import re
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Tuple

AUTONOMY = ("classic", "plan", "semi_auto", "full_auto")
MAX_HOSTS = 20

# The commands of a session's own worktree that Classic lets through, as bounded choices (id -> what it covers).
# Nothing outside this catalogue can be added: a person only switches whole entries on or off.
TOOLCHAIN: Dict[str, str] = {
    "pytest": "pytest, python -m pytest",
    "python_tools": "python -m ruff|black|mypy|unittest|compileall",
    "linters": "ruff, black, isort, flake8, mypy, pyright, eslint, prettier, tsc, biome, gofmt, shellcheck",
    "js_tests": "vitest, jest, npm|pnpm|yarn|bun test",
    "js_scripts": "npm|pnpm|yarn|bun run test|build|lint|format|fmt|typecheck|check",
    "go": "go test|build|vet|fmt",
    "cargo": "cargo test|build|check|clippy|fmt",
    "make": "make test|build|lint|fmt|format|check|all|typecheck",
    "git_read": "git status|diff|log|show|rev-parse|ls-files",
    "git_local": "git add|commit|stash",
}

# What always arms the exfiltration guard (a private read, SPEC §83.2): shown to the person, never editable.
GUARD_ARMED_BY: Tuple[str, ...] = ("brain_memories", "agent_memory", "coding_sessions_journal", "tickets_and_work_context",
                                   "host_read", "host_exec", "artifacts", "listing_of_a_denied_path")
# What does NOT arm it (SPEC §855.2): the code graph and offline docs, a listing of a readable folder.
GUARD_NOT_ARMED_BY: Tuple[str, ...] = ("code_graph", "offline_docs", "listing_of_a_readable_folder")
# Protections no setting can lower (SPEC §25, §83, §580, privacy guard).
HARD_DENIES: Tuple[str, ...] = ("deny_list", "secret_scan", "protected_paths", "remote_machine_rules", "privacy_guard")

_HOST = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")
_BAD_SUFFIX = (".local", ".internal", ".lan", ".home", ".localhost", ".corp", ".intranet", ".test", ".invalid", ".example")


@dataclass(frozen=True)
class Params:
    relaxed: bool = True
    known_hosts_extra: Tuple[str, ...] = ()
    own_toolchain: FrozenSet[str] = frozenset(TOOLCHAIN)
    default_autonomy: str = "classic"
    human_gate_default: bool = True

    def as_dict(self) -> Dict[str, Any]:
        return {"relaxed": self.relaxed, "known_hosts_extra": list(self.known_hosts_extra),
                "own_toolchain": [k for k in TOOLCHAIN if k in self.own_toolchain],
                "default_autonomy": self.default_autonomy, "human_gate_default": self.human_gate_default}


DEFAULTS = Params()
FIELDS = tuple(DEFAULTS.as_dict())


class ParamError(ValueError):
    """`code` is a stable key: `<field>` (the field is not valid), `unknown` (a field that does not exist)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def clean_host(h: Any) -> str:
    s = str(h or "").strip().lower().rstrip(".")
    if not _HOST.match(s) or s.endswith(_BAD_SUFFIX) or re.fullmatch(r"[0-9.]+", s):
        raise ParamError("known_hosts_extra", f"not a public host name: {str(h)[:60]!r}")
    return s


def validate(raw: Mapping[str, Any], base: Params = DEFAULTS) -> Params:
    """`base` with the fields of `raw` applied; raises ParamError on anything that is not valid. A field left out keeps `base`."""
    for k in raw:
        if k not in FIELDS:
            raise ParamError("unknown", f"unknown setting: {str(k)[:40]}")
    d = base.as_dict()
    d.update({k: v for k, v in raw.items() if v is not None})
    if not isinstance(d["relaxed"], bool):
        raise ParamError("relaxed", "relaxed is true or false")
    if not isinstance(d["human_gate_default"], bool):
        raise ParamError("human_gate_default", "human_gate_default is true or false")
    if d["default_autonomy"] not in AUTONOMY:
        raise ParamError("default_autonomy", "default_autonomy: one of " + ", ".join(AUTONOMY))
    hosts = d["known_hosts_extra"]
    if not isinstance(hosts, (list, tuple)) or len(hosts) > MAX_HOSTS:
        raise ParamError("known_hosts_extra", f"known_hosts_extra: a list of at most {MAX_HOSTS} host names")
    hosts = tuple(dict.fromkeys(clean_host(h) for h in hosts))
    tc = d["own_toolchain"]
    if not isinstance(tc, (list, tuple, set, frozenset)) or any(t not in TOOLCHAIN for t in tc):
        raise ParamError("own_toolchain", "own_toolchain: entries of the shipped catalogue only")
    return Params(bool(d["relaxed"]), hosts, frozenset(tc), str(d["default_autonomy"]), bool(d["human_gate_default"]))


def from_meta(meta: Optional[Mapping[str, Any]]) -> Params:
    """The params of a session (`meta.classic_params`, set by brain-assist); invalid or missing = the shipped defaults."""
    raw = (meta or {}).get("classic_params")
    if not isinstance(raw, Mapping):
        return DEFAULTS
    try:
        return validate(raw)
    except ParamError:
        return DEFAULTS


# The params the code being decided runs under (set by the runner for the length of one decision; the default outside).
_CURRENT: "contextvars.ContextVar[Params]" = contextvars.ContextVar("classic_params", default=DEFAULTS)


def current() -> Params:
    return _CURRENT.get()


def use(p: Params):
    """Token for `restore`: the runner decides one call under the session's params."""
    return _CURRENT.set(p)


def restore(token) -> None:
    _CURRENT.reset(token)


def _rx(rx) -> Dict[str, str]:
    """A compiled pattern as the CLI's JS port reads it: the source without a leading inline flag, and the flags."""
    src = rx.pattern
    flags = "i" if rx.flags & 2 else ""            # re.IGNORECASE
    if src.startswith("(?i)"):
        src, flags = src[4:], "i"
    return {"source": src, "flags": flags}


def shipped() -> Dict[str, Any]:
    """The JSON of `apps/eri-cli/core/policy/classic.json`: what the CLI's port reads (and a test keeps equal)."""
    from . import asklist, autorules
    return {
        "defaults": DEFAULTS.as_dict(),
        "autonomy": list(AUTONOMY), "max_hosts": MAX_HOSTS, "toolchain": dict(TOOLCHAIN),
        "guard_armed_by": list(GUARD_ARMED_BY), "guard_not_armed_by": list(GUARD_NOT_ARMED_BY), "hard_denies": list(HARD_DENIES),
        "known_hosts": {"registries": list(asklist.REGISTRIES), "forges": list(asklist.FORGES)},
        "classic_free": sorted(asklist.CLASSIC_FREE), "relaxed_categories": sorted(asklist.RELAXED),
        "net_read": {"programs": list(asklist._NET_PROGRAMS), "not_plain": _rx(asklist._NET_NOT_PLAIN),
                     "redirect": _rx(asklist.REDIRECT_RX), "url": _rx(asklist.URL_RX), "scp": _rx(asklist.SCP_RX)},
        "forge_read": _rx(asklist._GH_READ), "forge_read_chain": r"[;&|`$<>(){}\\]",
        "code_context_tools": sorted(autorules.CODE_CONTEXT_TOOLS),
    }
