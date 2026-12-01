# SPDX-License-Identifier: AGPL-3.0-only
"""Daily wearable metrics: merge the sources, baselines, trends, deviations.

One record per day, `{metric: value}`; each metric comes from the first
source that has it, in this order:
1. Open Wearables summaries (sleep, recovery, activity) — any provider: WHOOP
   cloud history (until 2026-10-12) and NOOP via noop-bridge afterwards;
2. Open Wearables health-scores (WHOOP cloud recovery and strain 0-21);
3. noop_sync (NOOP's own recovery and strain, skin temperature deviation),
   only to fill what is missing.

All the numbers are computed here, deterministically: the model only phrases
them. Baseline = the 28 days BEFORE the period (mean and standard deviation),
so that a bad week does not hide itself in its own average.
"""
from __future__ import annotations

import math
import statistics
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

# metric: (label, unit, decimals, higher-is-better or None)
METRICS: Dict[str, Tuple[str, str, int, Optional[bool]]] = {
    "sleep_min": ("Sonno", "h", 1, True),
    "efficiency": ("Efficienza sonno", "%", 0, True),
    "deep": ("Sonno profondo", "min", 0, True),
    "rem": ("REM", "min", 0, True),
    "hrv": ("HRV (RMSSD)", "ms", 0, True),
    "rhr": ("FC a riposo", "bpm", 0, False),
    "recovery": ("Recovery WHOOP", "%", 0, True),
    "recovery_noop": ("Recovery NOOP", "%", 0, True),
    "strain": ("Strain WHOOP (0-21)", "", 1, None),
    "strain_noop": ("Strain NOOP (scala propria)", "", 0, None),
    "spo2": ("SpO₂ notturna", "%", 1, True),
    "resp": ("Frequenza respiratoria", "/min", 1, None),
    "skin_temp_dev": ("Temp. cutanea (scarto)", "°C", 2, None),
    "steps": ("Passi", "", 0, True),
    "active_kcal": ("Kcal attive", "kcal", 0, None),
}

ALIASES = {"sonno": "sleep_min", "durata sonno": "sleep_min", "efficienza": "efficiency", "profondo": "deep",
           "deep": "deep", "rem": "rem", "hrv": "hrv", "variabilita": "hrv", "fc": "rhr", "rhr": "rhr",
           "frequenza cardiaca": "rhr", "battito": "rhr", "recovery": "recovery", "recupero": "recovery",
           "strain": "strain", "sforzo": "strain", "spo2": "spo2", "ossigeno": "spo2", "saturazione": "spo2",
           "respiro": "resp", "respirazione": "resp", "frequenza respiratoria": "resp", "temperatura": "skin_temp_dev",
           "passi": "steps", "steps": "steps", "calorie": "active_kcal", "kcal": "active_kcal"}


def tz() -> ZoneInfo:
    import os
    try:
        return ZoneInfo(os.environ.get("TZ") or "Europe/Paris")
    except Exception:  # noqa: BLE001
        return ZoneInfo("Europe/Paris")


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _set(day: Dict[str, Any], k: str, v: Any) -> None:
    f = _num(v)
    if f is not None and k not in day:
        day[k] = f


def _day_of(ts: str) -> Optional[str]:
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone(tz()).date().isoformat()
    except (TypeError, ValueError):
        return str(ts)[:10] or None


def _src(row: Dict[str, Any]) -> str:
    s = row.get("source") or {}
    if not isinstance(s, dict):
        return "?"
    dev = s.get("device") or ""
    prov = s.get("provider") or "?"
    return "NOOP" if "NOOP" in str(dev) or str(prov).upper() == "NOOP" else str(prov)


