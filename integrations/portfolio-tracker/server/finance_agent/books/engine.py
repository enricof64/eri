# SPDX-License-Identifier: MPL-2.0
"""The numeric core behind a protocol (docs/dev/eri-finance-settings.md section 3.3).

`eri-finance-match` (Rust) will own classification rules, reconciliation, subscription detection and joint attribution. It is not published yet,
so this module defines the client the books need and adapts to its JSON contract when `docs/dev/eri-finance-match.md` lands: ONLY this file
changes. Three implementations of one protocol:

* `PythonEngine`: the existing, tested Python (`plan/rules.py`): always available, the reference;
* `RustHttpEngine`: the Rust engine over localhost HTTP (`FINANCE_MATCH_URL`), JSON in and out, a `contract` version in both directions,
  a short timeout; an unreachable or malformed answer is `EngineUnavailable`;
* `FallbackEngine`: Rust first, Python when Rust is configured but unavailable. The answer says which one ran (`engine`) and, when it fell
  back, why (`note`): never silent, never an error for the person.

The JSON here is a DRAFT contract (`eri.finance.match.classify/v1-draft`) written from the description of the crate; the parity test feeds the
same invented movements to both engines and is skipped until a Rust binary is configured. Nothing in a request is logged."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Protocol, Sequence, Tuple

from ..plan import rules as R
from ..plan.types import PlanTx

CLASSIFY_CONTRACT = "eri.finance.match.classify/v1-draft"
log = logging.getLogger("finance-agent.books.engine")


class EngineUnavailable(Exception):
    """The configured engine did not answer, or answered something that is not the contract. Safe sentence only."""


@dataclass(frozen=True)
class Classified:
    tx_id: str
    category: str                  # the resolved category, '' when nothing decides it
    source: str                    # own | transfer | person_rule | learned_rule | accepted_llm | profile | none
    rule_id: int = 0               # the APPLY rule that decided it
    ask_rule_id: int = 0           # an `ask` rule that would have matched first (proposes, never applies)
    ask_category: str = ""


@dataclass(frozen=True)
class Answer:
    items: List[Classified]
    engine: str                    # python | rust
    note: str = ""                 # why the answer did not come from the configured engine


class MatchEngine(Protocol):
    name: str

    async def classify(self, txs: Sequence[PlanTx], rules: Sequence[R.Rule], own: Mapping[str, str], linked: Sequence[str]) -> List[Classified]: ...


class PythonEngine:
    name = "python"

    async def classify(self, txs, rules, own, linked) -> List[Classified]:
        out: List[Classified] = []
        live = set(linked)
        for t in txs:
            res = R.categorise(t, rules, own, live)
            ask = R.ask_match(t, rules) if res.source not in ("own", "transfer") else None
            out.append(Classified(t.id, "" if res.source == "none" else res.category, res.source, res.rule_id,
                                  ask.id if ask is not None and not res.rule_id else 0, ask.category if ask is not None and not res.rule_id else ""))
        return out


def _payload(txs, rules, own, linked) -> Dict[str, Any]:
    return {"contract": CLASSIFY_CONTRACT,
            "rules": [{"id": r.id, "category": r.category, "conditions": r.conditions, "priority": r.priority, "origin": r.origin, "mode": r.mode,
                       "enabled": r.enabled} for r in rules],
            "own": dict(own), "linked": list(linked),
            "transactions": [{"id": t.id, "day": t.day.isoformat(), "cents": t.cents, "account": t.account, "desc": t.desc, "merchant": t.merchant,
                              "direction": "in" if t.cents > 0 else "out"} for t in txs]}


def parse_answer(doc: Any, want_ids: Sequence[str]) -> List[Classified]:
    """Strict: the contract version, one result per movement asked, known fields only. Anything else is `EngineUnavailable`."""
    if not isinstance(doc, dict) or doc.get("contract") != CLASSIFY_CONTRACT or not isinstance(doc.get("results"), list):
        raise EngineUnavailable("the engine answered something that is not the contract")
    out: List[Classified] = []
    for r in doc["results"]:
        if not isinstance(r, dict) or set(r) - {"id", "category", "source", "rule_id", "ask_rule_id", "ask_category"}:
            raise EngineUnavailable("the engine answered a result the contract does not know")
        try:
            out.append(Classified(str(r["id"]), str(r.get("category") or ""), str(r.get("source") or "none"), int(r.get("rule_id") or 0),
                                  int(r.get("ask_rule_id") or 0), str(r.get("ask_category") or "")))
        except (KeyError, TypeError, ValueError):
            raise EngineUnavailable("the engine answered a result the contract does not know") from None
    if sorted(c.tx_id for c in out) != sorted(want_ids):
        raise EngineUnavailable("the engine did not answer for exactly the movements asked")
    return out


class RustHttpEngine:
    name = "rust"

    def __init__(self, url: str, timeout: float = 5.0, transport: Any = None):
        self.url, self.timeout, self._transport = url.rstrip("/"), timeout, transport

    async def classify(self, txs, rules, own, linked) -> List[Classified]:
        import httpx
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self._transport) as c:
                r = await c.post(self.url + "/v1/classify", json=_payload(txs, rules, own, linked))
            if r.status_code != 200:
                raise EngineUnavailable(f"the engine answered {r.status_code}")
            doc = r.json()
        except EngineUnavailable:
            raise
        except Exception as e:  # noqa: BLE001 - never echo the URL or the body
            raise EngineUnavailable(f"the engine is not reachable ({type(e).__name__})") from None
        return parse_answer(doc, [t.id for t in txs])


class FallbackEngine:
    """Rust when it is configured and answers, else Python, saying so."""

    def __init__(self, primary: Optional[MatchEngine] = None, fallback: Optional[MatchEngine] = None):
        self.primary, self.fallback = primary, fallback or PythonEngine()
        self.name = primary.name if primary is not None else self.fallback.name

    async def classify(self, txs, rules, own, linked) -> Answer:  # type: ignore[override]
        if self.primary is not None:
            try:
                return Answer(await self.primary.classify(txs, rules, own, linked), self.primary.name)
            except EngineUnavailable as e:
                log.warning("match engine unavailable: %s", str(e)[:80])
                return Answer(await self.fallback.classify(txs, rules, own, linked), self.fallback.name, f"{self.primary.name} engine unavailable: {str(e)[:100]}")
        return Answer(await self.fallback.classify(txs, rules, own, linked), self.fallback.name)

    def describe(self) -> Dict[str, Any]:
        return {"configured": self.primary.name if self.primary is not None else "python", "fallback": self.fallback.name}


def select(env: Optional[Mapping[str, str]] = None, transport: Any = None) -> FallbackEngine:
    """`FINANCE_MATCH_URL` (a localhost URL) selects the Rust engine; empty means Python. A non-local URL is refused (the movements stay on this host)."""
    e = os.environ if env is None else env
    url = (e.get("FINANCE_MATCH_URL") or "").strip()
    if not url:
        return FallbackEngine()
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or "").lower()
    if host not in ("127.0.0.1", "localhost", "::1") and not host.endswith(".internal") and "." in host:
        log.warning("FINANCE_MATCH_URL is not a local address: ignored")
        return FallbackEngine()
    return FallbackEngine(RustHttpEngine(url, transport=transport))
