"""Il manuale di salute di ERI Health: `cerca_manuale_salute`.

Una base di conoscenza locale (esami del sangue, integratori con dosi, limiti
e interazioni, sonno, HRV e recupero, allenamento, nutrizione, sintomi e
segnali d'allarme, accesso alle cure in Italia e Francia) in SQLite con
FTS5/BM25, più embeddings opzionali (endpoint OpenAI-compatibile, es. LiteLLM
`eri-embed` locale) in ricerca ibrida. Stesso motore del manuale di ERI Chef.

- Il seme curato (data/manuale/*.md, testo nostro in italiano, MIT) è nel
  pacchetto: se il DB manca o il seme è cambiato viene (re)ingerito al primo
  uso, quindi il servizio funziona con il solo seme e senza rete.
- Le fonti scaricabili (MedlinePlus, NIH ODS, NHS se c'è la chiave) e gli
  embeddings li aggiunge `python -m health_agent.build_manuale`.
- Ogni passaggio porta fonte + licenza + URL: il modello li deve citare.
- Nessun dato personale entra qui: è sapere generale, uguale per tutti.
"""
from __future__ import annotations

import array
import hashlib
import logging
import math
import os
import re
import sqlite3
import tempfile
import threading
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import httpx
from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse

log = logging.getLogger("health-agent.sapere")

PKG_DATA = Path(__file__).resolve().parent / "data"
SEED_DIR = PKG_DATA / "manuale"
MAX_CHARS = 3800
SCHEMA_VERSION = "1"


def testo(s: str) -> PlainTextResponse:
    """Come app._text (non importabile da qui senza import circolare)."""
    s = s.strip()
    if len(s) > MAX_CHARS:
        s = s[:MAX_CHARS - 60].rstrip() + "\n… (tagliato: chiedi una parte sola)"
    return PlainTextResponse(s)


# ── cartella dati ────────────────────────────────────────────────────────────

def data_dir() -> Path:
    """HEALTH_DATA_DIR (default /data, volume in compose). Se non è scrivibile
    (sviluppo, test) si ripiega su una cartella temporanea: il seme basta."""
    want = Path(os.environ.get("HEALTH_DATA_DIR", "/data").strip() or "/data")
    try:
        want.mkdir(parents=True, exist_ok=True)
        probe = want / ".scrivibile"
        probe.write_text("ok")
        probe.unlink()
        return want
    except OSError:
        alt = Path(tempfile.gettempdir()) / "health-data"
        alt.mkdir(parents=True, exist_ok=True)
        log.warning("HEALTH_DATA_DIR %s non scrivibile: uso %s (si perde a ogni riavvio)", want, alt)
        return alt


# ── testo → radici ───────────────────────────────────────────────────────────