def merge(sleep: Iterable[Dict[str, Any]] = (), recovery: Iterable[Dict[str, Any]] = (),
          activity: Iterable[Dict[str, Any]] = (), scores: Iterable[Dict[str, Any]] = (),
          noop: Optional[Dict[str, Dict[str, float]]] = None) -> Dict[str, Dict[str, Any]]:
    days: Dict[str, Dict[str, Any]] = {}

    def day(d: Optional[str]) -> Optional[Dict[str, Any]]:
        if not d:
            return None
        return days.setdefault(str(d)[:10], {"_fonti": set()})

    # WHOOP cloud first among Open Wearables rows of the same day (official scores)
    def order(rows):
        return sorted(rows, key=lambda r: 0 if _src(r) == "whoop" else 1)

    for r in order(sleep):
        d = day(r.get("date"))
        if d is None:
            continue
        d["_fonti"].add(_src(r))
        _set(d, "sleep_min", r.get("duration_minutes"))
        _set(d, "efficiency", r.get("efficiency_percent"))
        st = r.get("stages") or {}
        if isinstance(st, dict):
            _set(d, "deep", st.get("deep_minutes"))
            _set(d, "rem", st.get("rem_minutes"))
            _set(d, "light", st.get("light_minutes"))
        _set(d, "hrv", r.get("avg_hrv_rmssd_ms"))
        _set(d, "resp", r.get("avg_respiratory_rate"))
        _set(d, "spo2", r.get("avg_spo2_percent"))
    for r in order(recovery):
        d = day(r.get("date"))
        if d is None:
            continue
        d["_fonti"].add(_src(r))
        _set(d, "rhr", r.get("resting_heart_rate_bpm"))
        _set(d, "hrv", r.get("avg_hrv_rmssd_ms") if r.get("avg_hrv_rmssd_ms") is not None
             else r.get("avg_hrv_sdnn_ms"))
        _set(d, "spo2", r.get("avg_spo2_percent"))
        if _src(r) == "whoop":
            _set(d, "recovery", r.get("recovery_score"))
    for r in order(activity):
        d = day(r.get("date"))
        if d is None:
            continue
        d["_fonti"].add(_src(r))
        _set(d, "steps", r.get("steps"))
        _set(d, "active_kcal", r.get("active_calories_kcal"))
    # health-scores: one per cycle/workout; recovery = the morning one, strain = the day's max
    strain: Dict[str, float] = {}
    for r in scores:
        cat, v = str(r.get("category") or ""), _num(r.get("value"))
        dd = _day_of(r.get("recorded_at") or "")
        if v is None or not dd or str(r.get("provider") or "") != "whoop":
            continue
        if cat == "recovery":
            d = day(dd)
            d["_fonti"].add("whoop")
            _set(d, "recovery", v)
            comp = r.get("components") or {}
            if isinstance(comp, dict):
                _set(d, "rhr", comp.get("resting_heart_rate"))
                _set(d, "hrv", comp.get("hrv_rmssd_milli"))
                _set(d, "spo2", comp.get("spo2_percentage"))
        elif cat == "strain":
            strain[dd] = max(strain.get(dd, 0.0), v)
    for dd, v in strain.items():
        d = day(dd)
        d["_fonti"].add("whoop")
        _set(d, "strain", v)
    for dd, vals in (noop or {}).items():
        d = day(dd)
        before = set(d)
        for k, v in vals.items():
            _set(d, k, v)
        if set(d) - before:
            d["_fonti"].add("NOOP diretto")
    return days


# ── statistics ───────────────────────────────────────────────────────────────

def values(days: Dict[str, Dict[str, Any]], metric: str, start: str, end: str) -> List[float]:
    return [d[metric] for k, d in sorted(days.items()) if start <= k <= end and metric in d]


def stats(xs: List[float]) -> Optional[Tuple[float, float, int]]:
    if not xs:
        return None
    return statistics.fmean(xs), (statistics.stdev(xs) if len(xs) > 1 else 0.0), len(xs)


def slope_per_week(points: List[Tuple[int, float]]) -> Optional[float]:
    """Least-squares slope of (day index, value), per 7 days."""
    if len(points) < 4:
        return None
    n = len(points)
    mx = sum(p[0] for p in points) / n
    my = sum(p[1] for p in points) / n
    den = sum((p[0] - mx) ** 2 for p in points)
    if den == 0:
        return None
    return 7 * sum((p[0] - mx) * (p[1] - my) for p in points) / den


