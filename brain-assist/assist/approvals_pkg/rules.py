# SPDX-License-Identifier: MPL-2.0
"""Approval rules: limits and TTLs, the approvable verbs and their validation, the HMAC key shared with
the broker, who may approve (`can_approve`, `is_approver_token`) and the broker signature."""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import stat
import time
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from ..lazy_facade import lazy_module

_ap = lazy_module("assist.approvals")  # facade, read at call time: tests patch seams there (see lazy_facade.py)
from ..auth import Principal


log = logging.getLogger("brain-assist.approvals")

DEFAULT_KEY_FILE = "/config/ops/approval.key"
# Life of the request (the phone). It used to be 120 s (max 600): a two-step
# confirm whose token lasted 10 minutes expired before the person saw the
# notification, and every expiry restarted the chat (2026-10-24).
TTL_S = 900.0
TTL_MAX_S = 3600.0
# A two-step confirm expires this long before its preview token does.
TOKEN_MARGIN_S = 30.0
BROKER_TTL_S = 60             # life of the signature for the broker (broker max: 300)
MAX_PENDING = 3               # pending requests per owner
# NEW requests per owner in a window (denied or expired ones too): a model that
# asks in a loop after every "Deny" must not flood the phone.
MAX_PER_WINDOW = 6
WINDOW_S = 600.0
# SPEC §171: a request the person APPROVED within FAST_APPROVAL_S (they were
# looking at it, e.g. the open ERI Code screen) does not count toward
# MAX_PER_WINDOW — spam is what goes unanswered or denied, not what the person
# keeps approving. Every request still counts toward HARD_MAX_PER_WINDOW.
FAST_APPROVAL_S = 60.0
HARD_MAX_PER_WINDOW = 20
MAX_BAD_NONCE = 3             # wrong nonces before the request is cancelled
STATUSES = ("pending", "approved", "executed", "failed", "denied", "expired", "cancelled")
ID_RX = re.compile(r"^[0-9a-f]{32}$")
NONCE_RX = re.compile(r"^[0-9a-f]{32}$")

# Allow-lists COPIED from the broker (the host's `hermes-ops`). They belong to the installation, so they come from
# the environment and are EMPTY by default (V2-M5): without them `azione_server` offers no container and no model
# (only a compose project, which the broker checks by name). The broker stays the authority and revalidates
# everything after the signature; these only avoid sending the phone a request the broker would refuse anyway.
#   OPS_RESTARTABLE: containers that may be restarted; OPS_MODELS: llama-swap models that may be (un)loaded.
# The RAG container has the installation's name (OPS_RAG_CONTAINER, default eri-rag-api): it is no longer added by
# itself, name it in OPS_RESTARTABLE.
RAG_CONTAINER = (os.getenv("OPS_RAG_CONTAINER") or "eri-rag-api").strip()


def _env_list(name: str) -> Tuple[str, ...]:
    return tuple(dict.fromkeys(x.strip() for x in os.getenv(name, "").split(",") if x.strip()))


RESTARTABLE = _env_list("OPS_RESTARTABLE")
MODELS = _env_list("OPS_MODELS")
PROJECT_RX = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,63}$")   # never an option


@dataclass(frozen=True)
class Approvable:
    arg: str
    choices: Tuple[str, ...]
    phrase: str           # "ERI asks: <phrase> <arg>?" (shown to the person, Italian)
    done: str             # "Done: <done> <arg>" (shown to the person, Italian)
    timeout_s: float      # longest wait for the execution on the broker
    free: bool = False    # the argument is a free name (compose project), not one of `choices`


# ONLY broker level 1, one allow-listed argument. No pi-session (root by
# delegation), llama-test, prune-images, compose-down, confirm: the same
# APPROVABILI list as the broker patch.
VERBS: Dict[str, Approvable] = {
    "restart": Approvable("container", RESTARTABLE, "riavviare", "riavviato", 90.0),
    "model-load": Approvable("modello", MODELS, "caricare il modello", "caricato il modello", 200.0),
    "model-unload": Approvable("modello", MODELS, "scaricare il modello", "scaricato il modello", 80.0),
    "compose-up": Approvable("progetto", (), "avviare il progetto compose", "avviato il progetto", 320.0, free=True),
}


class ApprovalArgError(ValueError):
    pass


def validate(verb: str, arg: str) -> Tuple[str, str]:
    verb = (verb or "").strip()
    arg = (arg or "").strip()
    spec = VERBS.get(verb)
    if spec is None:
        raise ApprovalArgError("verbo non ammesso. Verbi: " + ", ".join(VERBS))
    if not arg:
        hint = f" ({', '.join(spec.choices)})" if spec.choices else ""
        raise ApprovalArgError(f"'{verb}' vuole l'argomento {spec.arg}{hint}.")
    if spec.choices:
        if arg not in spec.choices:
            raise ApprovalArgError(f"{spec.arg} non ammesso. Ammessi: {', '.join(spec.choices)}.")
    elif not spec.free:
        raise ApprovalArgError(f"nessun {spec.arg} configurato su questo server (liste OPS_*).")
    elif not PROJECT_RX.match(arg) or arg in (".", ".."):
        raise ApprovalArgError(f"nome di {spec.arg} non valido (usa stato_server compose-list).")
    return verb, arg


