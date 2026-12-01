# SPDX-License-Identifier: AGPL-3.0-only
"""Traduzione NOOP PUSH_PROTOCOL 1.0 → payload «Mobile SDK» di Open Wearables.

Funzioni pure, senza I/O: ricevono le righe così come noop_sync le conserva
(`key` e `data` già decodificati dal JSON) e restituiscono dizionari pronti per
`POST /api/v1/sdk/users/{user_id}/sync`.

Scelte che contano (e perché):

* **provider "google"**: Open Wearables accetta sull'endpoint SDK solo
  apple/samsung/google. I tipi Health Connect (`HEART_RATE`, `RESTING_HEART_RATE`,
  `HEART_RATE_VARIABILITY` → RMSSD, …) sono quelli che descrivono meglio i dati
  WHOOP: l'HRV di NOOP (`avgHrv`) è RMSSD, come quella di Health Connect.
  L'origine vera resta leggibile in `source` (appId `com.noop`, device WHOOP).
* **Valori notturni ancorati alle 04:00 locali del giorno**: NOOP chiude la
  notte sul giorno del risveglio; le 04:00 cadono quasi sempre dentro il sonno,
  quindi Open Wearables le conta nelle medie fisiologiche del sonno. Un'ancora
  FISSA (non il centro della sessione) rende il re-invio idempotente: Open
  Wearables fa upsert su (sorgente, tipo, istante), e un'ancora che si sposta
  lascerebbe un doppione.
* **Passi alle 12:00 locali**: lontano dalla mezzanotte, così il giorno non
  scivola su quello prima convertendo in UTC.
* **ID stabili**: ogni elemento ha un `id` derivato dalla chiave naturale NOOP
  (sourceId, deviceId, stream, chiave), quindi due invii dello stesso dato
  portano lo stesso identificativo.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

PROVIDER = "google"
SDK_VERSION = "noop-bridge/1"
APP_ID = "com.noop"

# Tipi di allenamento che Open Wearables riconosce sull'endpoint SDK
# (SDKWorkoutType). Fuori da questo elenco si manda "other" e il nome WHOOP
# originale finisce nel titolo.
OW_WORKOUT_TYPES = frozenset("""
walking running cycling elliptical stair_climbing jump_rope core_training
functional_strength_training strength_training cross_training mixed_cardio hiit
flexibility cooldown barre yoga pilates baseball basketball cricket handball
hockey lacrosse rugby soccer softball volleyball badminton pickleball racquetball
squash table_tennis tennis climbing equestrian golf hiking skating rowing sailing
surfing swimming boxing kickboxing martial_arts tai_chi wrestling fencing
gymnastics dance boot_camp calisthenics ice_hockey ice_skating paddling
rock_climbing rowing_machine running_treadmill skiing snowboarding snowshoeing
stretching weightlifting cycling_stationary swimming_pool swimming_open_water
downhill_skiing cross_country_skiing other
""".split())

# Nomi di sport WHOOP/NOOP che non coincidono con un tipo Open Wearables.
SPORT_SYNONYMS = {
    "run": "running", "jog": "running", "jogging": "running", "treadmill": "running_treadmill",
    "walk": "walking", "bike": "cycling", "biking": "cycling", "spin": "cycling_stationary",
    "spinning": "cycling_stationary", "indoor_cycling": "cycling_stationary",
    "functional_fitness": "functional_strength_training", "crossfit": "cross_training",
    "powerlifting": "weightlifting", "weight_training": "weightlifting",
    "strength_trainer": "strength_training", "swim": "swimming", "hike": "hiking",
    "hiking_rucking": "hiking", "rucking": "hiking", "padel": "racquetball",
    "football": "soccer", "meditation": "flexibility", "mobility": "stretching",
    "dancing": "dance", "row": "rowing", "rowing_ergometer": "rowing_machine",
    "elliptical_trainer": "elliptical", "stairmaster": "stair_climbing",
    "jiu_jitsu": "martial_arts", "mma": "martial_arts", "spikeball": "other",
}

# Nomi delle fasi in stagesJSON (SleepWindowReclip/SleepStageTotals) → SleepPhase.
STAGE_MAP = {"wake": "awake", "awake": "awake", "light": "light", "deep": "deep",
             "rem": "rem", "sws": "deep", "core": "light"}


def stable_id(*parts) -> str:
    """Identificativo deterministico e opaco (non espone gli ID NOOP)."""
    raw = "\x1f".join(json.dumps(p, sort_keys=True, separators=(",", ":")) for p in parts)
    return "noop-" + hashlib.sha256(raw.encode()).hexdigest()[:32]


def digest(obj) -> str:
    """Impronta canonica di un payload, per capire se è cambiato dall'ultimo invio."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _iso(ts: int | float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def zone_offset(ts: int | float, tz: ZoneInfo) -> str:
    off = datetime.fromtimestamp(ts, tz=tz).utcoffset() or timedelta(0)
    minutes = int(off.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    minutes = abs(minutes)
    return f"{sign}{minutes // 60:02d}:{minutes % 60:02d}"


def local_ts(day: str, at: time, tz: ZoneInfo) -> int:
    d = date.fromisoformat(day)
    return int(datetime.combine(d, at, tzinfo=tz).timestamp())


def source_info(device_id: str) -> dict:
    """Stessa sorgente per ogni elemento: Open Wearables raggruppa per dispositivo,
    quindi tutto ciò che arriva da NOOP finisce in una sola «data source»."""
    return {
        "appId": APP_ID,
        "name": "NOOP",
        "deviceId": device_id,
        "deviceName": "WHOOP",
        "deviceManufacturer": "WHOOP",
        "deviceModel": "WHOOP (NOOP)",
        "deviceType": "fitness_band",
        "recordingMethod": "automatic",
    }


def _finite(v) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def _metric(rid: str, mtype: str, ts: int, value: float, unit: str, device_id: str, tz: ZoneInfo,
            end_ts: int | None = None) -> dict:
    return {
        "id": rid,
        "type": mtype,
        "startDate": _iso(ts),
        "endDate": _iso(end_ts if end_ts is not None else ts),
        "zoneOffset": zone_offset(ts, tz),
        "source": source_info(device_id),
        "value": round(value, 3),
        "unit": unit,
    }


# (campo dailyMetric, tipo Health Connect, unità, vincoli plausibili)
NIGHTLY_FIELDS = (
    ("restingHr", "RESTING_HEART_RATE", "bpm", (20, 250)),
    ("avgHrv", "HEART_RATE_VARIABILITY", "ms", (1, 500)),
    ("spo2Pct", "OXYGEN_SATURATION", "%", (50, 100)),
    ("respRateBpm", "RESPIRATORY_RATE", "count/min", (3, 60)),
)


def daily_metric_records(source_id: str, device_id: str, key: dict, data: dict, tz: ZoneInfo) -> list[dict]:
    """Una riga `dailyMetric` → misure puntuali Open Wearables.

    Non si inviano: recovery e strain (punteggi WHOOP senza un tipo
    corrispondente in Open Wearables), skinTempDevC (è uno scarto, non una
    temperatura), activeKcalEst (stima da sola frequenza cardiaca dell'intera
    giornata: in Open Wearables finirebbe come energia «attiva»).
    """
    day = key.get("day")
    if not isinstance(day, str):
        return []
    try:
        night = local_ts(day, time(4, 0), tz)
        noon = local_ts(day, time(12, 0), tz)
    except ValueError:
        return []
    out = []
    for field, mtype, unit, (lo, hi) in NIGHTLY_FIELDS:
        v = _finite(data.get(field))
        if v is None or not lo <= v <= hi:
            continue
        rid = stable_id(source_id, device_id, "dailyMetric", key, field)
        out.append(_metric(rid, mtype, night, v, unit, device_id, tz))
    steps = _finite(data.get("steps"))
    if steps is not None and steps >= 0:
        rid = stable_id(source_id, device_id, "dailyMetric", key, "steps")
        out.append(_metric(rid, "STEP_COUNT", noon, int(steps), "count", device_id, tz))
    return out


def parse_stages(stages_json, start_ts: int, end_ts: int) -> list[tuple[str, int, int]]:
    """stagesJSON (`[{start,end,stage}]`, secondi Unix) → [(fase, inizio, fine)].

    Segmenti senza tempi (il formato `{stage,min}` dei dati demo), fasi
    sconosciute o fuori dalla sessione vengono scartati; un JSON illeggibile
    vale come «nessuna fase».
    """
    if not isinstance(stages_json, str) or not stages_json.strip():
        return []
    try:
        arr = json.loads(stages_json)
    except ValueError:
        return []
    if not isinstance(arr, list):
        return []
    out = []
    for seg in arr:
        if not isinstance(seg, dict):
            continue
        phase = STAGE_MAP.get(str(seg.get("stage", "")).strip().lower())
        s, e = _finite(seg.get("start")), _finite(seg.get("end"))
        if phase is None or s is None or e is None:
            continue
        s, e = max(int(s), start_ts), min(int(e), end_ts)
        if e > s:
            out.append((phase, s, e))
    out.sort(key=lambda x: (x[1], x[2]))
    return out


def sleep_records(source_id: str, device_id: str, key: dict, data: dict, tz: ZoneInfo) -> list[dict]:
    """Una `sleepSession` → segmenti di sonno Open Wearables.

    Un segmento `in_bed` copre la sessione (con l'inizio corretto a mano se
    l'utente lo ha modificato), poi una voce per ogni fase. Senza fasi si manda
    un unico `sleeping`, così la notte compare comunque.
    """
    start, end = _finite(key.get("startTs")), _finite(data.get("endTs"))
    if start is None or end is None:
        return []
    adjusted = _finite(data.get("startTsAdjusted"))
    start = int(adjusted if adjusted is not None and adjusted < end else start)
    end = int(end)
    if end <= start:
        return []
    src = source_info(device_id)

    def rec(i, phase, s, e):
        return {
            "id": stable_id(source_id, device_id, "sleepSession", key, i),
            "parentId": stable_id(source_id, device_id, "sleepSession", key),
            "stage": phase,
            "startDate": _iso(s),
            "endDate": _iso(e),
            "zoneOffset": zone_offset(s, tz),
            "source": src,
        }

    stages = parse_stages(data.get("stagesJSON"), start, end) or [("sleeping", start, end)]
    return [rec("in_bed", "in_bed", start, end)] + [rec(i, p, s, e) for i, (p, s, e) in enumerate(stages)]


def workout_type(sport) -> str:
    name = str(sport or "").strip().lower().replace("-", "_").replace("/", "_").replace(" ", "_")
    while "__" in name:
        name = name.replace("__", "_")
    name = SPORT_SYNONYMS.get(name, name)
    return name if name in OW_WORKOUT_TYPES else "other"


def workout_item(source_id: str, device_id: str, key: dict, data: dict, tz: ZoneInfo) -> dict | None:
    start, end = _finite(key.get("startTs")), _finite(data.get("endTs"))
    if start is None or end is None or end <= start:
        return None
    start, end = int(start), int(end)
    values = []

    def stat(t, v, unit):
        f = _finite(v)
        if f is not None and f >= 0:
            values.append({"type": t, "unit": unit, "value": round(f, 3)})

    duration = _finite(data.get("durationS"))
    stat("duration", duration if duration is not None else end - start, "s")
    stat("totalCalories", data.get("energyKcal"), "kcal")
    stat("averageHeartRate", data.get("avgHr"), "bpm")
    stat("maxHeartRate", data.get("maxHr"), "bpm")
    stat("distance", data.get("distanceM"), "m")
    stat("stepCount", data.get("steps"), "count")
    sport = str(key.get("sport") or "")
    notes = data.get("notes") if isinstance(data.get("notes"), str) else None
    return {
        "id": stable_id(source_id, device_id, "workout", key),
        "type": workout_type(sport),
        "startDate": _iso(start),
        "endDate": _iso(end),
        "zoneOffset": zone_offset(start, tz),
        "source": source_info(device_id),
        "title": sport or None,
        "notes": notes,
        "values": values,
    }


def heart_rate_records(source_id: str, device_id: str, buckets: list[tuple[int, float]], bucket_s: int,
                       tz: ZoneInfo) -> list[dict]:
    """[(inizio secchio, bpm medio)] → misure HEART_RATE.

    Con `bucket_s` = 0 ogni campione resta com'è (un secchio per secondo).
    L'ID dipende solo dall'istante: un secchio ricalcolato con più campioni
    sovrascrive quello vecchio invece di aggiungersi.
    """
    out = []
    for ts, bpm in buckets:
        v = _finite(bpm)
        if v is None or not 20 <= v <= 250:
            continue
        rid = stable_id(source_id, device_id, "hrSample", bucket_s, ts)
        out.append(_metric(rid, "HEART_RATE", int(ts), round(v, 1), "bpm", device_id, tz))
    return out


def sync_request(records=(), sleep=(), workouts=(), now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    return {
        "provider": PROVIDER,
        "sdkVersion": SDK_VERSION,
        "syncTimestamp": now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "data": {"records": list(records), "sleep": list(sleep), "workouts": list(workouts)},
    }