def fmt(metric: str, v: Optional[float]) -> str:
    if v is None:
        return "—"
    _, unit, dec, _ = METRICS.get(metric, ("", "", 1, None))
    if metric == "sleep_min":
        h, m = divmod(int(round(v)), 60)
        return f"{h}h{m:02d}"
    s = f"{v:.{dec}f}".replace(".", ",")
    if metric == "steps":
        s = f"{int(round(v)):,}".replace(",", ".")
    return f"{s} {unit}".strip() if unit not in ("h",) else s


def judge(metric: str, cur: float, base: Tuple[float, float, int]) -> str:
    mean, sd, n = base
    if n < 7:
        return ""
    diff = cur - mean
    better = METRICS.get(metric, ("", "", 1, None))[3]
    thr = max(sd, abs(mean) * 0.03)
    if abs(diff) < 0.5 * thr:
        return "≈ nella tua norma"
    word = "sopra" if diff > 0 else "sotto"
    if better is None:
        return f"{word} la tua norma"
    good = (diff > 0) == better
    return f"{word} la tua norma ({'bene' if good else 'da guardare'})"


def deviations(days: Dict[str, Dict[str, Any]], start: str, end: str, base_start: str,
               base_end: str) -> List[str]:
    """Notable days: each line says WHY, with the numbers."""
    out = []
    base = {m: stats(values(days, m, base_start, base_end)) for m in ("hrv", "rhr", "resp", "sleep_min")}
    for k in sorted(days):
        if not (start <= k <= end):
            continue
        d, notes = days[k], []
        b = base.get("hrv")
        if "hrv" in d and b and b[2] >= 7 and b[1] > 0 and d["hrv"] < b[0] - 1.5 * b[1]:
            notes.append(f"HRV {fmt('hrv', d['hrv'])} (norma {fmt('hrv', b[0])})")
        b = base.get("rhr")
        if "rhr" in d and b and b[2] >= 7 and d["rhr"] >= b[0] + max(5, 1.5 * b[1]):
            notes.append(f"FC a riposo {fmt('rhr', d['rhr'])} (norma {fmt('rhr', b[0])})")
        b = base.get("resp")
        if "resp" in d and b and b[2] >= 7 and d["resp"] >= b[0] + max(1.0, 2 * b[1]):
            notes.append(f"respiro {fmt('resp', d['resp'])} (norma {fmt('resp', b[0])})")
        if "skin_temp_dev" in d and d["skin_temp_dev"] >= 0.5:
            notes.append(f"temperatura cutanea +{fmt('skin_temp_dev', d['skin_temp_dev'])}")
        if "spo2" in d and d["spo2"] < 94:
            notes.append(f"SpO₂ {fmt('spo2', d['spo2'])}")
        if "sleep_min" in d and d["sleep_min"] < 360:
            notes.append(f"sonno {fmt('sleep_min', d['sleep_min'])}")
        if notes:
            out.append(f"- {k}: " + ", ".join(notes))
    return out


def illness_signal(days: Dict[str, Dict[str, Any]], start: str, end: str, base_start: str, base_end: str) -> str:
    """RHR up + HRV down (+ respiration or skin temperature up) on the same
    recent days is a classic early sign of infection, overreaching or alcohol."""
    hits = []
    b_rhr = stats(values(days, "rhr", base_start, base_end))
    b_hrv = stats(values(days, "hrv", base_start, base_end))
    if not b_rhr or not b_hrv or b_rhr[2] < 7 or b_hrv[2] < 7:
        return ""
    for k in sorted(days):
        if not (start <= k <= end):
            continue
        d = days[k]
        if "rhr" in d and "hrv" in d and d["rhr"] >= b_rhr[0] + 3 and d["hrv"] <= b_hrv[0] * 0.85:
            extra = d.get("skin_temp_dev", 0) >= 0.3 or ("resp" in d and d["resp"] >= 1 + (
                stats(values(days, "resp", base_start, base_end)) or (99, 0, 0))[0])
            hits.append(k + (" (+ temperatura/respiro)" if extra else ""))
    if not hits:
        return ""
    return ("⚠ FC a riposo più alta e HRV più bassa insieme il " + ", ".join(hits[-3:]) +
            ": succede con un'infezione in arrivo, alcol, poco sonno o carico eccessivo. Non è una diagnosi.")


