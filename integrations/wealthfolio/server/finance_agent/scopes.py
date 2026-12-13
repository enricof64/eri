# SPDX-License-Identifier: AGPL-3.0-only
"""Who may see which bank account (cash-flow tools over raw_transactions).

The bank feed (n8n + Enable Banking → Postgres `raw_transactions`) is ONE
table for the whole household: nothing in it says whose a row is. The mapping
person → accounts is therefore OPERATOR configuration, never something a
person sets for themselves (a connector field would let anybody grant
themselves somebody else's account). File `FINANCE_SCOPES_FILE` (JSON), or the
same JSON inline in `FINANCE_SCOPES`:

    {
      "conti": {
        "<wealthfolio_account_id>": {"nome": "Conto corrente", "tipo": "personale",
                                     "titolari": ["alice"]},
        "<wealthfolio_account_id>": {"nome": "Conto comune", "tipo": "cointestato",
                                     "titolari": ["alice", "bob"]}
      },
      "nomi_titolari": {"alice": ["ROSSI ALICE", "ALICE ROSSI"]}
    }

- Accounts are keyed by `wealthfolio_account_id`: it is the column that
  survives a bank re-link (Enable Banking hands out new account uids and new
  `bank_name` labels at every consent renewal; see the investigation in the PR).
- A person sees the accounts whose `titolari` include them; a joint account
  (`tipo: cointestato`) is listed for every holder. Nobody else sees anything:
  without a file, or for a person not in it, every cash-flow tool answers
  "no account enabled" (fail closed).
- `nomi_titolari` (optional): how the bank writes the holders' names, used to
  spot transfers between one's own accounts ("VIR ... /DE ROSSI ALICE").
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

TIPI = ("personale", "cointestato")


@dataclass(frozen=True)
class Conto:
    id: str
    nome: str
    tipo: str = "personale"
    titolari: tuple = ()

    @property
    def cointestato(self) -> bool:
        return self.tipo == "cointestato" or len(self.titolari) > 1


@dataclass
class Scopes:
    conti: Dict[str, Conto] = field(default_factory=dict)
    nomi: Dict[str, List[str]] = field(default_factory=dict)

    def per(self, user: str) -> List[Conto]:
        u = (user or "").strip().lower()
        return [c for c in self.conti.values() if u and u in c.titolari]

    def nomi_di(self, user: str) -> List[str]:
        return [n.upper() for n in self.nomi.get((user or "").lower(), []) if n]


def parse(doc: Any) -> Scopes:
    out = Scopes()
    if not isinstance(doc, dict):
        return out
    for cid, c in (doc.get("conti") or {}).items():
        if not isinstance(c, dict) or not str(cid).strip():
            continue
        tit = tuple(sorted({str(t).strip().lower() for t in c.get("titolari") or [] if str(t).strip()}))
        tipo = str(c.get("tipo") or "").strip().lower()
        if tipo not in TIPI:
            tipo = "cointestato" if len(tit) > 1 else "personale"
        out.conti[str(cid).strip()] = Conto(str(cid).strip(), str(c.get("nome") or cid)[:60], tipo, tit)
    for u, names in (doc.get("nomi_titolari") or {}).items():
        if isinstance(names, list):
            out.nomi[str(u).lower()] = [str(n) for n in names if str(n).strip()]
    return out


# SPEC §904: the accounts of the native store (who may see which), refreshed on every request by the view routes.
EXTRA: Dict[str, Conto] = {}


def load(env: Optional[Dict[str, str]] = None) -> Scopes:
    sc = _load_file(env)
    for cid, c in EXTRA.items():
        sc.conti.setdefault(cid, c)
    return sc


def _load_file(env: Optional[Dict[str, str]] = None) -> Scopes:
    env = os.environ if env is None else env
    raw = (env.get("FINANCE_SCOPES") or "").strip()
    path = (env.get("FINANCE_SCOPES_FILE") or "").strip()
    if not raw and path:
        try:
            with open(path, encoding="utf-8") as fh:
                raw = fh.read()
        except OSError:
            raw = ""
    try:
        return parse(json.loads(raw)) if raw else Scopes()
    except ValueError:
        return Scopes()
