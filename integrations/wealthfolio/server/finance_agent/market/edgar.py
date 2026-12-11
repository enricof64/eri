# SPDX-License-Identifier: AGPL-3.0-only
"""SEC EDGAR (US filings). Keyless but the SEC REQUIRES a User-Agent that
identifies the operator with a contact address: FINANCE_SEC_USER_AGENT, e.g.
`Example Org admin@example.org`. Without it the provider is «not configured»
(the SEC blocks generic agents: verified 2026-12-11, www.sec.gov answered 403
«Request Rate Threshold Exceeded» to an anonymous agent, data.sec.gov 200)."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Tuple

from . import core

PROVIDER = "SEC EDGAR"
TICKERS = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik}.json"


def _ua() -> Dict[str, str]:
    ua = core.env_secret("FINANCE_SEC_USER_AGENT")
    if not ua or "@" not in ua:
        raise core.NotConfigured("SEC EDGAR", "FINANCE_SEC_USER_AGENT (name + contact email, required by the SEC)")
    return {"User-Agent": ua}


async def cik_for(ticker: str) -> Tuple[str, str, core.Provenance]:
    text, prov = await core.http().fetch("edgar", TICKERS, ttl=core.TTL_PROFILE, secret_headers=_ua())
    t = ticker.upper()
    for row in (json.loads(text) or {}).values():
        if str(row.get("ticker", "")).upper() == t:
            return str(row["cik_str"]).zfill(10), row.get("title") or "", prov
    raise core.NotFound(f"SEC EDGAR: no US issuer with ticker {ticker!r}")


async def filings(ticker: str, forms: Tuple[str, ...] = ("10-K", "10-Q", "8-K"), limit: int = 8
                  ) -> Tuple[Dict[str, Any], core.Provenance]:
    if not core.SYMBOL_RE.match(ticker):
        raise core.MarketError(f"invalid ticker {ticker!r}")
    cik, title, _ = await cik_for(ticker)
    text, prov = await core.http().fetch("edgar", SUBMISSIONS.format(cik=cik), ttl=core.TTL_CALENDAR, secret_headers=_ua())
    doc = json.loads(text)
    rec = (doc.get("filings") or {}).get("recent") or {}
    rows: List[Dict[str, Any]] = []
    for i, form in enumerate(rec.get("form") or []):
        if forms and form not in forms:
            continue
        acc = (rec.get("accessionNumber") or [""])[i]
        doc_name = (rec.get("primaryDocument") or [""])[i]
        rows.append({"form": form, "filed": (rec.get("filingDate") or [""])[i],
                     "period": (rec.get("reportDate") or [""])[i],
                     "url": f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{doc_name}"})
        if len(rows) >= limit:
            break
    prov.provider = PROVIDER
    prov.asof = rows[0]["filed"] if rows else ""
    prov.kind = "eod"
    return {"name": doc.get("name") or title, "cik": cik, "sic": doc.get("sicDescription") or "", "filings": rows}, prov