def period(today: date, giorni: int) -> Tuple[str, str, str, str]:
    end = today
    start = end - timedelta(days=giorni - 1)
    b_end = start - timedelta(days=1)
    b_start = b_end - timedelta(days=27)
    return start.isoformat(), end.isoformat(), b_start.isoformat(), b_end.isoformat()


SHOW = ["sleep_min", "efficiency", "deep", "rem", "hrv", "rhr", "recovery", "recovery_noop", "strain",
        "strain_noop", "spo2", "resp", "skin_temp_dev", "steps", "active_kcal"]


def report(days: Dict[str, Dict[str, Any]], today: date, giorni: int, workouts: List[Dict[str, Any]]) -> str:
    start, end, bs, be = period(today, giorni)
    have = sorted(k for k, d in days.items() if len(d) > 1)
    if not have:
        return ("Nessun dato dai dispositivi indossabili in questo periodo. Controlla che il bracciale si "
                "sincronizzi (NOOP → noop_sync → Open Wearables) e il connettore «wearables».")
    last = have[-1]
    out = [f"# Stato di salute dal {start} al {end} ({giorni} giorni)",
           f"Confronto con la tua norma: i 28 giorni prima ({bs} → {be}). Ultimo dato: {last}."]
    lag = (today - date.fromisoformat(last)).days
    if lag >= 2:
        out.append(f"⚠ Dati fermi da {lag} giorni: il bracciale o la sincronizzazione potrebbero non funzionare.")
    fonti = sorted({f for k, d in days.items() if start <= k <= end for f in d.get("_fonti", ())})
    if fonti:
        out.append("Fonti: " + ", ".join(fonti) + ".")
    out += ["", "| Metrica | Media periodo | Tua norma | Lettura |", "|---|---|---|---|"]
    for m in SHOW:
        cur = stats(values(days, m, start, end))
        if not cur:
            continue
        base = stats(values(days, m, bs, be))
        lettura = judge(m, cur[0], base) if base else "norma non ancora disponibile"
        bt = f"{fmt(m, base[0])} ±{fmt(m, base[1]) if m != 'sleep_min' else str(int(base[1])) + ' min'}" \
            if base and base[2] >= 7 else "—"
        out.append(f"| {METRICS[m][0]} | {fmt(m, cur[0])} (n={cur[2]}) | {bt} | {lettura} |")
    dev = deviations(days, start, end, bs, be)
    if dev:
        out += ["", "Giorni da notare:"] + dev[-10:]
    sig = illness_signal(days, start, end, bs, be)
    if sig:
        out += ["", sig]
    wk = [w for w in workouts if start <= (_day_of(w.get("start_time") or "") or "") <= end]
    if wk:
        mins = sum((_num(w.get("duration_seconds")) or 0) for w in wk) / 60
        out += ["", f"Allenamenti: {len(wk)}, {int(mins)} min in totale."]
    if giorni <= 10:
        out += ["", "| Giorno | Sonno | HRV | FC rip. | Recovery | Strain | Passi |", "|---|---|---|---|---|---|---|"]
        for k in sorted(days):
            if start <= k <= end:
                d = days[k]
                rec = d.get("recovery", d.get("recovery_noop"))
                rec_t = fmt("recovery", rec) + ("" if "recovery" in d or rec is None else " (NOOP)")
                st = fmt("strain", d["strain"]) if "strain" in d else (
                    fmt("strain_noop", d["strain_noop"]) + " (NOOP)" if "strain_noop" in d else "—")
                out.append(f"| {k} | {fmt('sleep_min', d.get('sleep_min'))} | {fmt('hrv', d.get('hrv'))} | "
                           f"{fmt('rhr', d.get('rhr'))} | {rec_t} | {st} | {fmt('steps', d.get('steps'))} |")
    return "\n".join(out)


