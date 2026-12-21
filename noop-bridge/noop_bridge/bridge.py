# SPDX-License-Identifier: MPL-2.0
"""noop-bridge: dati NOOP (via noop_sync) → Open Wearables, per ogni utente.

    NOOP (telefono) ──PUSH_PROTOCOL 1.0──▶ noop_sync (uno per utente, SQLite)
                                              │  lettura in sola lettura
                                              ▼
                                         noop-bridge ──SDK sync──▶ Open Wearables
                                                                     ▲
                                              ERI Health / eri-brain-ingest ┘

Chi viene servito: ogni utente che ha SIA un database noop_sync sotto
NOOP_BRIDGE_DATA_ROOT/<utente>/ SIA il connettore «wearables» configurato nel
Brain (URL, API key e user_id di Open Wearables — gli stessi che usa
eri-brain-ingest). Nessuna credenziale nuova: il ponte le chiede al Brain con il
token di servizio, come fa eri-brain-ingest.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import compat_env
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import mapping
from .store import MUTABLE_STREAMS, BridgeState, NoopStore

log = logging.getLogger("noop-bridge")

# Elementi Open Wearables per richiesta: abbastanza pochi da restare sotto ogni
# limite di corpo ragionevole di un proxy, abbastanza da non fare mille POST.
CHUNK = int(os.getenv("NOOP_BRIDGE_CHUNK", "2000"))
HR_SCAN = 50_000
# Un tratto continuo di frequenza cardiaca si interroga a fette di al più questi secondi:
# memoria e tempo restano limitati anche dopo settimane di arretrato.
HR_SLICE_S = 6 * 3600
# Tentativi immediati per ogni POST verso Open Wearables (errori di rete, 408/429/5xx)
# prima di rinunciare al giro; i giri successivi ripartono comunque dal segnalibro.
POST_ATTEMPTS = int(os.getenv("NOOP_BRIDGE_POST_ATTEMPTS", "3") or 3)
POST_PAUSE_S = float(os.getenv("NOOP_BRIDGE_POST_PAUSE_S", "2") or 2)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def _wearables_bases() -> tuple[str, ...]:
    """Basi Open Wearables ammesse: NOOP_BRIDGE_WEARABLES_BASE (separate da
    virgola), altrimenti WEARABLES_URL. Nessuna base = nessuna destinazione."""
    raw = os.getenv("NOOP_BRIDGE_WEARABLES_BASE", "").strip() or os.getenv("WEARABLES_URL", "").strip()
    return tuple(b.strip() for b in raw.split(",") if b.strip())


@dataclass
class Settings:
    data_root: Path = Path(os.getenv("NOOP_BRIDGE_DATA_ROOT", "/noop"))
    db_name: str = os.getenv("NOOP_BRIDGE_DB_NAME", "noop_sync.sqlite3")
    state_path: Path = Path(os.getenv("NOOP_BRIDGE_STATE", "/state/noop_bridge.sqlite3"))
    heartbeat: Path = Path(os.getenv("NOOP_BRIDGE_HEARTBEAT", "/state/heartbeat"))
    interval_min: int = _env_int("NOOP_BRIDGE_INTERVAL_MIN", 15)
    # Risoluzione della frequenza cardiaca inviata: secondi per secchio
    # (60 = media al minuto), 0 = campioni grezzi, negativo = non inviarla.
    hr_bucket_s: int = _env_int("NOOP_BRIDGE_HR_BUCKET_S", 60)
    # Quanto indietro nel tempo spingersi con la frequenza cardiaca (0 = tutto).
    hr_days: int = _env_int("NOOP_BRIDGE_HR_DAYS", 30)
    tz: str = os.getenv("NOOP_BRIDGE_TZ") or os.getenv("TZ") or "Europe/Rome"
    mem0_api: str = compat_env.get("ERI_BRAIN_API_URL", "MEM0_API_URL", "MEM0_API", default="http://eri-brain-api:8050").rstrip("/") # compat:old-name
    brain_token: str = field(default_factory=lambda: os.getenv("BRAIN_REST_TOKEN", ""), repr=False)
    timeout_s: int = _env_int("NOOP_BRIDGE_HTTP_TIMEOUT_S", 60)
    # L'URL del connettore «wearables» è per utente (lo imposta l'utente stesso):
    # il ponte parla solo con queste basi, mai con un indirizzo arbitrario.
    wearables_bases: tuple = field(default_factory=_wearables_bases)


class DeliveryError(Exception):
    def __init__(self, msg: str, retryable: bool):
        super().__init__(msg)
        self.retryable = retryable


# ── credenziali Open Wearables (dal Brain, con ripiego sull'ambiente) ────────

def wearables_connections(s: Settings, fetch=None) -> dict[str, dict]:
    """{utente: {url, token, user_id}} — stesso contratto di eri-brain-ingest.

    Il registro del Brain vince campo per campo; WEARABLES_URL/TOKEN/USER_ID
    valgono per WEARABLES_OWNER (installazioni a utente singolo)."""
    users: dict[str, dict] = {}
    if s.brain_token:
        try:
            raw = (fetch or _http_get_json)(
                f"{s.mem0_api}/v1/internal/connections/wearables",
                {"Authorization": f"Bearer {s.brain_token}"}, s.timeout_s)
            users = {str(k).lower(): dict(v or {}) for k, v in (raw.get("users") or {}).items()}
        except Exception as e:  # noqa: BLE001 — mai bloccare per il registro
            log.warning("connettori wearables non disponibili dal Brain: %s", type(e).__name__)
    env = {k: os.getenv(v, "") for k, v in
           (("url", "WEARABLES_URL"), ("token", "WEARABLES_TOKEN"), ("user_id", "WEARABLES_USER_ID"))}
    env = {k: v for k, v in env.items() if v}
    if env:
        owner = (os.getenv("WEARABLES_OWNER") or os.getenv("BRAIN_DEFAULT_USER") or "owner").strip().lower()
        users[owner] = {**env, **{k: v for k, v in (users.get(owner) or {}).items() if v not in ("", None)}}
    return {u: c for u, c in users.items() if c.get("url") and c.get("token") and c.get("user_id")}


def noop_databases(s: Settings) -> dict[str, Path]:
    """{utente: database noop_sync}. Il nome della cartella è l'utente del Brain."""
    out = {}
    if s.data_root.is_dir():
        root = s.data_root.resolve()
        for d in sorted(s.data_root.iterdir()):
            db = d / s.db_name
            # niente symlink (né la cartella né il file) e il percorso reale resta sotto la radice
            if d.is_symlink() or db.is_symlink() or not (d.is_dir() and db.is_file()):
                continue
            try:
                db.resolve().relative_to(root)
            except ValueError:
                continue
            out[d.name.lower()] = db
    return out


