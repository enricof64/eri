# SPDX-License-Identifier: AGPL-3.0-only
"""justETF public ETF profile page (HTML), by ISIN. Keyless; no API exists.

FRAGILE BY NATURE: this reads the public page's `data-testid` attributes
(verified live 2026-12-11 on a major world ETF). If justETF changes its markup
the parser returns fewer fields (or none) and says so; it never invents. Be
polite: one page per ISIN, cached 7 days, 2 s between requests. Check justETF's
terms of use before enabling it on a public installation: set
FINANCE_JUSTETF=0 to switch it off.
"""
from __future__ import annotations

import html
import os
import re
from typing import Any, Dict, List, Tuple

from . import core

URL = "https://www.justetf.com/en/etf-profile.html"
PROVIDER = "justETF (public page)"


def _txt(s: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())


def _val(page: str, testid: str) -> str:
    m = re.search(r'data-testid="' + re.escape(testid) + r'"[^>]*>(.*?)</', page, re.S)
    return _txt(m.group(1)) if m else ""


def _rows(page: str, group: str) -> List[Tuple[str, float, str]]:
    """(name, weight %, link) for a table whose rows are `etf-holdings_<group>_row`."""
    out: List[Tuple[str, float, str]] = []
    for row in re.findall(r'<tr data-testid="etf-holdings_' + group + r'_row">(.*?)</tr>', page, re.S):
        name = _val(row, "tl_etf-holdings_" + group + "_link_name") or _val(row, "tl_etf-holdings_" + group + "_value_name")
        w = re.search(r'tl_etf-holdings_' + group + r'_value_percentage"[^>]*>\s*([\d.,]+)\s*%', row)
        link = re.search(r'/stock-profiles/([A-Z0-9]{12})', row)
        if name and w:
            out.append((name, float(w.group(1).replace(",", "")), link.group(1) if link else ""))
    return out


def _pct(s: str) -> float | None:
    m = re.search(r"([\d.]+)\s*%", s)
    return float(m.group(1)) if m else None


def parse(page: str) -> Dict[str, Any]:
    """Pure function on the HTML: tested on a recorded fixture."""
    d: Dict[str, Any] = {
        "name": _txt(re.search(r"<h1[^>]*>(.*?)</h1>", page, re.S).group(1)) if re.search(r"<h1[^>]*>(.*?)</h1>", page, re.S) else "",
        "ter_pct": _pct(_val(page, "tl_etf-basics_value_ter")),
        "distribution": _val(page, "tl_etf-basics_value_distribution-policy"),
        "replication": _val(page, "tl_etf-basics_value_replication"),
        "replication_method": _val(page, "tl_etf-basics_value_replication-method"),
        "domicile": _val(page, "tl_etf-basics_value_domicile-country"),
        "fund_currency": _val(page, "tl_etf-basics_value_fund-currency"),
        "currency_hedged": _val(page, "tl_etf-basics_value_currency-hedge"),
        "index": _val(page, "tl_etf-basics_value_index-name"),
        "inception": _val(page, "tl_etf-basics_value_launch-date"),
        "provider": _val(page, "tl_etf-basics_value_fund-provider"),
        "legal_structure": _val(page, "tl_etf-basics_value_legal-structure"),
    }
    fs = re.search(r'etf-basics_row_fund-size.*?<div>\s*(.*?)\s*<span', page, re.S)
    d["fund_size"] = _txt(fs.group(1)) if fs else ""
    d["top_holdings"] = [{"name": n, "weight_pct": w, "isin": i} for n, w, i in _rows(page, "top-holdings")]
    d["top10_weight_pct"] = _pct(_val(page, "tl_etf-holdings_top-holdings_weight"))
    cnt = re.search(r"out of\s*([\d,]+)", _val(page, "tl_etf-holdings_top-holdings_count"))
    d["n_holdings"] = int(cnt.group(1).replace(",", "")) if cnt else None
    d["countries"] = [{"name": n, "weight_pct": w} for n, w, _ in _rows(page, "countries")]
    d["sectors"] = [{"name": n, "weight_pct": w} for n, w, _ in _rows(page, "sectors")]
    d["holdings_as_of"] = _val(page, "tl_etf-holdings_reference-date")
    return {k: v for k, v in d.items() if v not in ("", None, [])}


async def profile(isin: str) -> Tuple[Dict[str, Any], core.Provenance]:
    if os.environ.get("FINANCE_JUSTETF", "1").strip().lower() in ("0", "false", "no", "off"):
        raise core.NotConfigured("justETF", "FINANCE_JUSTETF=1 (disabled by the operator)")
    isin = (isin or "").strip().upper()
    if not core.isin_ok(isin):
        raise core.MarketError(f"invalid ISIN {isin!r} (format or check digit)")
    text, prov = await core.http().fetch("justetf", URL, params={"isin": isin}, ttl=core.TTL_PROFILE)
    d = parse(text)
    if not d.get("ter_pct") and not d.get("distribution") and not d.get("top_holdings"):
        raise core.NotFound(f"justETF: {isin} is not an ETF listed there, or the page layout changed")
    prov.provider = PROVIDER
    prov.asof = d.get("holdings_as_of", "")
    prov.kind = "static"
    prov.note = "scraped public page: verify TER in the KID"
    return d, prov