def trend_report(days: Dict[str, Dict[str, Any]], today: date, giorni: int, metriche: List[str]) -> str:
    start = (today - timedelta(days=giorni - 1)).isoformat()
    end = today.isoformat()
    ms = metriche or ["sleep_min", "hrv", "rhr", "recovery", "strain", "steps"]
    # weeks, Monday-based
    weeks: Dict[str, List[str]] = {}
    for k in sorted(days):
        if start <= k <= end:
            dd = date.fromisoformat(k)
            weeks.setdefault((dd - timedelta(days=dd.weekday())).isoformat(), []).append(k)
    if not weeks:
        return "Nessun dato in questo periodo."
    out = [f"# Andamento dal {start} al {end}, medie settimanali", "",
           "| Settimana | " + " | ".join(METRICS[m][0] for m in ms) + " |",
           "|---|" + "---|" * len(ms)]
    for wk, ks in sorted(weeks.items()):
        cells = []
        for m in ms:
            xs = [days[k][m] for k in ks if m in days[k]]
            cells.append(fmt(m, statistics.fmean(xs)) if xs else "—")
        out.append(f"| {wk} | " + " | ".join(cells) + " |")
    out.append("")
    d0 = date.fromisoformat(start)
    for m in ms:
        pts = [((date.fromisoformat(k) - d0).days, d[m]) for k, d in sorted(days.items())
               if start <= k <= end and m in d]
        s = slope_per_week(pts)
        st = stats([p[1] for p in pts])
        if s is None or not st:
            continue
        rel = s / st[0] * 100 if st[0] else 0
        word = "stabile" if abs(rel) < 1 else ("in salita" if s > 0 else "in discesa")
        unit = "min" if m == "sleep_min" else METRICS[m][1]
        out.append(f"- {METRICS[m][0]}: {word} ({s:+.1f} {unit}/settimana; media {fmt(m, st[0])}, "
                   f"min {fmt(m, min(p[1] for p in pts))}, max {fmt(m, max(p[1] for p in pts))}, n={st[2]})")
    return "\n".join(out)


def workouts_report(workouts: List[Dict[str, Any]], start: str, end: str) -> str:
    rows = sorted((w for w in workouts if start <= (_day_of(w.get("start_time") or "") or "") <= end),
                  key=lambda w: w.get("start_time") or "")
    if not rows:
        return f"Nessun allenamento registrato dal {start} al {end}."
    out = [f"# Allenamenti dal {start} al {end}: {len(rows)}", "",
           "| Giorno | Tipo | Durata | FC media/max | Kcal | Distanza |", "|---|---|---|---|---|---|"]
    tot = 0.0
    for w in rows[-40:]:
        dur = (_num(w.get("duration_seconds")) or 0) / 60
        tot += dur
        dist = _num(w.get("distance_meters"))
        hr = f"{int(_num(w.get('avg_heart_rate_bpm')) or 0)}/{int(_num(w.get('max_heart_rate_bpm')) or 0)}" \
            if w.get("avg_heart_rate_bpm") else "—"
        out.append(f"| {_day_of(w.get('start_time'))} | {w.get('name') or w.get('type') or '?'} | {int(dur)} min | "
                   f"{hr} | {int(_num(w.get('calories_kcal')) or 0) or '—'} | "
                   f"{f'{dist / 1000:.1f} km' if dist else '—'} |")
    out.append(f"\nTotale: {int(tot)} min ({tot / max(1, ((date.fromisoformat(end) - date.fromisoformat(start)).days + 1) / 7):.0f} min/settimana).")
    return "\n".join(out)