def _segments(raw_path: str):
    """Segmenti del percorso dopo la decodifica percent (ripetuta fino a stabilità,
    così anche `%252e%252e` si vede), senza segmenti vuoti. None se contiene `.`/`..`,
    un `\\` o un `/` nascosto in un segmento: niente che un server possa normalizzare
    in modo diverso da noi."""
    out = []
    for seg in raw_path.split("/"):
        cur = seg
        for _ in range(4):
            dec = urllib.parse.unquote(cur)
            if dec == cur:
                break
            cur = dec
        else:
            return None                      # ancora codificato dopo 4 giri: sospetto
        if cur in (".", "..") or "\\" in cur or "/" in cur or "\x00" in cur:
            return None
        if cur:
            out.append(cur)
    return tuple(out)


def _origin(url: str):
    """(schema, host, porta, segmenti) o None se l'URL non è un http(s) pulito
    (userinfo, frammento, `..` o separatori codificati nel percorso lo escludono)."""
    try:
        u = urllib.parse.urlsplit(url.strip())
        port = u.port or {"http": 80, "https": 443}.get(u.scheme.lower())
    except ValueError:
        return None
    if u.scheme.lower() not in ("http", "https") or not u.hostname or u.username is not None or u.password is not None:
        return None
    if u.fragment:
        return None
    segs = _segments(u.path)
    if segs is None:
        return None
    return u.scheme.lower(), u.hostname.lower(), port, segs