def fold(s: str) -> str:
    """minuscolo, senza accenti, apostrofi → spazio (l'acqua → l acqua)."""
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[’'`´]", " ", s)


TOKEN_RX = re.compile(r"[a-z0-9]+")

STOP = set("""
il lo la i gli le un uno una di a da in con su per tra fra e ed o od ma se che chi cui non piu meno come
del dello della dei degli delle al allo alla ai agli alle dal dallo dalla dai dagli dalle nel nello nella
nei negli nelle sul sullo sulla sui sugli sulle col coi l d c s si ci ne mi ti vi
e sono era essere ha hanno ho avere fa fare quanto quanta quanti quante quale quali quando dove perche
cosa come mio mia miei mie tuo tua suo sua nostro questo questa questi queste quello quella molto poco
ogni anche gia ancora solo bisogna serve servono devo posso voglio
the a an of to in on for and or with is are how what at by from it be do does should
""".split())

# Desinenze italiane, dalla più lunga: radice minima 3 lettere. Non è uno
# stemmer completo (Snowball), basta a far incontrare cottura/cotture,
# uovo/uova, pomodori/pomodoro, salare/salatura con la ricerca per prefisso.
SUFFIXES = ("azioni", "azione", "amenti", "amento", "imenti", "imento", "mente", "ature", "atura",
            "ziona", "zioni", "zione", "ioni", "ione", "ita", "ose", "osa", "oso", "osi",
            "ate", "ati", "ato", "ata", "ite", "iti", "ito", "ita", "ute", "uti", "uto", "uta",
            "are", "ere", "ire", "che", "chi", "ghe", "ghi", "he", "hi",
            "a", "e", "i", "o")


def stem(tok: str) -> str:
    if tok.isdigit() or len(tok) <= 3:
        return tok
    for suf in SUFFIXES:
        if tok.endswith(suf) and len(tok) - len(suf) >= 3:
            return tok[:-len(suf)]
    return tok


def tokens(text: str) -> List[str]:
    return [t for t in TOKEN_RX.findall(fold(text)) if t not in STOP]


def stems(text: str) -> List[str]:
    return [stem(t) for t in tokens(text)]


# Gruppi di sinonimi (frasi intere, italiano + inglese). Una frase della
# domanda che compare in un gruppo porta con sé le altre come alternative.
SYNONYMS: List[List[str]] = [
    ["vitamina d", "colecalciferolo", "25 oh", "calcifediolo", "vitamin d", "vitamine d"],
    ["vitamina b12", "b12", "cobalamina", "cianocobalamina", "vitamin b12"],
    ["ferro", "ferritina", "sideremia", "iron", "anemia sideropenica", "carenza di ferro"],
    ["magnesio", "magnesium"],
    ["omega 3", "olio di pesce", "epa", "dha", "fish oil"],
    ["creatina", "creatine"],
    ["zinco", "zinc"],
    ["melatonina", "melatonin", "jet lag"],
    ["caffeina", "caffe", "caffeine"],
    ["proteine", "protein", "whey", "siero di latte"],
    ["folati", "acido folico", "folate", "folic acid"],
    ["integratore", "integratori", "supplemento", "supplement", "complement alimentaire"],
    ["dose massima", "limite massimo", "upper limit", "ul", "livello massimo tollerabile", "tossicita"],
    ["interazione", "interazioni", "interaction", "interactions", "insieme a"],
    ["esami del sangue", "analisi del sangue", "esami", "analisi", "blood test", "prise de sang", "bilan sanguin"],
    ["emocromo", "esame emocromocitometrico", "globuli", "hemogramme", "nfs", "cbc"],
    ["colesterolo", "ldl", "hdl", "lipidi", "dislipidemia", "cholesterol", "trigliceridi"],
    ["glicemia", "glucosio", "zucchero nel sangue", "diabete", "prediabete", "hba1c", "emoglobina glicata"],
    ["tiroide", "tsh", "ipotiroidismo", "ipertiroidismo", "thyroid", "ft4"],
    ["fegato", "transaminasi", "ast", "alt", "ggt", "liver", "epatico"],
    ["rene", "reni", "creatinina", "egfr", "filtrato", "kidney", "renale"],
    ["pcr", "proteina c reattiva", "infiammazione", "crp", "ves"],
    ["sonno", "dormire", "insonnia", "sleep", "riposo notturno", "addormentarsi"],
    ["hrv", "variabilita della frequenza cardiaca", "rmssd", "heart rate variability"],
    ["frequenza cardiaca a riposo", "fc a riposo", "battito a riposo", "resting heart rate", "rhr"],
    ["recovery", "recupero", "readiness"],
    ["strain", "carico", "carico di allenamento", "training load", "sforzo"],
    ["allenamento", "esercizio", "sport", "workout", "training", "attivita fisica"],
    ["zona 2", "aerobico", "cardio", "endurance", "resistenza"],
    ["forza", "pesi", "palestra", "ipertrofia", "strength", "muscoli"],
    ["dieta", "alimentazione", "nutrizione", "mangiare", "diet", "nutrition"],
    ["fibre", "fibra", "fiber", "fibre alimentari"],
    ["sale", "sodio", "salt", "sodium"],
    ["alcol", "alcool", "vino", "birra", "alcohol"],
    ["pressione", "ipertensione", "pressione alta", "blood pressure", "hypertension"],
    ["febbre", "temperatura", "fever", "fievre"],
    ["mal di gola", "faringite", "tonsillite", "sore throat", "angine"],
    ["tosse", "cough", "toux", "bronchite"],
    ["raffreddore", "naso chiuso", "rinite", "cold", "rhume"],
    ["influenza", "flu", "grippe", "covid", "sindrome influenzale"],
    ["mal di testa", "cefalea", "emicrania", "headache", "migraine"],
    ["mal di pancia", "dolore addominale", "gastroenterite", "diarrea", "vomito", "nausea"],
    ["cistite", "infezione urinaria", "bruciore urinare", "uti"],
    ["mal di schiena", "lombalgia", "back pain", "sciatica"],
    ["dolore al petto", "dolore toracico", "infarto", "chest pain"],
    ["ictus", "stroke", "avc", "be fast"],
    ["emergenza", "pronto soccorso", "112", "118", "samu", "15", "urgenze"],
    ["paracetamolo", "tachipirina", "doliprane", "acetaminophen"],
    ["ibuprofene", "fans", "antinfiammatorio", "moment", "nurofen", "advil"],
    ["medico di base", "medico di famiglia", "medecin traitant", "mmg", "guardia medica"],
    ["gravidanza", "incinta", "pregnancy", "grossesse"],
    ["stress", "ansia", "anxiety", "burnout"],
    ["peso", "dimagrire", "perdere peso", "obesita", "bmi", "weight loss"],
    ["idratazione", "acqua", "bere", "hydration", "disidratazione"],
]


def _phrase_stems(p: str) -> Tuple[str, ...]:
    return tuple(stems(p))


_SYN_INDEX: Optional[List[Tuple[Tuple[str, ...], List[Tuple[str, ...]]]]] = None


def _syn_index() -> List[Tuple[Tuple[str, ...], List[Tuple[str, ...]]]]:
    global _SYN_INDEX
    if _SYN_INDEX is None:
        out = []
        for group in SYNONYMS:
            alts = [s for s in (_phrase_stems(p) for p in group) if s]
            for a in alts:
                out.append((a, alts))
        out.sort(key=lambda x: -len(x[0]))          # frasi lunghe prima
        _SYN_INDEX = out
    return _SYN_INDEX


Concept = List[Tuple[str, ...]]    # alternative; ogni alternativa = radici tutte richieste


def concepts(q: str) -> List[Concept]:
    """La domanda divisa in concetti: ogni concetto ha delle alternative
    (la parola stessa e i suoi sinonimi), ogni alternativa è una o più radici."""
    st = stems(q)
    out: List[Concept] = []
    i = 0
    while i < len(st):
        hit = None
        for phrase, alts in _syn_index():
            n = len(phrase)
            if tuple(st[i:i + n]) == phrase:
                hit = (n, alts)
                break
        if hit:
            n, alts = hit
            out.append(list(dict.fromkeys(alts)))
            # le parole di una frase multi-parola valgono anche da sole
            if n > 1:
                out.extend([[(w,)] for w in st[i:i + n] if len(w) >= 4])
            i += n
        else:
            out.append([(st[i],)])
            i += 1
    # niente concetti doppi
    seen, uniq = set(), []
    for c in out:
        k = tuple(sorted(c))
        if k not in seen:
            seen.add(k)
            uniq.append(c)
    return uniq


# Radici corte cercate esatte: «sal*» troverebbe anche salmone, salsa, salvia.
PREFIX_MIN = 5


def _prefix(s: str) -> bool:
    return len(s) >= PREFIX_MIN and not s.isdigit()


def _fts_term(s: str) -> str:
    s = s.replace('"', "")
    return f'"{s}"*' if _prefix(s) else f'"{s}"'


def fts_query(cs: Sequence[Concept]) -> str:
    alts = []
    for c in cs:
        for alt in c:
            if len(alt) == 1:
                alts.append(_fts_term(alt[0]))
            else:
                alts.append("(" + " AND ".join(_fts_term(w) for w in alt) + ")")
    return " OR ".join(dict.fromkeys(alts))


def _alt_in(alt: Tuple[str, ...], words: Sequence[str]) -> bool:
    # prefisso sì, ma con al massimo 2 lettere in più: «salmon» non deve
    # coprire «salmonell»
    return all(any((w.startswith(a) and len(w) - len(a) <= 2) if _prefix(a) else w == a for w in words)
               for a in alt)


def coverage(cs: Sequence[Concept], words: Sequence[str]) -> int:
    return sum(1 for c in cs if any(_alt_in(a, words) for a in c))


# ── seme e chunk ─────────────────────────────────────────────────────────────

META_KEYS = {"fonte": "source", "licenza": "license", "url": "url", "tag": "tags"}


def parse_seed(path: Path) -> List[Dict[str, str]]:
    """Un file .md: front matter (fonte/licenza/url/tag), `# Titolo`, un
    chunk per ogni `## Sezione`; righe `Fonte:`/`URL:`/`Licenza:`/`Tag:`
    subito sotto il titolo di sezione la sovrascrivono."""
    raw = path.read_text(encoding="utf-8")
    head: Dict[str, str] = {}
    body = raw
    m = re.match(r"^---\n(.*?)\n---\n", raw, re.S)
    if m:
        for line in m.group(1).splitlines():
            k, _, v = line.partition(":")
            if k.strip().lower() in META_KEYS:
                head[META_KEYS[k.strip().lower()]] = v.strip()
        body = raw[m.end():]
    title = ""
    chunks: List[Dict[str, str]] = []
    cur: Optional[Dict[str, Any]] = None
    for line in body.splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
            continue
        if line.startswith("## "):
            cur = {"section": line[3:].strip(), "lines": [], "meta": {}, "in_meta": True}
            chunks.append(cur)  # type: ignore[arg-type]
            continue
        if cur is None:
            continue
        if cur["in_meta"]:
            k, sep, v = line.partition(":")
            key = k.strip().lower()
            if sep and key in META_KEYS and not cur["lines"]:
                cur["meta"][META_KEYS[key]] = v.strip()
                continue
            if line.strip():
                cur["in_meta"] = False
        if not cur["in_meta"]:
            cur["lines"].append(line)
    out = []
    for c in chunks:
        meta = dict(head, **c["meta"])  # type: ignore[arg-type]
        tags = ", ".join(x for x in (head.get("tags", ""), c["meta"].get("tags", "")) if x)  # type: ignore[union-attr]
        out.append({"kind": "seme", "doc": path.stem, "title": title, "section": c["section"],  # type: ignore[index]
                    "text": "\n".join(c["lines"]).strip(), "tags": tags,  # type: ignore[index]
                    "source": meta.get("source", "ERI Health (note curate)"), "license": meta.get("license", ""),
                    "url": meta.get("url", ""), "lang": "it"})
    return out


def seed_files() -> List[Path]:
    return sorted(SEED_DIR.glob("*.md"))


def seed_chunks() -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    for p in seed_files():
        out.extend(parse_seed(p))
    return out


def seed_hash() -> str:
    h = hashlib.sha256(SCHEMA_VERSION.encode())
    for p in seed_files():
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


# ── il database ──────────────────────────────────────────────────────────────

class Manuale:
    """SQLite: `chunks` (testo + attribuzione), `fts` (radici, FTS5),
    `emb` (vettori opzionali), `meta`. Thread-safe con un lock: le query
    sono di millisecondi."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(self.path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.fts5 = True
        self._schema()

    def close(self) -> None:
        with self.lock:
            self.db.close()

    def _schema(self) -> None:
        with self.lock:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
                CREATE TABLE IF NOT EXISTS chunks (
                    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, doc TEXT, title TEXT, section TEXT,
                    text TEXT NOT NULL, tags TEXT, source TEXT, license TEXT, url TEXT, lang TEXT,
                    words TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS chunks_kind ON chunks(kind);
                CREATE TABLE IF NOT EXISTS emb (chunk_id INTEGER PRIMARY KEY, model TEXT, vec BLOB);
            """)
            try:
                self.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS fts USING "
                                "fts5(title_s, tags_s, body_s, tokenize='unicode61')")
            except sqlite3.OperationalError:
                # SQLite senza FTS5: si cerca in Python sulle radici salvate
                log.warning("SQLite senza FTS5: ricerca del manuale in modalità semplice")
                self.fts5 = False
            self.db.commit()

    # meta
    def get_meta(self, k: str) -> Optional[str]:
        with self.lock:
            r = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return r[0] if r else None

    def set_meta(self, k: str, v: str) -> None:
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO meta(k, v) VALUES(?, ?)", (k, v))
            self.db.commit()

    # scrittura
    def replace_kind(self, kind: str, chunks: Iterable[Dict[str, str]]) -> int:
        """Sostituisce in blocco i chunk di una fonte: idempotente."""
        n = 0
        with self.lock:
            cur = self.db.cursor()
            ids = [r[0] for r in cur.execute("SELECT id FROM chunks WHERE kind=?", (kind,))]
            for i in ids:
                if self.fts5:
                    cur.execute("DELETE FROM fts WHERE rowid=?", (i,))
                cur.execute("DELETE FROM emb WHERE chunk_id=?", (i,))
            cur.execute("DELETE FROM chunks WHERE kind=?", (kind,))
            for c in chunks:
                if not c.get("text", "").strip():
                    continue
                ts = " ".join(stems(f"{c.get('title', '')} {c.get('section', '')}"))
                gs = " ".join(stems(c.get("tags", "")))
                bs = " ".join(stems(c["text"]))
                cur.execute("INSERT INTO chunks(kind, doc, title, section, text, tags, source, license, url,"
                            " lang, words) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                            (kind, c.get("doc", ""), c.get("title", ""), c.get("section", ""), c["text"],
                             c.get("tags", ""), c.get("source", ""), c.get("license", ""), c.get("url", ""),
                             c.get("lang", ""), f"{ts}\n{gs}\n{bs}"))
                if self.fts5:
                    cur.execute("INSERT INTO fts(rowid, title_s, tags_s, body_s) VALUES(?,?,?,?)",
                                (cur.lastrowid, ts, gs, bs))
                n += 1
            self.db.commit()
        return n

    def ensure_seed(self) -> bool:
        """(Re)ingerisce il seme se manca o è cambiato. True se l'ha fatto."""
        h = seed_hash()
        if self.get_meta("seed_hash") == h and self.count("seme"):
            return False
        n = self.replace_kind("seme", seed_chunks())
        self.set_meta("seed_hash", h)
        log.info("manuale: seme ingerito (%d passaggi)", n)
        return True

    def count(self, kind: Optional[str] = None) -> int:
        with self.lock:
            if kind:
                return self.db.execute("SELECT count(*) FROM chunks WHERE kind=?", (kind,)).fetchone()[0]
            return self.db.execute("SELECT count(*) FROM chunks").fetchone()[0]

    def kinds(self) -> Dict[str, int]:
        with self.lock:
            return {r[0]: r[1] for r in self.db.execute("SELECT kind, count(*) FROM chunks GROUP BY kind")}

    # embeddings
    def missing_embeddings(self, model: str) -> List[sqlite3.Row]:
        with self.lock:
            return list(self.db.execute(
                "SELECT c.id, c.title, c.section, c.text FROM chunks c LEFT JOIN emb e "
                "ON e.chunk_id = c.id AND e.model = ? WHERE e.chunk_id IS NULL", (model,)))

    def put_embeddings(self, model: str, pairs: Iterable[Tuple[int, List[float]]]) -> None:
        with self.lock:
            for cid, vec in pairs:
                self.db.execute("INSERT OR REPLACE INTO emb(chunk_id, model, vec) VALUES(?,?,?)",
                                (cid, model, _pack(vec)))
            self.db.commit()

    def embeddings(self, model: str) -> List[Tuple[int, array.array]]:
        with self.lock:
            rows = list(self.db.execute("SELECT chunk_id, vec FROM emb WHERE model=?", (model,)))
        out = []
        for cid, blob in rows:
            a = array.array("f")
            a.frombytes(blob)
            out.append((cid, a))
        return out

    # lettura
    def rows(self, ids: Sequence[int]) -> Dict[int, sqlite3.Row]:
        if not ids:
            return {}
        with self.lock:
            q = ",".join("?" * len(ids))
            return {r["id"]: r for r in self.db.execute(f"SELECT * FROM chunks WHERE id IN ({q})", list(ids))}

    def search_fts(self, q: str, limit: int = 5, pool: int = 40) -> List[Tuple[int, float]]:
        """(id, punteggio) dal migliore. BM25 sulle radici (titolo ×6, tag ×3,
        testo ×1), poi riordino per COPERTURA: quanti concetti della domanda
        il passaggio contiene. Senza FTS5: solo copertura + frequenza."""
        cs = concepts(q)
        if not cs:
            return []
        if self.fts5:
            with self.lock:
                try:
                    hits = list(self.db.execute(
                        "SELECT rowid, bm25(fts, 6.0, 3.0, 1.0) AS s FROM fts WHERE fts MATCH ? "
                        "ORDER BY s LIMIT ?", (fts_query(cs), pool)))
                except sqlite3.OperationalError as e:
                    log.warning("query FTS non valida (%s): %r", e, q)
                    hits = []
            rows = self.rows([h[0] for h in hits])
            best = min((h[1] for h in hits), default=-1.0) or -1.0     # bm25: più negativo = meglio
            scored = []
            for cid, bm in hits:
                r = rows.get(cid)
                if r is None:
                    continue
                cov = coverage(cs, r["words"].split())
                # la copertura comanda, BM25 (normalizzato 0..1) decide a parità
                scored.append((cid, cov + 0.99 * (bm / best if best < 0 else 0.0)))
        else:
            with self.lock:
                allrows = list(self.db.execute("SELECT id, words FROM chunks"))
            scored = []
            for r in allrows:
                parts = r["words"].split("\n")
                words = r["words"].split()
                cov = coverage(cs, words)
                if not cov:
                    continue
                title_hits = coverage(cs, parts[0].split()) if parts else 0
                scored.append((r["id"], cov + 0.5 * title_hits / len(cs) - len(words) / 100000.0))
        scored.sort(key=lambda x: -x[1])
        return scored[:limit]


