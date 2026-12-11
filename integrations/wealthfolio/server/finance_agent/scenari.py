# SPDX-License-Identifier: AGPL-3.0-only
"""What-if arithmetic with EXPLICIT assumptions (no market data here: the
agent supplies returns/inflation and says so)."""
from __future__ import annotations

from typing import Dict, List, Optional


def pac(capitale: float, mensile: float, anni: int, rendimento: float, costi: float = 0.0,
        inflazione: float = 0.0, crescita_versamento: float = 0.0) -> List[Dict[str, float]]:
    """Monthly DCA. `rendimento`, `costi` (TER etc.), `inflazione`,
    `crescita_versamento` are ANNUAL fractions. Returns one row per year:
    versato, valore nominale, valore reale (today's money), of which gains."""
    r_m = (1 + rendimento - costi) ** (1 / 12) - 1
    v, versato, rata = capitale, capitale, mensile
    rows = []
    for y in range(1, anni + 1):
        for _ in range(12):
            v = v * (1 + r_m) + rata
            versato += rata
        reale = v / ((1 + inflazione) ** y)
        rows.append({"anno": y, "versato": versato, "valore": v, "reale": reale, "guadagno": v - versato,
                     "rata": rata})
        rata *= 1 + crescita_versamento
    return rows


def fire(patrimonio: float, risparmio_annuo: float, spesa_annua: float, rendimento_reale: float,
         prelievo: float = 0.035, max_anni: int = 60) -> Dict[str, Optional[float]]:
    """Years to financial independence: invested capital ≥ spesa / prelievo.
    Everything in today's money (`rendimento_reale` = net of inflation)."""
    target = spesa_annua / prelievo if prelievo > 0 else float("inf")
    v, anni = patrimonio, 0
    path = [v]
    while v < target and anni < max_anni:
        v = v * (1 + rendimento_reale) + risparmio_annuo
        anni += 1
        path.append(v)
    return {"obiettivo": target, "anni": anni if v >= target else None, "valore_finale": v,
            "path": path}


def ribilancia(attuale: Dict[str, float], target: Dict[str, float], nuovo: float = 0.0,
               solo_acquisti: bool = False) -> List[Dict[str, float]]:
    """Trades to reach `target` weights (fractions, normalised) from
    `attuale` values, adding `nuovo` cash. solo_acquisti: no sales, the new
    money goes where it is most under target (cash-flow rebalancing)."""
    tot_w = sum(v for v in target.values() if v > 0) or 1.0
    tw = {k: max(0.0, v) / tot_w for k, v in target.items()}
    keys = list(dict.fromkeys(list(attuale) + list(tw)))
    total = sum(attuale.values()) + nuovo
    want = {k: total * tw.get(k, 0.0) for k in keys}
    delta = {k: want[k] - attuale.get(k, 0.0) for k in keys}
    if solo_acquisti:
        gaps = {k: max(0.0, d) for k, d in delta.items()}
        g = sum(gaps.values())
        delta = {k: (nuovo * gaps[k] / g if g else nuovo * tw.get(k, 0.0)) for k in keys}
    out = []
    for k in keys:
        after = attuale.get(k, 0.0) + delta[k]
        new_total = sum(attuale.values()) + sum(delta.values()) or 1.0
        out.append({"classe": k, "attuale": attuale.get(k, 0.0),
                    "peso_attuale": attuale.get(k, 0.0) / (sum(attuale.values()) or 1.0),
                    "target": tw.get(k, 0.0), "operazione": delta[k], "dopo": after,
                    "peso_dopo": after / new_total})
    return out


def costi_ribilanciamento(rows: List[Dict[str, float]], commissione_pct: float = 0.0, commissione_fissa: float = 0.0,
                          quota_plusvalenza_pct: float = 0.0, aliquota_pct: float = 0.0) -> Dict[str, float]:
    """Fees and tax drag of the trades in `rows` (output of ribilancia). Trades
    under 1 currency unit are ignored. Tax only on SELLS: sold amount x share
    that is gain x rate. All inputs are explicit assumptions of the caller."""
    trades = [r["operazione"] for r in rows if abs(r["operazione"]) >= 1.0]
    moved = sum(abs(t) for t in trades)
    fees = sum(abs(t) * commissione_pct / 100.0 + commissione_fissa for t in trades)
    tax = sum(-t * quota_plusvalenza_pct / 100.0 * aliquota_pct / 100.0 for t in trades if t < 0)
    return {"operazioni": len(trades), "movimentato": moved, "commissioni": fees, "imposte": tax,
            "totale": fees + tax, "pct_movimentato": (fees + tax) / moved if moved else 0.0}
