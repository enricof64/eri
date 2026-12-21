#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Controllo di freschezza telefono → noop_sync → noop-bridge → Open Wearables.

Pensato per cron dell'host dietro `hc-run "NOOP freshness"` (Healthchecks): esce con
codice 1 e dice PERCHÉ quando qualcosa è fermo, 0 quando tutto scorre. Legge solo in
sola lettura il database del ricevitore e lo stato del ponte; stampa numeri
aggregati, mai dati di salute né token. Con --push scrive le metriche sul
Pushgateway (Grafana).

Tre guasti distinti, tre messaggi:
  * PHONE   il ricevitore non vede campioni nuovi da troppo tempo (app ferma,
            push in pausa dopo 32 tentativi, bracciale non scaricato);
  * BRIDGE  il ricevitore ha dati che Open Wearables non ha (ponte in errore,
            arretrato in crescita) — il caso 8-10/12/2026;
  * LOOP    il ponte non completa un giro (stato non aggiornato).

Uso: noop_freshness.py --receiver /data/receiver/alice/noop_sync.sqlite3 \
        --state /data/bridge-state --user alice [--push http://127.0.0.1:9091]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
import urllib.request
from contextlib import closing
from pathlib import Path


def _ro(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True, timeout=10)
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA temp_store=MEMORY")
    return db


def collect(receiver: Path, state: Path, user: str, now: float | None = None) -> dict:
    now = now or time.time()
    with closing(_ro(receiver)) as db:
        newest = db.execute("SELECT MAX(selector_ts) FROM records WHERE stream='hrSample'").fetchone()[0] or 0
        max_rowid = db.execute("SELECT MAX(rowid) FROM records WHERE stream='hrSample'").fetchone()[0] or 0
        last_daily = db.execute("SELECT MAX(selector_day) FROM records WHERE stream='dailyMetric'").fetchone()[0]
    out = {"receiver_hr_age_s": int(now - newest) if newest else None, "last_daily_day": last_daily,
           "bridge": None, "backlog_rows": None, "delivery_lag_s": None, "status_age_s": None}
    sdb = state / "noop_bridge.sqlite3"
    if sdb.is_file():
        with closing(_ro(sdb)) as db:
            meta = dict(db.execute("SELECT k, v FROM meta WHERE user=?", (user,)).fetchall())
        hw = int(meta.get("hr_rowid", "0") or 0)
        with closing(_ro(receiver)) as db:
            out["backlog_rows"] = db.execute(
                "SELECT COUNT(*) FROM records WHERE stream='hrSample' AND rowid>?", (hw,)).fetchone()[0]
        sent = int(meta.get("hr_sent_ts", "0") or 0)
        if sent and newest:
            out["delivery_lag_s"] = max(0, int(newest - sent))
        out["bridge"] = {"consecutive_failures": int(meta.get("failures", "0") or 0),
                         "last_error": meta.get("last_error", ""),
                         "last_ok_age_s": int(now - int(meta["last_ok_ts"])) if meta.get("last_ok_ts") else None}
    status = state / "status.json"
    if status.is_file():
        try:
            out["status_age_s"] = int(now - int(json.loads(status.read_text()).get("written", 0)))
        except (OSError, ValueError):
            pass
    out["_max_rowid"] = max_rowid
    return out


def verdict(m: dict, phone_h: float, backlog_rows: int, lag_h: float, loop_min: float,
            grace_min: float = 40) -> list[str]:
    problems = []
    age = m["receiver_hr_age_s"]
    if age is None:
        problems.append("PHONE: il ricevitore non ha mai ricevuto frequenza cardiaca")
    elif age > phone_h * 3600:
        problems.append(f"PHONE: nessun campione nuovo da {age // 3600} h (soglia {phone_h:g} h)")
    b = m["bridge"]
    if b and b["consecutive_failures"] >= 3:
        problems.append(f"BRIDGE: {b['consecutive_failures']} giri falliti di fila ({b['last_error'][:80]})")
    # Dopo un recupero del telefono centinaia di migliaia di campioni attendono fino a un giro
    # (15 min): arretrato e ritardo contano solo se il ponte non ha chiuso un giro riuscito da
    # `grace_min` minuti (o non lo dichiara: immagine vecchia senza stato → si applica sempre).
    ok_age = b["last_ok_age_s"] if b else None
    caught_up_recently = ok_age is not None and ok_age < grace_min * 60
    if m["backlog_rows"] is not None and m["backlog_rows"] > backlog_rows and not caught_up_recently:
        problems.append(f"BRIDGE: arretrato di {m['backlog_rows']} campioni non ancora consegnati")
    if m["delivery_lag_s"] is not None and m["delivery_lag_s"] > lag_h * 3600 and not caught_up_recently:
        problems.append(f"BRIDGE: Open Wearables resta indietro di {m['delivery_lag_s'] // 3600} h sul ricevitore")
    if m["status_age_s"] is not None and m["status_age_s"] > loop_min * 60:
        problems.append(f"LOOP: stato del ponte fermo da {m['status_age_s'] // 60} min")
    return problems


def push(base: str, user: str, m: dict, problems: list[str]) -> None:
    def val(x):
        return -1 if x is None else x
    lines = [
        f"noop_receiver_hr_age_seconds {val(m['receiver_hr_age_s'])}",
        f"noop_bridge_backlog_rows {val(m['backlog_rows'])}",
        f"noop_bridge_delivery_lag_seconds {val(m['delivery_lag_s'])}",
        f"noop_bridge_consecutive_failures {m['bridge']['consecutive_failures'] if m['bridge'] else -1}",
        f"noop_freshness_ok {0 if problems else 1}",
    ]
    req = urllib.request.Request(f"{base.rstrip('/')}/metrics/job/noop_freshness/user/{user}",
                                 data=("\n".join(lines) + "\n").encode(), method="PUT")
    urllib.request.urlopen(req, timeout=10).read()  # noqa: S310 — URL di configurazione dell'operatore


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--receiver", required=True, type=Path)
    p.add_argument("--state", required=True, type=Path, help="cartella dello stato del ponte")
    p.add_argument("--user", default="alice")
    p.add_argument("--phone-hours", type=float, default=18)
    p.add_argument("--backlog-rows", type=int, default=20000)
    p.add_argument("--lag-hours", type=float, default=3)
    p.add_argument("--loop-minutes", type=float, default=60)
    p.add_argument("--grace-minutes", type=float, default=40)
    p.add_argument("--push", metavar="URL", help="Pushgateway, es. http://127.0.0.1:9091")
    a = p.parse_args(argv)
    try:
        m = collect(a.receiver, a.state, a.user)
    except (sqlite3.Error, OSError) as e:
        print(f"FALLITO: lettura impossibile ({type(e).__name__})")
        return 1
    problems = verdict(m, a.phone_hours, a.backlog_rows, a.lag_hours, a.loop_minutes, a.grace_minutes)
    public = {k: v for k, v in m.items() if not k.startswith("_")}
    print(json.dumps(public, sort_keys=True))
    if a.push:
        try:
            push(a.push, a.user, m, problems)
        except OSError as e:
            print(f"avviso: Pushgateway non raggiungibile ({type(e).__name__})")
    for line in problems:
        print("FALLITO:", line)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