def _pack(vec: Sequence[float]) -> bytes:
    n = math.sqrt(sum(x * x for x in vec)) or 1.0
    return array.array("f", (x / n for x in vec)).tobytes()


# ── embeddings (opzionali) ───────────────────────────────────────────────────

def embed_config() -> Optional[Tuple[str, str, str]]:
    url = os.environ.get("HEALTH_EMBED_URL", "").strip()
    model = os.environ.get("HEALTH_EMBED_MODEL", "").strip()
    if not url or not model:
        return None
    if not url.rstrip("/").endswith("/embeddings"):
        url = url.rstrip("/") + "/embeddings"
    return url, model, os.environ.get("HEALTH_EMBED_KEY", "").strip()


TRANSPORT: Optional[httpx.AsyncBaseTransport] = None   # i test mettono qui un MockTransport


async def embed(texts: List[str], timeout: float = 10.0) -> Optional[List[List[float]]]:
    cfg = embed_config()
    if not cfg or not texts:
        return None
    url, model, key = cfg
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        async with httpx.AsyncClient(timeout=timeout, transport=TRANSPORT) as c:
            r = await c.post(url, json={"model": model, "input": texts}, headers=headers)
            r.raise_for_status()
            data = sorted(r.json()["data"], key=lambda d: d.get("index", 0))
            return [d["embedding"] for d in data]
    except Exception as e:  # noqa: BLE001 — gli embeddings sono un di più
        log.warning("embeddings non disponibili (%s): solo ricerca testuale", type(e).__name__)
        return None


