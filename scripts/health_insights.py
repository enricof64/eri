#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Weekly health-insight job — the curated layer on top of the raw wearables
ingest.

Raw daily metrics (sleep/recovery) already land in RAG via eri-brain-ingest, but
per-day numbers are low-signal for retrieval. This job pulls the last 14 days
of Open-Wearables summaries, computes this-week vs last-week trends, and asks
the LLM to write a short curated digest — notable nights, anomalies, and
correlations with the week's journal — stored as a `health-insight` memory the
Second Brain surfaces in ask_brain. Sources stay thin; synthesis lives here.

DRY_RUN=1 prints the digest and writes nothing.
"""
import glob, hashlib, hmac, json, math, os, re, statistics, urllib.request, urllib.parse
from datetime import date, datetime, timedelta
import _secrets

ERI_BRAIN_API_URL   = "http://localhost:8050"

# Second Brain REST auth: transparently add the bearer token (from
# cron-tokens.env) to every request aimed at eri-brain-api. LLM calls keep
# their own Authorization header.
def _load_rest_token():
    try:
        for line in open(_secrets.ENV_FILE):
            if line.startswith("BRAIN_REST_TOKEN="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""

class _BrainAuth(urllib.request.BaseHandler):
    _tok = _load_rest_token()
    def http_request(self, req):
        if self._tok and req.full_url.startswith(ERI_BRAIN_API_URL) and not req.has_header("Authorization"):
            req.add_header("Authorization", f"Bearer {self._tok}")
        return req
urllib.request.install_opener(urllib.request.build_opener(_BrainAuth))

LLM_URL    = _secrets.llm_chat_url()
LLM_KEY    = _secrets.llm_key()
OWNER      = _secrets.get("WEARABLES_OWNER") or _secrets.owner()
DRY_RUN    = os.getenv("DRY_RUN", "") not in ("", "0")

# Wearables creds live in the Second Brain compose .env — read them from there
# so there's a single source of truth.
_ENV = os.environ.get("SECOND_BRAIN_ENV_FILE", "/etc/second-brain/second_brain.env")
# brain-assist's push endpoint as published by docker-compose.yml
# (SB_BRAIN_ASSIST_PORT, default 127.0.0.1:8790); override with ERI_PUSH_URL.
DEFAULT_PUSH_URL = "http://127.0.0.1:8790/v1/internal/push/push"


def _env(key, default=""):
    v = os.getenv(key)
    if v: return v
    try:
        for ln in open(_ENV):
            if ln.startswith(key + "="):
                return ln.split("=", 1)[1].strip()
    except Exception:
        pass
    return default

OW_URL  = _env("WEARABLES_URL", "http://localhost:8010")
OW_KEY  = _env("WEARABLES_TOKEN")
OW_USER = _env("WEARABLES_USER_ID")


def _get(url, headers):
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def summaries(kind, start, end):
    if not (OW_KEY and OW_USER):
        return []
    qs = urllib.parse.urlencode({"start_date": start, "end_date": end, "limit": 100})
    url = f"{OW_URL}/api/v1/users/{OW_USER}/summaries/{kind}?{qs}"
    try:
        return _get(url, {"X-Open-Wearables-API-Key": OW_KEY}).get("data", []) or []
    except Exception as e:
        print(f"wearables {kind} fetch failed: {e}")
        return []


def _avg(rows, key, sub=None):
    vals = []
    for r in rows:
        v = (r.get(sub) or {}).get(key) if sub else r.get(key)
        if isinstance(v, (int, float)):
            vals.append(v)
    return round(statistics.mean(vals), 1) if vals else None


def week_stats(sleep, recovery):
    return {
        "nights": len(sleep),
        "avg_sleep_min": _avg(sleep, "duration_minutes"),
        "avg_efficiency": _avg(sleep, "efficiency_percent"),
        "avg_deep_min": _avg(sleep, "deep_minutes", sub="stages"),
        "avg_rem_min": _avg(sleep, "rem_minutes", sub="stages"),
        "avg_recovery": _avg(recovery, "recovery_score"),
        "avg_resting_hr": _avg(recovery, "resting_heart_rate_bpm"),
        "avg_hrv_ms": _avg(recovery, "avg_hrv_sdnn_ms"),
    }


def llm(prompt):
    req = urllib.request.Request(LLM_URL, method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {LLM_KEY}"},
        data=json.dumps({"model": _secrets.llm_model(), "max_tokens": 1200, "temperature": 0.2,
                         "chat_template_kwargs": {"enable_thinking": False},
                         "messages": [{"role": "user", "content": prompt}]}).encode())
    with urllib.request.urlopen(req, timeout=180) as r:
        msg = json.load(r)["choices"][0]["message"]
    return (msg.get("content") or msg.get("reasoning_content") or "").strip()


def recent_journal():
    since = (date.today() - timedelta(days=7)).isoformat()
    try:
        url = f"{ERI_BRAIN_API_URL}/v1/journal/?user_id={OWNER}&date_from={since}&limit=30"
        rows = _get(url, {}).get("results", [])
        return "\n".join(f"- {r.get('memory','')}" for r in rows
                         if "health-insight" not in ((r.get('metadata') or {}).get('tags') or []))[:2500]
    except Exception:
        return ""


# --------------------------------------------------------------------------
# CORRELATIONS (last 28 days) — all numbers computed deterministically here;
# the LLM is only allowed to phrase them. Buckets below a minimum size are
# reported verbatim as "dati insufficienti per X" (no fake insights).
# Future input: a nutrition/meals source will join these correlations as an
# additional axis (meals/diet vs sleep & recovery) once its connector lands.
# --------------------------------------------------------------------------
MARKDOWN_DIR = os.getenv("BRAIN_MARKDOWN_DIR") or os.path.join(
    os.getenv("BRAIN_DIR") or os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "markdown")
CORR_DAYS    = 28
MIN_BUCKET   = 10   # honest-gating threshold for luoghi/spostamenti buckets
MIN_WEEKEND  = 6    # weekends only yield ~8 nights in 28d, use a lower bar

_PLACE_RE = re.compile(r"([^,:]+?)\s*\((\d+)\s*min\)")
_COORD_RE = re.compile(r"(-?\d+\.\d+)\s*,\s*(-?\d+\.\d+)")


def _haversine_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 6371 * 2 * math.asin(math.sqrt(h))


def load_places(d_from, d_to):
    """Parse dawarich markdown mirrors → {date: [(key, minutes, coords|None)]}.

    Entries look like "Nome Posto (45min)" or "luogo 48.90,2.31 (12min)"
    (older docs only have raw coords). key = place name, or rounded coords
    for the coord-only form so the same spot clusters together."""
    days = {}
    for path in glob.glob(os.path.join(MARKDOWN_DIR, "dawarich", "Places *.md")):
        m = re.search(r"Places (\d{4}-\d{2}-\d{2})", os.path.basename(path))
        if not m or not (d_from <= m.group(1) <= d_to):
            continue
        try:
            body = open(path, encoding="utf-8").read().split("---")[-1]
        except OSError:
            continue
        entries = []
        for name, mins in _PLACE_RE.findall(body):
            name = name.strip()
            cm = _COORD_RE.search(name)
            coords = (float(cm.group(1)), float(cm.group(2))) if cm else None
            key = f"{round(coords[0], 3)},{round(coords[1], 3)}" if coords else name.lower()
            entries.append((key, int(mins), coords))
        if entries:
            days[m.group(1)] = entries
    return days


def _mean(vals):
    vals = [v for v in vals if isinstance(v, (int, float))]
    return round(statistics.mean(vals), 1) if vals else None


def _metrics_for(dates, sleep_by_d, rec_by_d):
    """Mean sleep/recovery metrics over the given set of night-dates."""
    s = [sleep_by_d[d] for d in dates if d in sleep_by_d]
    r = [rec_by_d[d] for d in dates if d in rec_by_d]
    return {
        "n_notti": len(s),
        "sonno_min": _mean([x.get("duration_minutes") for x in s]),
        "efficienza_pct": _mean([x.get("efficiency_percent") for x in s]),
        "recovery": _mean([x.get("recovery_score") for x in r]),
        "hrv_ms": _mean([x.get("avg_hrv_sdnn_ms") for x in r]),
        "fc_riposo": _mean([x.get("resting_heart_rate_bpm") for x in r]),
    }


def _bedtime_min(s):
    """Bedtime as minutes relative to midnight (23:30 → -30, 00:45 → +45)."""
    ts = s.get("start_time")
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    m = dt.hour * 60 + dt.minute
    return m - 1440 if m > 720 else m


def compute_correlations(sleep_rows, rec_rows):
    """Deterministic 28-day correlation stats. Returns (facts, insufficient):
    facts = {axis: comparison dict} for buckets with enough data,
    insufficient = ["dati insufficienti per X (...)", ...]."""
    sleep_by_d = {(s.get("date") or "")[:10]: s for s in sleep_rows}
    rec_by_d = {(r.get("date") or "")[:10]: r for r in rec_rows}
    all_nights = sorted(set(sleep_by_d) | set(rec_by_d))
    today = date.today()
    d_from = (today - timedelta(days=CORR_DAYS)).isoformat()
    places = load_places(d_from, today.isoformat())
    facts, insufficient = {}, []

    # --- LUOGHI: home vs away nights -------------------------------------
    # home = most frequent place key (weighted by minutes spent there);
    # a day is "away" if the home key never appears — with coords, also if
    # every visited point is >5 km from the home cluster centroid.
    tot = {}
    home_pts = []
    for entries in places.values():
        for key, mins, coords in entries:
            tot[key] = tot.get(key, 0) + mins
    home_key = max(tot, key=tot.get) if tot else None
    if home_key:
        for entries in places.values():
            home_pts += [c for k, _, c in entries if k == home_key and c]
    home_ctr = (statistics.mean(p[0] for p in home_pts),
                statistics.mean(p[1] for p in home_pts)) if home_pts else None

    def is_away(entries):
        if any(k == home_key for k, _, _ in entries):
            return False
        cs = [c for _, _, c in entries if c]
        if home_ctr and cs:
            return all(_haversine_km(home_ctr, c) > 5 for c in cs)
        return True

    # night after day D carries date D+1 in the wearables summaries
    def next_night(d):
        return (date.fromisoformat(d) + timedelta(days=1)).isoformat()

    home_n = [next_night(d) for d, e in places.items() if not is_away(e)]
    away_n = [next_night(d) for d, e in places.items() if is_away(e)]
    hm, am = _metrics_for(home_n, sleep_by_d, rec_by_d), _metrics_for(away_n, sleep_by_d, rec_by_d)
    if hm["n_notti"] >= MIN_BUCKET and am["n_notti"] >= MIN_BUCKET:
        facts["luoghi (notti a casa vs fuori)"] = {"a_casa": hm, "fuori_casa": am}
    else:
        insufficient.append(
            f"dati insufficienti per la correlazione con i LUOGHI "
            f"(notti a casa: {hm['n_notti']}, fuori: {am['n_notti']}, "
            f"giorni Dawarich nella finestra: {len(places)})")

    # --- SPOSTAMENTI: high-movement vs quiet days → next-night metrics ----
    def day_movement(entries):
        distinct = len({k for k, _, _ in entries})
        cs = [c for _, _, c in entries if c]
        km = sum(_haversine_km(cs[i], cs[i + 1]) for i in range(len(cs) - 1)) if len(cs) > 1 else 0
        return distinct, km

    busy, quiet = [], []
    for d, e in places.items():
        distinct, km = day_movement(e)
        (busy if (distinct >= 4 or km > 20) else quiet).append(next_night(d))
    bm, qm = _metrics_for(busy, sleep_by_d, rec_by_d), _metrics_for(quiet, sleep_by_d, rec_by_d)
    if bm["n_notti"] >= MIN_BUCKET and qm["n_notti"] >= MIN_BUCKET:
        facts["spostamenti (notte dopo giornata movimentata vs tranquilla)"] = \
            {"dopo_giornata_movimentata": bm, "dopo_giornata_tranquilla": qm}
    else:
        insufficient.append(
            f"dati insufficienti per la correlazione con gli SPOSTAMENTI "
            f"(notti dopo giorni movimentati: {bm['n_notti']}, tranquilli: {qm['n_notti']})")  # prompt-lang:allow (owner-facing line, appended verbatim, never sent to the model)

    # --- CAMBI DI ABITUDINE: bedtime drift + weekday vs weekend -----------
    bed = {d: _bedtime_min(s) for d, s in sleep_by_d.items() if _bedtime_min(s) is not None}
    if len(bed) >= MIN_BUCKET:
        ds = sorted(bed)
        half = len(ds) // 2
        first, second = [bed[d] for d in ds[:half]], [bed[d] for d in ds[half:]]
        def fmt(m):
            m = round(m); h = (24 + (m // 60)) % 24 if m < 0 else m // 60
            return f"{h:02d}:{abs(m) % 60:02d}"
        facts["orario di addormentamento (drift su 28 giorni)"] = {
            "media_prima_meta": fmt(statistics.mean(first)),
            "media_seconda_meta": fmt(statistics.mean(second)),
            "drift_minuti": round(statistics.mean(second) - statistics.mean(first)),
            "variabilita_dev_std_min": round(statistics.stdev(bed.values())) if len(bed) > 1 else 0,
        }
    else:
        insufficient.append(f"dati insufficienti per il drift dell'orario di sonno ({len(bed)} notti)")

    # weekend nights = those starting Fri or Sat evening → wake-up date Sat/Sun
    wk_end = [d for d in all_nights if date.fromisoformat(d).weekday() in (5, 6)]
    wk_day = [d for d in all_nights if date.fromisoformat(d).weekday() not in (5, 6)]
    wm, dm2 = _metrics_for(wk_end, sleep_by_d, rec_by_d), _metrics_for(wk_day, sleep_by_d, rec_by_d)
    if wm["n_notti"] >= MIN_WEEKEND and dm2["n_notti"] >= MIN_BUCKET:
        facts["settimana vs weekend"] = {"notti_feriali": dm2, "notti_weekend": wm}
    else:
        insufficient.append(
            f"dati insufficienti per il confronto settimana/weekend "
            f"(feriali: {dm2['n_notti']}, weekend: {wm['n_notti']})")

    return facts, insufficient


# The owner-facing language is the person's, never a hard-coded one: set HEALTH_INSIGHTS_LANGUAGE
# (e.g. «Italian», «French») in the host env file, or leave it empty for «the language of the notes».
_LANG = os.getenv("HEALTH_INSIGHTS_LANGUAGE", "").strip()
LANG_RULE = (f"Write in {_LANG}." if _LANG
             else "Write in the language of the person's own notes (English if there are none).")


def correlations_text(facts, insufficient):
    """3-5 short bullets in the person's language. Numbers come from `facts`; the LLM only
    phrases them. Insufficient axes are appended verbatim, never invented."""
    bullets = []
    if facts:
        prompt = (
            "You are a concise health coach. Turn these ALREADY COMPUTED comparisons "
            f"(last 28 days) into 2-4 short bullets, one per comparison. {LANG_RULE} "
            "USE ONLY the numbers given: do not invent any and do not compute new ones. "
            "Quote the key values (sleep in hours/minutes, recovery, HRV). If a "
            "difference is small, say so explicitly. Only the bullets, each starting "
            "with '- ', no preamble and no extra markdown.\n\n"
            f"COMPARISONS: {json.dumps(facts, ensure_ascii=False)}")
        try:
            out = llm(prompt)
            bullets += [ln.strip() for ln in out.splitlines() if ln.strip().startswith("-")]
        except Exception as e:
            print(f"correlations llm failed: {e}")
    bullets += [f"- {msg}" for msg in insufficient]
    return "\n".join(bullets[:6])


def push_whatsapp(msg):
    """Deterministic HMAC one-liner via the push route (brain-assist
    /v1/internal/push, same payload/signature as wealth-snapshot.py)."""
    # ERI_PUSH_* first; HERMES_PUSH_* still read so existing env files keep working.
    url = _env("ERI_PUSH_URL") or _env("HERMES_PUSH_URL") or DEFAULT_PUSH_URL
    secret = _env("ERI_PUSH_SECRET") or _env("HERMES_PUSH_SECRET")
    if not secret:
        print("health_insights: WARNING ERI_PUSH_SECRET (or HERMES_PUSH_SECRET) not set: "
              "the notification is NOT sent"); return
    body = json.dumps({"message": msg}, ensure_ascii=False).encode()
    sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    req = urllib.request.Request(url, method="POST", data=body,
        headers={"Content-Type": "application/json",
                 "X-Hub-Signature-256": f"sha256={sig}"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            print(f"health_insights: whatsapp push → {r.read().decode()[:200]}")
    except Exception as e:
        print(f"health_insights: WARNING push to {url} failed, notification lost: {e} "
              "(set ERI_PUSH_URL to the brain-assist /v1/internal/push/push endpoint)")


def api_post(path, payload):
    req = urllib.request.Request(f"{ERI_BRAIN_API_URL}{path}", method="POST",
        headers={"Content-Type": "application/json"}, data=json.dumps(payload).encode())
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def main():
    if not (OW_KEY and OW_USER):
        print("health_insights: WEARABLES_TOKEN/USER_ID not set, skip"); return
    today = date.today()
    d28 = (today - timedelta(days=CORR_DAYS)).isoformat()
    d14 = (today - timedelta(days=14)).isoformat()
    d7 = (today - timedelta(days=7)).isoformat()
    end = today.isoformat()

    sleep28 = summaries("sleep", d28, end)
    rec28 = summaries("recovery", d28, end)

    def in_win(rows, lo):
        return [r for r in rows if (r.get("date") or "")[:10] >= lo]

    sleep_all, rec_all = in_win(sleep28, d14), in_win(rec28, d14)
    if not sleep_all and not rec_all:
        print("health_insights: no wearable data in window, skip"); return

    def in_week(rows, lo, hi):
        return [r for r in rows if lo <= (r.get("date") or "")[:10] < hi]

    this_w = week_stats(in_week(sleep_all, d7, end), in_week(rec_all, d7, end))
    prev_w = week_stats(in_week(sleep_all, d14, d7), in_week(rec_all, d14, d7))
    journal = recent_journal()

    prompt = (
        "You are a concise personal health coach. Write a SHORT weekly health digest "
        f"for {OWNER} (week ending {end}), in the third person, 4-6 sentences. Cover: "
        "overall sleep & recovery trend vs the previous week, the most notable night(s), "
        "any anomaly worth attention (e.g. low recovery, elevated resting HR, depressed HRV, "
        "short/inefficient sleep), and — if the journal hints at it — a plausible correlation "
        f"with the week's events. Be specific with numbers. {LANG_RULE} No preamble, no markdown headers.\n\n"
        f"THIS WEEK: {json.dumps(this_w)}\n"
        f"PREVIOUS WEEK: {json.dumps(prev_w)}\n"
        f"JOURNAL (last 7 days):\n{journal or '(none)'}"
    )
    digest = llm(prompt)
    if not digest:
        print("health_insights: empty digest, skip"); return

    # correlations over the full 28-day window (numbers computed in Python)
    corr_facts, corr_missing = compute_correlations(sleep28, rec28)
    corr = correlations_text(corr_facts, corr_missing)

    text = f"Weekly health digest (week ending {end}): {digest}"
    if corr:
        text += f"\n\nCorrelazioni (ultimi 28 giorni):\n{corr}"

    # 2-3 line WhatsApp summary — deterministic, no LLM
    def _h(m): return f"{int(m)//60}h{int(m)%60:02d}m" if m else "?"
    wa = [f"📊 Report salute settimanale ({end}):",
          f"sonno medio {_h(this_w['avg_sleep_min'])} (prec. {_h(prev_w['avg_sleep_min'])}), "
          f"recovery {this_w['avg_recovery'] or '?'} (prec. {prev_w['avg_recovery'] or '?'}), "
          f"HRV {this_w['avg_hrv_ms'] or '?'}ms"]
    first_corr = next((ln[2:] for ln in corr.splitlines() if ln.startswith("- ")), "")
    wa.append(first_corr if first_corr else "correlazioni: dati insufficienti")
    wa_msg = "\n".join(wa[:3])

    if DRY_RUN:
        print("[dry-run]\n" + text + "\n\n[dry-run whatsapp]\n" + wa_msg); return

    api_post("/v1/memories/", {
        "messages": [{"role": "user", "content": text}],
        "user_id": OWNER, "infer": False,
        "category": "health", "tags": ["health-insight", "weekly"],
        "metadata": {"source_ui": "health-insights"}})
    print(f"health_insights: digest saved for week ending {end}")
    push_whatsapp(wa_msg)


def _cron_push(job, rc, t0):
    import time as _t
    try:
        now = int(_t.time()); dur = now - t0; pg = "http://127.0.0.1:9091"
        urllib.request.urlopen(urllib.request.Request(
            f"{pg}/metrics/job/{os.getenv('CRON_METRICS_JOB', 'cron_eri')}/instance/{job}",
            data=f"cron_exit_code {rc}\ncron_duration_seconds {dur}\ncron_last_run_timestamp {now}\n".encode(),
            method="POST"), timeout=5)
        if rc == 0:
            urllib.request.urlopen(urllib.request.Request(
                f"{pg}/metrics/job/{os.getenv('CRON_METRICS_JOB', 'cron_eri')}_ok/instance/{job}",
                data=f"cron_last_success_timestamp {now}\n".encode(), method="POST"), timeout=5)
    except Exception:
        pass


if __name__ == "__main__":
    import time as _time; _t0 = int(_time.time()); _rc = 1
    try:
        main(); _rc = 0
    finally:
        _cron_push("second_brain_health_insights", _rc, _t0)