def allowed_destination(url: str, bases) -> bool:
    """Stesso schema, host e porta di una base configurata, e sotto il suo percorso
    (confronto per SEGMENTI normalizzati, non per prefisso di stringa)."""
    dst = _origin(url or "")
    if dst is None:
        return False
    for b in bases:
        base = _origin(b)
        if base and dst[:3] == base[:3] and dst[3][:len(base[3])] == base[3]:
            return True
    return False


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Un 3xx resta un errore: niente salti verso altre origini con le credenziali."""

    def redirect_request(self, *a, **kw):
        return None


_open_no_redirect = urllib.request.build_opener(_NoRedirect).open


def _http_get_json(url: str, headers: dict, timeout: int) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/json", **headers})
    with _open_no_redirect(req, timeout=timeout) as r:  # noqa: S310 — URL di configurazione
        return json.loads(r.read() or b"{}")


class OpenWearables:
    def __init__(self, url: str, api_key: str, user_id: str, timeout: int = 60, opener=None):
        uid = urllib.parse.quote(str(user_id), safe="")
        self.endpoint = f"{url.rstrip('/')}/api/v1/sdk/users/{uid}/sync"
        self._key = api_key
        self.timeout = timeout
        self._open = opener or _open_no_redirect

    def post(self, payload: dict) -> None:
        """POST con pochi tentativi ravvicinati sugli errori transitori. Open Wearables
        risponde 202 e lavora in coda: un 2xx vuol dire «preso in carico», non «salvato»
        (la riconciliazione giornaliera, `--status`, serve a questo)."""
        last: DeliveryError | None = None
        for attempt in range(max(1, POST_ATTEMPTS)):
            try:
                return self._post_once(payload)
            except DeliveryError as e:
                last = e
                if not e.retryable or attempt + 1 >= max(1, POST_ATTEMPTS):
                    raise
                time.sleep(POST_PAUSE_S * (3 ** attempt))
        raise last  # pragma: no cover — il ciclo o ritorna o solleva

    def _post_once(self, payload: dict) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode()
        req = urllib.request.Request(self.endpoint, data=body, method="POST", headers={
            "Content-Type": "application/json", "Accept": "application/json",
            "X-Open-Wearables-API-Key": self._key})
        try:
            with self._open(req, timeout=self.timeout) as r:
                status = getattr(r, "status", 200)
        except urllib.error.HTTPError as e:
            status = e.code
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise DeliveryError(f"rete: {type(e).__name__}", retryable=True) from None
        if 200 <= status < 300:
            return
        raise DeliveryError(f"HTTP {status}", retryable=status in (408, 429) or status >= 500)


# ── un giro per un utente ────────────────────────────────────────────────────

@dataclass
class Unit:
    """Un elemento logico NOOP (un giorno, una notte, un allenamento) e ciò che diventa."""
    item: str
    records: list = field(default_factory=list)
    sleep: list = field(default_factory=list)
    workouts: list = field(default_factory=list)

    @property
    def size(self) -> int:
        return len(self.records) + len(self.sleep) + len(self.workouts)

    @property
    def digest(self) -> str:
        return mapping.digest([self.records, self.sleep, self.workouts])


def build_units(store: NoopStore, tz: ZoneInfo) -> list[Unit]:
    units = []
    for stream in MUTABLE_STREAMS:
        for source_id, device_id, key, data in store.mutable_rows(stream):
            u = Unit(item="|".join((stream, source_id, device_id, json.dumps(key, sort_keys=True))))
            if stream == "dailyMetric":
                u.records = mapping.daily_metric_records(source_id, device_id, key, data, tz)
            elif stream == "sleepSession":
                u.sleep = mapping.sleep_records(source_id, device_id, key, data, tz)
            else:
                w = mapping.workout_item(source_id, device_id, key, data, tz)
                u.workouts = [w] if w else []
            if u.size:
                units.append(u)

    # Il sonno va in ordine cronologico: Open Wearables ricompone le notti con
    # una macchina a stati che si aspetta i segmenti nell'ordine del tempo.
    def order(u: Unit):
        first = (u.sleep or u.workouts or u.records)[0]
        return first["startDate"]
    units.sort(key=order)
    return units


def pack(units: list[Unit], limit: int | None = None):
    """Raggruppa le unità in richieste da al più `limit` elementi (un'unità non si spezza)."""
    limit = limit or CHUNK
    batch, n = [], 0
    for u in units:
        if batch and n + u.size > limit:
            yield batch
            batch, n = [], 0
        batch.append(u)
        n += u.size
    if batch:
        yield batch


def sync_mutable(user: str, store: NoopStore, ow: OpenWearables, state: BridgeState, tz: ZoneInfo) -> int:
    sent = state.sent_digests(user)
    todo = [u for u in build_units(store, tz) if sent.get(u.item) != u.digest]
    done = 0
    for batch in pack(todo):
        ow.post(mapping.sync_request(
            records=[r for u in batch for r in u.records],
            sleep=[r for u in batch for r in u.sleep],
            workouts=[r for u in batch for r in u.workouts]))
        state.mark_sent(user, [(u.item, u.digest) for u in batch])
        done += len(batch)
    return done


def sync_heart_rate(user: str, store: NoopStore, ow: OpenWearables, state: BridgeState, tz: ZoneInfo,
                    bucket_s: int, hr_days: int, now: float | None = None) -> int:
    """Frequenza cardiaca, incrementale per rowid di noop_sync.

    Per ogni lotto di campioni nuovi si ricalcolano INTERI i secchi toccati
    (media di tutti i campioni del secchio, non solo dei nuovi): così un minuto
    completato da una sincronizzazione successiva sovrascrive il valore parziale.
    """
    if bucket_s < 0:
        return 0
    b = max(1, bucket_s)
    hw = int(state.get(user, "hr_rowid", "0") or 0)
    if store.hr_max_rowid() < hw:      # database sostituito: i rowid ripartono
        hw = 0
    floor = (now or time.time()) - hr_days * 86400 if hr_days > 0 else None
    sent = 0
    while True:
        rows = store.hr_new_rows(hw, HR_SCAN)
        if not rows:
            return sent
        touched: dict[tuple[str, str], set[int]] = {}
        for _rowid, src, dev, ts in rows:
            if floor is None or ts >= floor:
                touched.setdefault((src, dev), set()).add((int(ts) // b) * b)
        records = []
        for (src, dev), starts in touched.items():
            ordered = sorted(starts)
            # Intervalli contigui: una query per tratto, non una per secchio.
            run_start = prev = ordered[0]
            for t in ordered[1:] + [None]:
                if t is not None and t - prev <= b * 60:
                    prev = t
                    continue
                lo, hi = run_start, prev + b
                while lo < hi:
                    cut = min(hi, lo + max(b, (HR_SLICE_S // b) * b))
                    means = store.hr_bucket_means(src, dev, lo, cut, b)
                    records += mapping.heart_rate_records(
                        src, dev, [(t0, v) for t0, v in means if t0 in starts], bucket_s, tz)
                    lo = cut
                if t is not None:
                    run_start = prev = t
        for i in range(0, len(records), CHUNK):
            ow.post(mapping.sync_request(records=records[i:i + CHUNK]))
        sent += len(records)
        hw = rows[-1][0]
        state.put(user, "hr_rowid", str(hw))
        if records:
            newest = max(int(datetime.fromisoformat(r["startDate"].replace("Z", "+00:00")).timestamp())
                         for r in records)
            if newest > int(state.get(user, "hr_sent_ts", "0") or 0):
                state.put(user, "hr_sent_ts", str(newest))


def sync_user(user: str, db: Path, conn: dict, s: Settings, state: BridgeState, ow=None) -> dict:
    store = NoopStore(db)
    tz = ZoneInfo(s.tz)
    rsid = store.receiver_state_id()
    if rsid and state.get(user, "receiver_state_id") not in ("", rsid):
        log.info("[%s] il ricevitore noop_sync è cambiato: si ricomincia da capo", user)
        state.reset(user)
    if rsid:
        state.put(user, "receiver_state_id", rsid)
    if ow is None:
        if not allowed_destination(conn["url"], s.wearables_bases):
            raise DeliveryError("URL Open Wearables fuori dalle basi ammesse (NOOP_BRIDGE_WEARABLES_BASE)",
                                retryable=False)
        ow = OpenWearables(conn["url"], conn["token"], str(conn["user_id"]), s.timeout_s)
    # Due flussi indipendenti: un guasto su uno (es. la frequenza cardiaca) non deve
    # fermare l'altro (sonno, HRV, giornate). Il primo errore viene rilanciato in fondo.
    failure: Exception | None = None
    units = hr = 0
    try:
        units = sync_mutable(user, store, ow, state, tz)
    except DeliveryError:
        raise                       # Open Wearables non risponde: inutile provare con la FC
    except Exception as e:  # noqa: BLE001
        failure = e
        log.exception("[%s] giornate/notti/allenamenti: %s", user, type(e).__name__)
    try:
        hr = sync_heart_rate(user, store, ow, state, tz, s.hr_bucket_s, s.hr_days)
    except DeliveryError:
        raise
    except Exception as e:  # noqa: BLE001
        failure = failure or e
        log.exception("[%s] frequenza cardiaca: %s", user, type(e).__name__)
    if failure is not None:
        raise failure
    return {"units": units, "hr": hr}


def user_status(user: str, db: Path, state: BridgeState, now: float | None = None) -> dict:
    """Numeri aggregati sulla salute della consegna di un utente (nessun dato personale)."""
    now = now or time.time()
    store = NoopStore(db)
    hw = int(state.get(user, "hr_rowid", "0") or 0)
    latest = store.hr_latest_ts()
    sent_ts = int(state.get(user, "hr_sent_ts", "0") or 0)
    return {
        "last_ok_ts": int(state.get(user, "last_ok_ts", "0") or 0),
        "last_attempt_ts": int(state.get(user, "last_attempt_ts", "0") or 0),
        "consecutive_failures": int(state.get(user, "failures", "0") or 0),
        "last_error": state.get(user, "last_error", ""),
        "hr_backlog_rows": store.hr_pending(hw),
        "receiver_hr_newest_age_s": int(now - latest) if latest else None,
        "delivered_hr_newest_age_s": int(now - sent_ts) if sent_ts else None,
        "sent_items": len(state.sent_digests(user)),
    }


def record_cycle(state: BridgeState, user: str, error: str | None, now: float | None = None) -> None:
    now = int(now or time.time())
    state.put(user, "last_attempt_ts", str(now))
    if error is None:
        state.put(user, "last_ok_ts", str(now))
        state.put(user, "failures", "0")
        state.put(user, "last_error", "")
    else:
        state.put(user, "failures", str(int(state.get(user, "failures", "0") or 0) + 1))
        state.put(user, "last_error", error[:200])


def write_status(s: Settings, state: BridgeState) -> None:
    out = {}
    for user, db in noop_databases(s).items():
        try:
            out[user] = user_status(user, db, state)
        except Exception as e:  # noqa: BLE001
            out[user] = {"error": type(e).__name__}
    path = s.heartbeat.parent / "status.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"written": int(time.time()), "users": out}, sort_keys=True))
    tmp.replace(path)


def health_problems(status: dict, interval_min: int, now: float | None = None) -> list[str]:
    """Perché il ponte NON è sano (lista vuota = sano). Guarda il risultato, non solo che
    il ciclo giri: un ponte che gira e fallisce a ogni giro era "healthy" (8-10/12/2026)."""
    now = now or time.time()
    if now - int(status.get("written", 0)) > 3 * interval_min * 60 + 300:
        return ["stato non aggiornato: il ciclo del ponte si è fermato"]
    out = []
    for user, st in (status.get("users") or {}).items():
        if "error" in st:
            out.append(f"{user}: stato illeggibile ({st['error']})")
            continue
        if st.get("consecutive_failures", 0) >= 3:
            out.append(f"{user}: {st['consecutive_failures']} giri consecutivi falliti ({st.get('last_error', '')})")
        ok = st.get("last_ok_ts", 0)
        if ok and now - ok > 6 * 3600:
            out.append(f"{user}: nessun giro riuscito da {int((now - ok) // 3600)} h")
    return out


# ── ciclo ────────────────────────────────────────────────────────────────────

def run_once(s: Settings, state: BridgeState, backoff: dict | None = None, fetch=None) -> dict:
    backoff = {} if backoff is None else backoff
    dbs = noop_databases(s)
    conns = wearables_connections(s, fetch=fetch) if dbs else {}
    results = {}
    for user, db in dbs.items():
        if user not in conns:
            log.info("[%s] database NOOP presente ma connettore Open Wearables non configurato: salto", user)
            continue
        wait_until, failures = backoff.get(user, (0.0, 0))
        if time.time() < wait_until:
            continue
        try:
            results[user] = sync_user(user, db, conns[user], s, state)
            backoff.pop(user, None)
            record_cycle(state, user, None)
            log.info("[%s] inviati a Open Wearables: %d elementi giornalieri/notti/allenamenti, %d punti FC",
                     user, results[user]["units"], results[user]["hr"])
        except DeliveryError as e:
            failures += 1
            record_cycle(state, user, f"{e}")
            pause = min(6 * 3600, s.interval_min * 60 * (2 ** min(failures, 5)))
            backoff[user] = (time.time() + pause, failures)
            log.warning("[%s] invio fallito (%s%s); nuovo tentativo fra %d min",
                        user, e, "" if e.retryable else ", controlla la configurazione", pause // 60)
            results[user] = {"error": str(e)}
        except Exception as e:  # noqa: BLE001 — un utente non deve fermare gli altri
            log.exception("[%s] errore inatteso: %s", user, type(e).__name__)
            record_cycle(state, user, f"{type(e).__name__}: {e}")
            results[user] = {"error": type(e).__name__}
    return results


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--once", action="store_true", help="un solo giro e poi esci")
    p.add_argument("--reset", metavar="UTENTE", help="dimentica cosa è stato inviato per UTENTE e esci")
    p.add_argument("--status", action="store_true", help="stampa lo stato aggregato (JSON) e esci")
    p.add_argument("--health", action="store_true", help="exit 0 se sano, 1 con i motivi su stdout (HEALTHCHECK)")
    p.add_argument("--replay", nargs=2, metavar=("UTENTE", "GIORNI"),
                   help="rimanda a Open Wearables la FC degli ultimi GIORNI e tutte le giornate/allenamenti "
                        "di UTENTE (riconciliazione; idempotente per ID stabili)")
    p.add_argument("--include-sleep", action="store_true",
                   help="con --replay: rimanda anche le notti (Open Wearables le fonde per unione di fasi: "
                        "letto nel codice, NON verificato in produzione)")
    a = p.parse_args(argv)
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = Settings()
    if a.status or a.health:
        try:
            status = json.loads((s.heartbeat.parent / "status.json").read_text())
        except (OSError, ValueError):
            print("stato non disponibile")
            return 1 if a.health else 0
        if a.status:
            print(json.dumps(status, indent=1, sort_keys=True))
            return 0
        problems = health_problems(status, s.interval_min)
        print("; ".join(problems) or "ok")
        return 1 if problems else 0
    state = BridgeState(s.state_path)
    if a.replay:
        user, days = a.replay[0].lower(), max(1, int(a.replay[1]))
        db = noop_databases(s).get(user)
        if db is None:
            log.error("nessun database NOOP per %s", user)
            return 2
        floor = int(time.time()) - days * 86400
        state.put(user, "hr_rowid", str(NoopStore(db).hr_rowid_before(floor)))
        n = state.forget_mutable(user, ("dailyMetric", "workout") + (("sleepSession",) if a.include_sleep else ()))
        log.info("replay per %s: %d impronte dimenticate, FC riletta da %d giorni fa; "
                 "il prossimo giro rimanda tutto (idempotente)", user, n, days)
        return 0
    if a.reset:
        state.reset(a.reset.lower())
        log.info("stato azzerato per %s: il prossimo giro rimanda tutto", a.reset.lower())
        return 0
    backoff: dict = {}
    while True:
        run_once(s, state, backoff)
        try:
            s.heartbeat.parent.mkdir(parents=True, exist_ok=True)
            write_status(s, state)
            s.heartbeat.write_text(str(int(time.time())))
        except OSError:
            pass
        if a.once:
            return 0
        time.sleep(max(1, s.interval_min) * 60)


if __name__ == "__main__":
    sys.exit(main())
