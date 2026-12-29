# SPDX-License-Identifier: MPL-2.0
"""Native twins of the legacy finance tool operations (the ones that read the external wrapper).

With the wrapper source off (`wfswitch`) the operations below answer from ERI's own ledger through the same view contract the
app uses (`ViewAdapter`): same Italian text layout (headline + table), different source. Operations with no native twin are
declared obsolete in `OBSOLETE`, each with the reason and the tool that replaces it; the tool server answers those with a
410 that carries that text, so an agent that still calls one is told what to use instead.

Pure functions over contract objects: no I/O of their own, so they are tested with a fake adapter.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .. import fmt
from ..view.adapters import AdapterError, ViewAdapter
from ..view.contract import AccountSummary

# operation_id -> (reason, replacement). The replacement names real tools of the assistant.
OBSOLETE: Dict[str, Tuple[str, str]] = {
    "registra_operazione": ("writes went to the wrapper's ledger", "finance_activity_create (confirmed on the phone)"),
    "modifica_operazione": ("edits went to the wrapper's ledger; ERI never edits a booked row in place",
                            "finance_activity_supersede (a correcting row, the old one stays in the history)"),
    "elimina_operazione": ("deletes went to the wrapper's ledger; ERI keeps the history append-only",
                           "finance_activity_supersede"),
    "riclassifica_trasferimento": ("transfer pairs lived in the wrapper's activities", "finance_transfer_write"),
    "cerca_trasferimenti_mancanti": ("it compared the wrapper's activities with the bank feed",
                                     "the transfer pairing preview of the native plan (finance_transfer_write)"),
    "cerca_uscita_collegata": ("it matched a wrapper deposit with a bank outflow",
                               "the transfer pairing preview of the native plan (finance_transfer_write)"),
    "aggiorna_prezzo_manuale": ("manual quotes were written into the wrapper", "finance_quote_set"),
    "imposta_fonte_prezzo": ("the quote provider of an asset was a wrapper setting",
                             "finance_instrument_map (listing and provider of an instrument)"),
    "controlla_cassa": ("it audited the wrapper's cash ledger for negative balances",
                        "conti (native balances) and the sync status of the bank links"),
    # market analytics that ran on the wrapper's holdings: not rebuilt on the native holdings yet
    "portfolio_stress": ("it stress-tested the wrapper's holdings", "posizioni (native) and price_history / quote per symbol"),
    "risk_metrics": ("it measured risk on the wrapper's holdings", "posizioni (native) and price_history per symbol"),
    "benchmark_comparison": ("it compared the wrapper's holdings with a benchmark", "rendimento (native) and price_history of the benchmark"),
    "dividend_calendar": ("it listed the dividends of the wrapper's holdings", "posizioni (native), then instrument_profile per symbol"),
    "earnings_calendar": ("it listed the earnings dates of the wrapper's holdings", "posizioni (native), then instrument_profile per symbol"),
    "news_for_holdings": ("it searched news for the wrapper's holdings", "posizioni (native), then news per symbol"),
}


def obsolete_text(op: str) -> str:
    reason, use = OBSOLETE[op]
    return f"Operation {op} is retired: {reason}. Use {use}."


def _f(x: Any) -> float:
    try:
        return float(x or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _match(accs: Iterable[AccountSummary], conto: str) -> Optional[AccountSummary]:
    """One account by id or by (part of) its name; None for empty; a 400-style error text for none/ambiguous."""
    conto = (conto or "").strip()
    if not conto:
        return None
    accs = list(accs)
    for a in accs:
        if a.id == conto:
            return a
    hits = [a for a in accs if conto.lower() in a.name.lower()]
    exact = [a for a in hits if a.name.lower() == conto.lower()]
    if len(exact) == 1 or len(hits) == 1:
        return (exact or hits)[0]
    raise AdapterError("conto non trovato o ambiguo; conti: " + ", ".join(a.name for a in accs))


async def patrimonio(ad: ViewAdapter, today: date) -> str:
    nw = await ad.net_worth("1M", today)
    assets = [c for c in nw.components if c.kind == "asset"]
    liabs = [c for c in nw.components if c.kind == "liability"]
    tot_a = sum(c.value for c in assets)
    tot_l = sum(abs(c.value) for c in liabs)
    by = {t.view: t.value for t in nw.totals}
    net = by.get("net", tot_a - tot_l)
    agg: Dict[str, float] = defaultdict(float)
    for c in assets:
        agg[c.label] += c.value
    rows = [[k, fmt.eur(v), fmt.pct(v / tot_a if tot_a else 0)] for k, v in sorted(agg.items(), key=lambda x: -x[1])]
    out = [f"Patrimonio netto al {nw.meta.as_of}: **{fmt.eur(net)}** (attività {fmt.eur(tot_a)}, passività {fmt.eur(tot_l)}).",
           fmt.table(["Categoria", "Valore", "% attività"], rows)]
    if liabs:
        out.append("Passività: " + "; ".join(f"{c.label} {fmt.eur(abs(c.value))}" for c in liabs))
    if nw.stale:
        worst = max(nw.stale, key=lambda s: s.days)
        out.append(f"⚠ {len(nw.stale)} conti o beni con valore vecchio (il peggiore: {worst.label}, {worst.days} giorni).")
    if nw.meta.warnings:
        out.append("Avvisi:\n- " + "\n- ".join(fmt.short(w, 220) for w in nw.meta.warnings[:6]))
    return "\n\n".join(out)


async def storico(ad: ViewAdapter, today: date, dal: date, al: date, passo: str) -> str:
    key = {"mese": lambda s: s[:7], "trimestre": lambda s: f"{s[:4]}-T{(int(s[5:7]) - 1) // 3 + 1}",
           "anno": lambda s: s[:4]}.get((passo or "mese").strip().lower())
    if key is None:
        raise AdapterError("passo: mese | trimestre | anno")
    nw = await ad.net_worth("ALL", today)
    hist = [h for h in nw.history if dal <= h.date <= al]
    if not hist:
        return "Nessuno storico del patrimonio in questo periodo."
    last: Dict[str, Any] = {}
    for h in sorted(hist, key=lambda h: h.date):
        last[key(h.date.isoformat())] = h
    rows, prev = [], None
    for k, h in last.items():
        rows.append([k, fmt.eur(h.net), fmt.eur(h.portfolio or 0.0), fmt.eur(h.assets - (h.portfolio or 0.0)),
                     fmt.eur(h.liabilities), fmt.eur(h.net_contribution) if h.net_contribution is not None else "—",
                     fmt.eur(h.net - prev, 0) if prev is not None else "—"])
        prev = h.net
    first, end = next(iter(last.values())), list(last.values())[-1]
    head = (f"Patrimonio netto {first.date} → {end.date}: {fmt.eur(first.net)} → {fmt.eur(end.net)} "
            f"({fmt.eur(end.net - first.net)}).")
    return head + "\n\n" + fmt.table(["Periodo", "Netto", "Portafoglio", "Altri beni", "Passività", "Contributi", "Δ"], rows)


async def conti(ad: ViewAdapter, today: date) -> str:
    acc = await ad.accounts(today)
    rows = []
    for a in sorted(acc.accounts, key=lambda a: (a.group, a.name)):
        rows.append([a.name, a.kind, a.wrapper, a.currency, fmt.eur(a.cash) if a.cash is not None else "—",
                     fmt.eur(a.invested) if a.invested is not None else "—", fmt.eur(a.value),
                     a.as_of.isoformat() if a.as_of else "—", "" if a.active else "inattivo"])
    tot = sum(a.value for a in acc.accounts if a.kind != "loan")
    warn = ("\n".join("ATTENZIONE: " + w for w in acc.meta.warnings[:4]) + "\n") if acc.meta.warnings else ""
    return warn + f"{len(acc.accounts)} conti; totale {fmt.eur(tot)}.\n\n" + fmt.table(
        ["Conto", "Tipo", "Contenitore", "Valuta", "Liquidità", "Investito", "Totale", "Dati al", ""], rows)


async def _investment(ad: ViewAdapter, today: date, conto: str) -> List[Any]:
    accs = (await ad.accounts(today)).accounts
    one = _match(accs, conto)
    targets = [one] if one else [a for a in accs if a.kind == "investment"]
    out = []
    for a in targets:
        try:
            out.append(await ad.investment_account(a.id, "ALL", today))
        except AdapterError:
            continue                                 # an account with no portfolio detail (a plain balance) has no positions
    return out


async def posizioni(ad: ViewAdapter, today: date, conto: str, limite: int) -> str:
    rows = []
    for inv in await _investment(ad, today, conto):
        for p in inv.positions:
            rows.append((inv.account.name, p))
    if not rows:
        return "Nessuna posizione aperta" + (f" in {conto}" if conto else "") + ". (Le posizioni si registrano con finance_activity_create.)"
    rows.sort(key=lambda r: -r[1].value)
    tot = sum(p.value for _, p in rows) or 1.0
    cost = sum(p.cost or 0.0 for _, p in rows)
    top = [p.value / tot for _, p in rows]
    hhi = sum(w * w for w in top)
    tbl = fmt.table(["Simbolo", "Nome", "Conto", "Valore", "Peso", "Costo", "P/L", "P/L %", "Valuta"],
                    [[p.symbol, fmt.short(p.name, 28), fmt.short(c, 16), fmt.eur(p.value), fmt.pct(p.value / tot),
                      fmt.eur(p.cost) if p.cost is not None else "—", fmt.eur(p.gain) if p.gain is not None else "—",
                      fmt.pct(p.gain_ratio, 1, True) if p.gain_ratio is not None else "—", p.currency or "EUR"]
                     for c, p in rows[:limite]])
    head = (f"{len(rows)} posizioni, valore {fmt.eur(tot)}, costo {fmt.eur(cost)}, P/L non realizzato {fmt.eur(tot - cost)} "
            f"({fmt.pct((tot / cost - 1) if cost else 0, 1, True)}).\n"
            f"Concentrazione: prima posizione {fmt.pct(top[0])}, prime 5 {fmt.pct(sum(top[:5]))}, HHI {fmt.num(hhi, 3)} "
            f"≈ {fmt.num(1 / hhi if hhi else 0, 1)} posizioni equivalenti.")
    return fmt.lines(head, "", tbl)


_DIMS = {"classi": "class", "strumenti": "type", "valute": "currency", "regioni": "region", "settori": "sector"}


async def allocazione(ad: ViewAdapter, today: date, dimensione: str) -> str:
    dim = (dimensione or "tutte").strip().lower()
    if dim == "contenitori":
        accs = (await ad.accounts(today)).accounts
        agg: Dict[str, float] = defaultdict(float)
        for a in accs:
            if a.kind != "loan":
                agg[a.wrapper or "—"] += a.value
        tot = sum(v for v in agg.values() if v > 0) or 1.0
        return "**Contenitori fiscali**\n" + fmt.table(["Contenitore", "Valore", "%"],
                                                      [[k, fmt.eur(v), fmt.pct(v / tot)] for k, v in sorted(agg.items(), key=lambda x: -x[1]) if v])
    if dim != "tutte" and dim not in _DIMS:
        raise AdapterError("dimensione: tutte|classi|strumenti|valute|regioni|settori|contenitori")
    out, notes = [], []
    for name, native_dim in _DIMS.items():
        if dim not in ("tutte", name):
            continue
        try:
            al = await ad.allocation(native_dim, today)
        except AdapterError as e:
            notes.append(f"{name}: {fmt.short(str(e), 120)}")
            continue
        if al.slices:
            out.append(f"**{name.capitalize()}**\n" + fmt.table(["Voce", "Valore", "%"],
                       [[s.label, fmt.eur(s.value), fmt.pct(s.ratio)] for s in al.slices[:12]]))
    if notes and dim != "tutte":
        out.append("Non disponibile: " + "; ".join(notes))
    return "\n\n".join(out) or "Nessun dato di allocazione (portafoglio vuoto?)."


async def rendimento(ad: ViewAdapter, today: date, conto: str) -> str:
    rows, warns = [], []
    tot_v = tot_g = 0.0
    for inv in await _investment(ad, today, conto):
        r = inv.returns
        value = inv.account.value
        gain = (r.unrealised_gain or 0.0) + (r.realised_gain or 0.0)
        tot_v += value
        tot_g += gain
        warns += [f"{inv.account.name}: {n}" for n in r.notes[:1]]
        rows.append([inv.account.name, fmt.eur(value), fmt.eur(gain),
                     fmt.pct(r.twr_annualised, 1, True) if r.twr_annualised is not None else "n.d.",
                     fmt.pct(r.mwr_annualised, 1, True) if r.mwr_annualised is not None else "n.d.", r.source])
    if not rows:
        return "Nessun conto investimento con valore: niente da misurare."
    head = (f"Totale: valore {fmt.eur(tot_v)}, guadagno {fmt.eur(tot_g)}. TWR = rendimento del gestore (neutro ai versamenti); "
            "MWR/IRR = rendimento dei TUOI soldi (pesa i tempi dei versamenti).")
    tail = ("Note:\n- " + "\n- ".join(fmt.short(x, 220) for x in warns[:4])) if warns else ""
    return fmt.lines(head, "", fmt.table(["Conto", "Valore", "Guadagno", "TWR ann.", "MWR ann.", "Fonte"], rows), "", tail)


async def redditi(ad: ViewAdapter, today: date, anni: int) -> str:
    since = date(today.year - anni + 1, 1, 1)
    divs = [d for inv in await _investment(ad, today, "") for d in inv.dividends if d.date >= since]
    if not divs:
        return (f"Nessun dividendo o interesse registrato dal {since}. (Se ne ricevi, registrali con finance_activity_create "
                "tipo DIVIDEND o INTEREST.)")
    by_year: Dict[str, float] = defaultdict(float)
    by_sym: Dict[str, float] = defaultdict(float)
    for d in divs:
        by_year[str(d.date.year)] += abs(d.amount)
        by_sym[d.symbol or "?"] += abs(d.amount)
    top = sorted(by_sym.items(), key=lambda x: -x[1])[:8]
    return (fmt.table(["Anno", "Dividendi e interessi"], [[y, fmt.eur(v, 2)] for y, v in sorted(by_year.items())])
            + "\n\nPer fonte: " + ", ".join(f"{k} {fmt.eur(v, 2)}" for k, v in top)
            + "\n(Importi lordi come registrati; la fiscalità dipende dal contenitore e dalla residenza.)")


async def costi(ad: ViewAdapter, today: date, anni: int) -> str:
    since = date(today.year - anni + 1, 1, 1)
    fees: Dict[Tuple[str, str], float] = defaultdict(float)
    for inv in await _investment(ad, today, ""):
        for m in inv.movements:
            if m.date >= since and (m.fee or m.type.upper() in ("FEE", "TAX")):
                fees[(str(m.date.year), inv.account.name)] += abs(m.fee or m.amount)
    if not fees:
        return f"Nessuna commissione o tassa registrata dal {since}."
    return fmt.table(["Anno", "Conto", "Commissioni e tasse"], [[y, c, fmt.eur(v, 2)] for (y, c), v in sorted(fees.items())])


async def obiettivi(ad: ViewAdapter, today: date) -> str:
    gs = (await ad.goals(today)).goals
    if not gs:
        return "Nessun obiettivo registrato. Proponine (fondo emergenza, casa, pensione) e l'utente può crearli nell'app."
    return fmt.table(["Obiettivo", "Attuale", "Target", "Avanz.", "Scadenza", "Raggiunto"],
                     [[g.name, fmt.eur(g.current), fmt.eur(g.target), fmt.pct(g.progress),
                       g.target_date.isoformat() if g.target_date else "—", "sì" if g.achieved else "no"] for g in gs])


async def cerca_operazioni(ad: ViewAdapter, today: date, conto: str, tipo: str, dal: Optional[date], al: Optional[date],
                           testo: str, limite: int) -> str:
    types = {x.strip().upper() for x in (tipo or "").split(",") if x.strip()}
    q = (testo or "").strip().lower()
    rows = []
    for inv in await _investment(ad, today, conto):
        for m in inv.movements:
            if types and m.type.upper() not in types:
                continue
            if (dal and m.date < dal) or (al and m.date > al):
                continue
            if q and q not in f"{m.symbol} {m.note}".lower():
                continue
            rows.append((m, inv.account.name))
    rows.sort(key=lambda r: r[0].date, reverse=True)
    rows = rows[:limite]
    if not rows:
        return "Nessuna operazione trovata."
    return fmt.table(["Data", "Conto", "Tipo", "Simbolo", "Q.tà", "Prezzo", "Importo", "Comm.", "Nota"],
                     [[m.date.isoformat(), fmt.short(c, 16), m.type, m.symbol, fmt.qty(m.quantity), fmt.qty(m.price),
                       fmt.num(m.amount, 2), fmt.num(m.fee, 2), fmt.short(m.note, 30)] for m, c in rows])


# Operations that never required the wrapper but used it for a DEFAULT input (cash, asset classes): with the source off the default
# comes from the native ledger, so nothing silently becomes zero and nothing asks to "link Wealthfolio".
NATIVE_INPUTS = frozenset({"fondo_emergenza", "simula_ribilanciamento", "monte_carlo_goal"})


async def cash_total(ad: ViewAdapter, today: date) -> float:
    """Cash and savings of the native accounts: the default input of `fondo_emergenza`."""
    return round(sum(a.value for a in (await ad.accounts(today)).accounts if a.kind in ("bank", "savings") and a.active), 2)


async def class_values(ad: ViewAdapter, today: date) -> Dict[str, float]:
    """The current allocation by class as `{label: value}`: the default input of `simula_ribilanciamento`."""
    return {s.label: s.value for s in (await ad.allocation("class", today)).slices}


# operation ids answered from the native ledger when the wrapper source is off (see `app.wf_client`)
NATIVE_TWINS = frozenset({"patrimonio", "storico_patrimonio", "conti", "posizioni", "allocazione", "rendimento",
                          "redditi_da_investimenti", "costi_e_commissioni", "obiettivi", "cerca_operazioni"})