def describe(verb: str, arg: str) -> str:
    spec = VERBS.get(verb)
    return f"{spec.phrase} {arg}" if spec else f"{verb} {arg}"


# ── configuration ──────────────────────────────────────────────────────────

def _csv(name: str) -> Tuple[str, ...]:
    return tuple(x.strip().lower() for x in os.getenv(name, "").split(",") if x.strip())


def ttl_s() -> float:
    try:
        return max(30.0, min(float(os.getenv("OPS_APPROVAL_TTL_S", TTL_S)), TTL_MAX_S))
    except ValueError:
        return TTL_S


def key_file() -> str:
    return os.getenv("OPS_APPROVAL_KEY_FILE", "").strip() or DEFAULT_KEY_FILE


def load_key() -> Optional[bytes]:
    """The HMAC key shared with the broker, or None (fail-closed).

    Same rules as the broker: a real file (not a link), not readable by
    group/others, hexadecimal, at least 32 bytes."""
    path = key_file()
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_mode & 0o077:
        log.error("chiave delle approvazioni rifiutata: deve essere un file 600 (non un collegamento)")
        return None
    try:
        with open(path, "rb") as f:
            key = bytes.fromhex(f.read().decode("ascii").strip())
    except (OSError, ValueError, UnicodeDecodeError):
        log.error("chiave delle approvazioni illeggibile")
        return None
    return key if len(key) >= 32 else None


def approver_tokens() -> Tuple[str, ...]:
    """OPS_APPROVER_TOKENS ∪ the phones chosen from the dashboard (ops_devices.py)."""
    from .. import ops_devices
    return ops_devices.names("approve")


def configured() -> bool:
    """Without a key or without approver tokens the feature does not exist: the
    tool does not register and the endpoint answers 503."""
    return bool(approver_tokens()) and load_key() is not None


def web_approver(p: Optional[Principal]) -> bool:
    """The owner's web chat with a REAL login (SPEC §26.3): the principal
    `web:<owner>` with identity_source `oidc` (the dashboard's OIDC door,
    e-mail verified by oauth2-proxy). NEVER the break-glass `lan` path
    (port 8769, no login): its token is `lan:<owner>` and its source is
    `lan`; even a `web:` name without source `oidc` is refused (fail-closed).
    """
    if p is None or p.unrestricted:
        return False
    if p.token_name != f"web:{p.user_id}":
        return False
    if getattr(p, "identity_source", "") != "oidc":
        return False
    from .. import authz
    return authz.is_owner(p, "OPS_OWNERS")


# ERI Finance cards (`finance_write`, `finance_source_switch`, `finance_portfolio_switch`: link, adopt, remove, import, writes) are
# decided ONLY on the phone app, with the unlock / biometric the app asks for. Never from the web login or a dashboard.
PHONE_ONLY_PREFIX = "finance_"


def phone_only_kind(kind: Optional[str]) -> bool:
    return str(kind or "").startswith(PHONE_ONLY_PREFIX)


def phone_approver(p: Optional[Principal]) -> bool:
    """An app client allowed to approve: the person's own token (names in OPS_APPROVER_TOKENS or a phone registered as approver),
    never `all`, never the web login, whatever else that principal may be."""
    return is_approver_token(p) and not web_approver(p)


def can_approve(p: Optional[Principal]) -> bool:
    """Only the owner's app token (names in OPS_APPROVER_TOKENS) or the owner's
    web chat with a real login (`web_approver`, SPEC §26.3). Never an `all`
    token, never an unlisted name: even the owner's token used by another
    agent (Hermes, Open WebUI) does NOT approve."""
    if p is None or p.unrestricted:
        return False
    if web_approver(p):
        return True
    if not is_approver_token(p):
        return False
    from .. import authz
    return authz.is_owner(p, "OPS_OWNERS")


# ── signature for the broker ────────────────────────────────────────────────

def sign(key: bytes, aid: str, verb: str, arg: str, exp: int) -> str:
    """Same message as the broker patch (docs/examples/ops-broker/hermes-ops-approvazione.patch)."""
    msg = f"v1|brain-assist|{aid}|{verb}|{arg}|{exp}".encode()
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def broker_command(key: bytes, aid: str, verb: str, arg: str, now: Optional[float] = None) -> str:
    exp = int(now if now is not None else time.time()) + BROKER_TTL_S
    return f"approvato {aid} {exp} {sign(key, aid, verb, arg, exp)} {verb} {arg}"


# ── who may decide (ONLY through the app's endpoint) ────────────────────────

def available() -> bool:
    """Approvals can be decided at all: approver tokens set, and either the
    server actions are configured or another kind registered an executor."""
    return bool(approver_tokens()) and (load_key() is not None or bool(_ap.EXECUTORS))


def is_approver_token(p: Optional[Principal]) -> bool:
    """The app token of a person (names in OPS_APPROVER_TOKENS), never `all`.
    Enough for the approvals of the OTHER kinds, which belong to whoever
    asked; server actions also need `can_approve` (OPS_OWNERS)."""
    from .. import ops_devices
    return p is not None and not p.unrestricted and ops_devices.has(p, "approve")
