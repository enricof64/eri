#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Wealth snapshot — Wealthfolio → Second Brain (RAG + markdown + WhatsApp).

Modi:
  --weekly            doc `wealth-week-YYYY-WW`: patrimonio netto totale,
                      per conto, variazione vs settimana precedente
                      (stato in markdown/wealth/.wealth-state.json) +
                      one-liner via la rotta push di brain-assist (HMAC, deterministico).
  --monthly [YYYY-MM] doc `wealth-spese-YYYY-MM`: spese del mese per
                      categoria (euristica sui commenti bancari, nessun LLM)
                      + top movimenti. Default: il mese appena concluso.

Solo il profilo del proprietario (i dati finanziari non sono condivisi, come il CRM).
Idempotente: doc_id stabili, il RAG risponde "unchanged" se il contenuto
non cambia; il push WhatsApp parte al massimo una volta per settimana.

Trasporto verso Wealthfolio (il container a volte perde la porta host):
  1. env WEALTHFOLIO_URL
  2. IP del container `wealthfolio_alice` sulla rete docker
  3. fallback: docker exec + nc dentro il container (HTTP/1.0 grezzo)
La password non è nel codice: env WEALTHFOLIO_PASSWORD, poi il file di
segreti kuzu/.wealthfolio-password, poi l'env del container wealthfolio-mcp.
"""
import argparse, calendar, ipaddress, hashlib, hmac, json, os, re, subprocess
import urllib.request, urllib.error
from datetime import date, datetime, timedelta

import _secrets  # noqa: E402  (first: it loads the host file that may set BRAIN_DIR)

# Cartella dell'installazione: BRAIN_DIR, altrimenti quella che contiene scripts/.
BRAIN_DIR    = os.getenv("BRAIN_DIR") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MARKDOWN_DIR = os.path.join(BRAIN_DIR, "markdown")
WEALTH_DIR   = os.path.join(MARKDOWN_DIR, "wealth")
STATE_FILE   = os.path.join(WEALTH_DIR, ".wealth-state.json")
RAG_API      = os.getenv("RAG_API_URL", "http://localhost:8771")
SOURCE       = "wealth"
USER         = _secrets.owner()
SB_ENV       = os.environ.get("SECOND_BRAIN_ENV_FILE", "/etc/second-brain/second_brain.env")
CRON_TOKENS  = os.environ.get("BRAIN_ENV_FILE", "/etc/second-brain/cron-tokens.env")
WF_CONTAINER = _secrets.get("WEALTHFOLIO_CONTAINER") or "wealthfolio"
WF_MCP       = "wealthfolio-mcp"

MESI = ["", "gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
        "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]


def log(msg):
    print(f"[wealth-snapshot] {msg}", flush=True)


def eur(x):
    """Formato italiano: 1.234.567,89"""
    return f"{float(x):,.2f}".replace(",", "§").replace(".", ",").replace("§", ".")


def _env_from_file(path, key):
    try:
        for line in open(path):
            line = line.strip()
            if line.startswith(key + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def _docker(args):
    try:
        return subprocess.run(["docker"] + args, capture_output=True,
                              text=True, timeout=30).stdout.strip()
    except Exception:
        return ""


def wf_password():
    pw = os.getenv("WEALTHFOLIO_PASSWORD", "")
    if pw:
        return pw
    try:
        pw = open(os.path.join(BRAIN_DIR, "kuzu/.wealthfolio-password")).read().strip()
    except OSError:
        pw = ""
    if pw:
        return pw
    out = _docker(["inspect", WF_MCP, "--format",
                   "{{range .Config.Env}}{{println .}}{{end}}"])
    for line in out.splitlines():
        if line.startswith("WEALTHFOLIO_PASSWORD="):
            return line.split("=", 1)[1]
    return ""


# ── Trasporti HTTP verso Wealthfolio ───────────────────────────────────────

class HttpTransport:
    def __init__(self, base):
        self.base = base

    def request(self, method, path, body=None, cookie=""):
        req = urllib.request.Request(self.base + path, method=method)
        req.add_header("Content-Type", "application/json")
        if cookie:
            req.add_header("Cookie", cookie)
        data = json.dumps(body).encode() if body is not None else None
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            return r.status, dict(r.headers), r.read()


class ExecTransport:
    """docker exec + busybox nc: HTTP/1.0 grezzo dentro il container.
    Funziona anche quando il container ha perso rete e porta host."""

    def request(self, method, path, body=None, cookie=""):
        payload = json.dumps(body) if body is not None else ""
        hdrs = [f"{method} {path} HTTP/1.0", "Host: localhost",
                "Content-Type: application/json"]
        if cookie:
            hdrs.append(f"Cookie: {cookie}")
        if payload:
            hdrs.append(f"Content-Length: {len(payload.encode())}")
        raw = ("\r\n".join(hdrs) + "\r\n\r\n" + payload).encode()
        p = subprocess.run(
            ["docker", "exec", "-i", WF_CONTAINER, "sh", "-c",
             "{ cat; sleep 2; } | nc 127.0.0.1 8088"],
            input=raw, capture_output=True, timeout=60)
        resp = p.stdout
        if b"\r\n\r\n" not in resp:
            raise RuntimeError(f"risposta HTTP malformata via exec ({resp[:80]!r})")
        head, _, rbody = resp.partition(b"\r\n\r\n")
        lines = head.decode(errors="replace").split("\r\n")
        status = int(lines[0].split()[1])
        headers = {}
        for ln in lines[1:]:
            if ":" in ln:
                k, v = ln.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        return status, headers, rbody


def container_ip(name):
    """First valid IPv4 of the container, on any of its networks ("" if none).
    Addresses are space-separated in the template: without a separator several
    networks concatenate ("172.25.0.5172.31.0.18")."""
    out = _docker(["inspect", name, "--format",
                   "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}"])
    for tok in (out or "").split():
        try:
            ipaddress.IPv4Address(tok)
            return tok
        except ValueError:
            continue
    return ""


class WFClient:
    def __init__(self):
        self.pw = wf_password()
        if not self.pw:
            raise SystemExit("password Wealthfolio non trovata (env/segreto/mcp)")
        self.cookie = ""
        self.t = self._pick_transport()

    def _pick_transport(self):
        candidates = []
        if os.getenv("WEALTHFOLIO_URL"):
            candidates.append(HttpTransport(os.getenv("WEALTHFOLIO_URL")))
        ip = container_ip(WF_CONTAINER)
        if ip:
            candidates.append(HttpTransport(f"http://{ip}:8088"))
        for t in candidates:
            try:
                self._login(t)
                log(f"trasporto: HTTP {t.base}")
                return t
            except Exception as e:
                log(f"trasporto {t.base} non disponibile: {e}")
        t = ExecTransport()
        self._login(t)
        log("trasporto: docker exec + nc (fallback)")
        return t

    def _login(self, t):
        status, headers, _ = t.request("POST", "/api/v1/auth/login",
                                       {"password": self.pw})
        if status != 200:
            raise RuntimeError(f"login HTTP {status}")
        sc = headers.get("set-cookie") or headers.get("Set-Cookie") or ""
        self.cookie = sc.split(";", 1)[0]
        if not self.cookie:
            raise RuntimeError("login senza cookie di sessione")

    def get(self, path):
        status, _, body = self.t.request("GET", path, cookie=self.cookie)
        if status != 200:
            raise RuntimeError(f"GET {path} → {status}")
        return json.loads(body)

    def post(self, path, payload):
        status, _, body = self.t.request("POST", path, payload, cookie=self.cookie)
        if status != 200:
            raise RuntimeError(f"POST {path} → {status}")
        return json.loads(body)

    def activities(self, date_from, date_to):
        """Tutte le attività nel range (pageSize 50: bug di paginazione
        server-side di Wealthfolio con filtri data, come nel MCP)."""
        out, page = [], 1
        while True:
            raw = self.post("/api/v1/activities/search",
                            {"page": page, "pageSize": 50,
                             "dateFrom": date_from, "dateTo": date_to})
            batch = raw.get("data", []) or []
            out.extend(batch)
            if len(batch) < 50:
                return out
            page += 1


# ── RAG + markdown (stesso formato di eri-brain-ingest) ─────────────────────────

def _md5(t):
    return hashlib.md5(t.encode()).hexdigest()


def _safe_name(s):
    return re.sub(r'[^\w\-. ]', '_', s or '').strip()[:150] or "untitled"


def write_markdown(text, title, doc_id, content_hash):
    os.makedirs(WEALTH_DIR, exist_ok=True)
    path = os.path.join(WEALTH_DIR, f"{_safe_name(title)}--{_md5(doc_id)[:8]}.md")
    fm = ("---\n"
          f"title: {json.dumps(title)}\n"
          f"source: {SOURCE}\n"
          f"doc_id: {json.dumps(doc_id)}\n"
          "file_type: text\n"
          f"user: {USER}\n"
          f"content_hash: {content_hash}\n"
          f"exported: {datetime.now().isoformat()}\n"
          "---\n\n")
    with open(path, "w", encoding="utf-8") as f:
        f.write(fm + text.strip() + "\n")
    log(f"markdown: {path}")


def rag_ingest(text, title, doc_id, content_hash):
    tok = _env_from_file(CRON_TOKENS, "BRAIN_REST_TOKEN")
    req = urllib.request.Request(f"{RAG_API}/v1/ingest", method="POST",
        headers={"Content-Type": "application/json",
                 **({"Authorization": f"Bearer {tok}"} if tok else {})},
        data=json.dumps({"text": text, "source": SOURCE, "title": title,
                         "doc_id": doc_id, "file_type": "text",
                         "user_id": USER, "content_hash": content_hash}).encode())
    with urllib.request.urlopen(req, timeout=120) as r:
        resp = json.load(r)
    log(f"RAG ingest '{doc_id}': {resp}")
    return resp


def publish(text, title, doc_id):
    h = _md5(text)
    write_markdown(text, title, doc_id, h)
    rag_ingest(text, title, doc_id, h)


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(state):
    os.makedirs(WEALTH_DIR, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, STATE_FILE)


# ── Push (brain-assist /v1/internal/push, HMAC — nessun LLM) ─────────────

# brain-assist push endpoint (docker-compose.yml publishes it on 127.0.0.1:8790).
DEFAULT_PUSH_URL = "http://127.0.0.1:8790/v1/internal/push/push"


def push_whatsapp(msg):
    # ERI_PUSH_* first (process environment or SB_HOST_ENV, then the compose env
    # file); the legacy HERMES_PUSH_* names of that file still work.
    url = (_secrets.get("ERI_PUSH_URL") or _env_from_file(SB_ENV, "ERI_PUSH_URL")
           or _env_from_file(SB_ENV, "HERMES_PUSH_URL") or DEFAULT_PUSH_URL)
    secret = _env_from_file(SB_ENV, "ERI_PUSH_SECRET") or _env_from_file(SB_ENV, "HERMES_PUSH_SECRET")
    if not secret:
        log("ATTENZIONE: ERI_PUSH_SECRET non impostato, notifica NON inviata")
        return False
    body = json.dumps({"message": msg}, ensure_ascii=False).encode()
    sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    req = urllib.request.Request(url, method="POST", data=body,
        headers={"Content-Type": "application/json",
                 "X-Hub-Signature-256": f"sha256={sig}"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            resp = r.read().decode()
        log(f"push WhatsApp: {resp}")
        return True
    except Exception as e:
        log(f"push WhatsApp fallito (ignoro): {e}")
        return False


# ── Modo weekly ────────────────────────────────────────────────────────────

def run_weekly(wf):
    today = date.today()
    iso = today.isocalendar()
    week_id = f"{iso[0]}-W{iso[1]:02d}"
    doc_id = f"wealth-week-{week_id}"
    title = f"Patrimonio settimana {week_id}"

    accounts = {a["id"]: a for a in wf.get("/api/v1/accounts")}
    vals = wf.get("/api/v1/valuations/latest") or []
    total = sum(float(v.get("totalValueBase") or 0) for v in vals)
    as_of = max((v.get("valuationDate") or "" for v in vals), default="")

    state = load_state()
    weeks = state.setdefault("weekly", {})
    prev = None
    for wk in sorted(weeks):
        if wk < week_id:
            prev = (wk, weeks[wk].get("total"))
    delta_line = "Variazione vs settimana precedente: n/d (primo snapshot)."
    pct = None
    if prev and prev[1] is not None:
        diff = total - float(prev[1])
        if abs(float(prev[1])) > 1e-9:
            pct = 100.0 * diff / abs(float(prev[1]))
        segno = "+" if diff >= 0 else "−"
        delta_line = (f"Variazione vs settimana {prev[0]}: {segno}€{eur(abs(diff))}"
                      + (f" ({pct:+.2f}%)".replace(".", ",") if pct is not None else ""))

    rows = []
    for v in sorted(vals, key=lambda v: -abs(float(v.get("totalValueBase") or 0))):
        a = accounts.get(v["accountId"]) or {}
        name = a.get("name") or v["accountId"]
        grp = f" [{a.get('group')}]" if a.get("group") else ""
        rows.append(f"- {name}{grp}: €{eur(float(v.get('totalValueBase') or 0))}"
                    f" (al {v.get('valuationDate')})")

    text = "\n".join([
        f"# Patrimonio — settimana {week_id}",
        "",
        f"Snapshot Wealthfolio del {today.isoformat()} "
        f"(valutazioni al {as_of}).",
        "",
        f"**Patrimonio netto totale: €{eur(total)}**",
        "",
        delta_line,
        "",
        "## Per conto",
        *rows,
    ])
    publish(text, title, doc_id)

    weeks[week_id] = {"total": round(total, 2), "date": today.isoformat(),
                      "as_of": as_of}
    # push al massimo una volta per settimana (rilanci idempotenti)
    if state.get("last_push_week") != week_id:
        # niente cifre nel messaggio: finisce su un telefono bloccato e in un messenger di terzi
        msg = "💰 Snapshot patrimonio settimanale pronto: i numeri sono nell'app."
        if push_whatsapp(msg):
            state["last_push_week"] = week_id
    else:
        log(f"push già inviato per {week_id}, salto")
    save_state(state)
    # solo conteggi: l'output dei job finisce nello storico di Healthchecks (ntfy-run), che non e' un archivio finanziario
    log(f"weekly OK — {week_id}, {len(vals)} conti valorizzati")


# ── Modo monthly ───────────────────────────────────────────────────────────

CATEGORIE = [
    ("supermercato",  ["CARREFOUR", "ESSELUNGA", "LIDL", "COOP", "CONAD",
                       "MONOPRIX", "AUCHAN", "FRANPRIX", "LECLERC", "PAM ",
                       "SUPERMERC", "INTERMARCHE", "PENNY"]),
    ("ristorazione",  ["DELIVEROO", "UBER EATS", "JUST EAT", "GLOVO", "RISTOR",
                       "PIZZ", "MCDONALD", "BURGER", "SUSHI", "TRATTORIA",
                       "OSTERIA", "KEBAB", "STARBUCKS", "CAFE", "CAFF"]),
    ("trasporti",     ["SNCF", "TRENITALIA", "ITALO", "RATP", "ATM ", "GTT",
                       "UBER", "FREENOW", "ESSO", "ENI ", "Q8", "TOTAL",
                       "AUTOSTRAD", "TELEPASS", "PARKING", "PARCHEGG", "TAXI"]),
    ("casa",          ["LEROY MERLIN", "IKEA", "BRICO", "OBI ", "CASTORAMA",
                       "MONDO CONVENIENZA", "MAISONS DU MONDE"]),
    ("utenze",        ["ENEL", "EDF", "ENGIE", "IREN", "A2A", "HERA", "TIM ",
                       "VODAFONE", "ILIAD", "FASTWEB", "WINDTRE", "ORANGE",
                       "FREE MOBILE", "GAZ", "ACQUA"]),
    ("salute",        ["FARMAC", "PHARMACIE", "PARAFARM", "OSPEDALE", "CLINIC",
                       "DENTIST", "MEDIC"]),
    ("abbonamenti",   ["NETFLIX", "SPOTIFY", "PRIME", "DISNEY", "YOUTUBE",
                       "APPLE.COM", "GOOGLE", "PATREON", "ABBONAMENTO"]),
    ("shopping",      ["AMAZON", "AMZN", "ZALANDO", "DECATHLON", "ZARA",
                       "H&M", "UNIQLO", "FNAC", "MEDIAWORLD"]),
    ("viaggi",        ["BOOKING", "AIRBNB", "HOTEL", "RYANAIR", "EASYJET",
                       "AIR FRANCE", "ITA AIRWAYS", "LUFTHANSA", "EXPEDIA"]),
    ("prelievi",      ["RETRAIT", "PRELIEVO", "ATM", "WITHDRAWAL CASH"]),
    ("commissioni",   ["FRAIS", "COMMISSION", "COTISATION", "CANONE",
                       "IMPOSTA", "BOLLO"]),
]

SPESE_TYPES = {"WITHDRAWAL", "FEE", "TAX"}


def categoria(act):
    if act.get("activityType") in ("FEE", "TAX"):
        return "commissioni"
    blob = (act.get("comment") or "").upper()
    for cat, kws in CATEGORIE:
        if any(k in blob for k in kws):
            return cat
    return "altro"


def run_monthly(wf, month_arg=None):
    if month_arg:
        y, m = (int(x) for x in month_arg.split("-"))
    else:
        first = date.today().replace(day=1)   # lanciato il giorno 1 →
        last_prev = first - timedelta(days=1) # mese appena concluso
        y, m = last_prev.year, last_prev.month
    ym = f"{y:04d}-{m:02d}"
    d_from = f"{ym}-01"
    d_to = f"{ym}-{calendar.monthrange(y, m)[1]:02d}"
    doc_id = f"wealth-spese-{ym}"
    title = f"Spese {MESI[m]} {y}"

    acts = wf.activities(d_from, d_to)
    spese = [a for a in acts if a.get("activityType") in SPESE_TYPES]

    per_cat = {}
    tot = 0.0
    for a in spese:
        amt = abs(float(a.get("amount") or 0)) + abs(float(a.get("fee") or 0))
        per_cat.setdefault(categoria(a), []).append((amt, a))
        tot += amt

    cat_rows = []
    for cat, items in sorted(per_cat.items(), key=lambda kv: -sum(x[0] for x in kv[1])):
        s = sum(x[0] for x in items)
        cat_rows.append(f"- {cat}: €{eur(s)} ({len(items)} movimenti)")

    top = sorted(((abs(float(a.get("amount") or 0)), a) for a in spese),
                 key=lambda x: -x[0])[:10]
    top_rows = []
    for amt, a in top:
        desc = re.sub(r"\s+", " ", (a.get("comment") or a.get("assetName")
                                    or a.get("activityType") or "")).strip()
        top_rows.append(f"- {(a.get('date') or '')[:10]} — €{eur(amt)} — "
                        f"{a.get('accountName')} — {desc[:100]}")

    entrate = sum(float(a.get("amount") or 0) for a in acts
                  if a.get("activityType") == "DEPOSIT")

    text = "\n".join([
        f"# Spese {MESI[m]} {y}",
        "",
        f"Riepilogo movimenti Wealthfolio {d_from} → {d_to} "
        f"({len(acts)} attività totali, {len(spese)} uscite).",
        "",
        f"**Totale spese: €{eur(tot)}**  —  entrate (depositi): €{eur(entrate)}",
        "",
        "## Per categoria",
        *(cat_rows or ["- nessuna spesa registrata"]),
        "",
        "## Top movimenti",
        *(top_rows or ["- nessun movimento"]),
    ])
    publish(text, title, doc_id)
    log(f"monthly OK — {ym}: {len(spese)} uscite su {len(acts)} attività")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--weekly", action="store_true")
    mode.add_argument("--monthly", nargs="?", const="", metavar="YYYY-MM")
    args = ap.parse_args()

    wf = WFClient()
    if args.weekly:
        run_weekly(wf)
    else:
        run_monthly(wf, args.monthly or None)


if __name__ == "__main__":
    main()