def cosine_top(qvec: Sequence[float], vecs: List[Tuple[int, array.array]], k: int) -> List[Tuple[int, float]]:
    n = math.sqrt(sum(x * x for x in qvec)) or 1.0
    q = [x / n for x in qvec]
    scored = [(cid, sum(a * b for a, b in zip(q, v))) for cid, v in vecs if len(v) == len(q)]
    scored.sort(key=lambda x: -x[1])
    return scored[:k]


def rrf(*lists: List[Tuple[int, float]], k: int = 60) -> List[Tuple[int, float]]:
    """Reciprocal Rank Fusion: unisce classifiche con scale diverse."""
    acc: Dict[int, float] = {}
    for lst in lists:
        for rank, (cid, _) in enumerate(lst):
            acc[cid] = acc.get(cid, 0.0) + 1.0 / (k + rank + 1)
    return sorted(acc.items(), key=lambda x: -x[1])


async def search(m: Manuale, q: str, limit: int) -> List[sqlite3.Row]:
    lex = m.search_fts(q, limit=max(limit * 3, 10))
    ranked = lex
    cfg = embed_config()
    if cfg:
        vecs = m.embeddings(cfg[1])
        if vecs:
            qv = await embed([q], timeout=5.0)
            if qv:
                sem = [x for x in cosine_top(qv[0], vecs, max(limit * 3, 10)) if x[1] > 0.35]
                ranked = rrf(lex, sem)
    ids = [cid for cid, _ in ranked[:limit]]
    rows = m.rows(ids)
    return [rows[i] for i in ids if i in rows]


# ── istanza condivisa ────────────────────────────────────────────────────────

_LOCK = threading.Lock()
_INSTANCE: Optional[Manuale] = None


def db_path() -> Path:
    return data_dir() / "manuale.sqlite"


def get() -> Manuale:
    """Il manuale aperto (e il seme ingerito) al primo uso."""
    global _INSTANCE
    with _LOCK:
        want = db_path()
        if _INSTANCE is None or _INSTANCE.path != want:
            if _INSTANCE is not None:
                _INSTANCE.close()
            _INSTANCE = Manuale(want)
            _INSTANCE.ensure_seed()
        return _INSTANCE


def reset() -> None:
    global _INSTANCE
    with _LOCK:
        if _INSTANCE is not None:
            _INSTANCE.close()
        _INSTANCE = None


# ── formattazione ────────────────────────────────────────────────────────────

def _cut(text: str, n: int) -> str:
    text = re.sub(r"\n{3,}", "\n\n", text.strip())
    if len(text) <= n:
        return text
    cut = text[:n]
    p = max(cut.rfind("\n"), cut.rfind(". "))
    return (cut[:p + 1] if p > n * 0.6 else cut).rstrip() + " […]"


def format_hits(q: str, rows: List[sqlite3.Row]) -> str:
    if not rows:
        return (f"Nel manuale di salute non ho trovato nulla su «{q}». Prova parole diverse (il nome "
                "dell'esame, dell'integratore o del sintomo), oppure cerca su fonti autorevoli (MedlinePlus, "
                "NHS, ISS, Ameli, EFSA) e cita la fonte.")
    budget = max(500, (MAX_CHARS - 250) // len(rows) - 140)
    out = [f"Manuale di salute — {len(rows)} passaggi per «{q}» (cita la fonte quando li usi):"]
    for i, r in enumerate(rows, 1):
        head = " › ".join(x for x in (r["title"], r["section"]) if x)
        src = r["source"] or "?"
        lic = f" · licenza: {r['license']}" if r["license"] else ""
        url = f" · {r['url']}" if r["url"] else ""
        out.append(f"\n[{i}] {head}\n{_cut(r['text'], budget)}\nFonte: {src}{lic}{url}")
    return "\n".join(out)


# ── API ──────────────────────────────────────────────────────────────────────

router = APIRouter()


@router.get("/manuale/cerca", operation_id="cerca_manuale_salute", response_class=PlainTextResponse,
            summary="Cerca nel manuale di salute (esami del sangue e valori, integratori con dosi, limiti e "
                    "interazioni, sonno, HRV e recupero, allenamento, nutrizione, sintomi e segnali d'allarme, "
                    "cure in Italia/Francia): passaggi con fonte e licenza da citare")
async def cerca_manuale_salute(q: str = Query(..., min_length=2, description="domanda o parole chiave, in italiano"),
                               limite: int = Query(4, ge=1, le=8)):
    m = get()
    rows = await search(m, q.strip(), limite)
    return testo(format_hits(q.strip(), rows))
