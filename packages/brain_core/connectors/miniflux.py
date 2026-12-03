# SPDX-License-Identifier: AGPL-3.0-only
"""Miniflux — feed entries, one document per article, text extracted from HTML."""

import hashlib
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field

_PREFIX = "miniflux-"

# Miniflux restituisce SEMPRE il campo `content` completo in `/v1/entries`: non
# esiste un parametro per chiedere un elenco magro. Le pagine larghe diventano
# quindi megabyte di HTML, e 100 è il compromesso che regge anche su un feed di
# quotidiani con articoli interi.
_PAGE = 100

# Tetto di sicurezza: se la finestra è enorme e l'istanza ha anni di storico,
# meglio fermarsi che tenere l'ingest occupato per mezz'ora.
_MAX_PAGES = 50

_TRUE = {"1", "true", "si", "sì", "yes", "on"}

# Tag che, chiudendosi o aprendosi, valgono un a capo nel testo estratto.
# Senza, un articolo diventa un unico paragrafo e il chunking del RAG taglia a
# caso in mezzo alle frasi.
_BREAK = {"p", "br", "div", "li", "tr", "blockquote", "pre", "section",
          "article", "figcaption", "h1", "h2", "h3", "h4", "h5", "h6"}
_DROP = {"script", "style", "noscript"}


class _TextExtractor(HTMLParser):
    """Minimal HTML → text. Stdlib only: no parser dependency for one connector.

    `HTMLParser` is lenient by design, which is the property that matters here:
    feed content is other people's HTML, frequently unbalanced, and a strict
    parser would turn one malformed article into a failed ingest cycle.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list = []
        self._dropping = 0

    def handle_starttag(self, tag, attrs):
        if tag in _DROP:
            self._dropping += 1
        elif tag in _BREAK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in _DROP:
            self._dropping = max(0, self._dropping - 1)
        elif tag in _BREAK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._dropping:
            self.parts.append(data)


def _strip_html(html: str) -> str:
    """Readable plain text out of feed HTML, blank lines collapsed."""
    parser = _TextExtractor()
    parser.feed(html or "")
    parser.close()
    lines = [line.strip() for line in "".join(parser.parts).splitlines()]
    out, blank = [], False
    for line in lines:
        if line:
            out.append(line)
            blank = False
        elif not blank and out:
            out.append("")
            blank = True
    return "\n".join(out).strip()


def _flag(conn: Connection, key: str) -> bool:
    return str(conn.get(key, "")).strip().lower() in _TRUE


def _entry_ref(e: dict) -> DocRef:
    """One feed entry → one DocRef. Pure: tests feed it fake JSON."""
    feed = e.get("feed") or {}
    return DocRef(
        ref_id=f"{_PREFIX}{e.get('id')}",
        title=(e.get("title") or e.get("url") or "").strip() or str(e.get("id", "")),
        # `changed_at` si muove quando Miniflux riscarica l'articolo o quando
        # cambia lo stato di lettura; `published_at` è fisso. Serve la prima
        # come version, la seconda come data del documento.
        version=e.get("changed_at") or e.get("published_at") or "",
        source_date=(e.get("published_at") or "")[:10],
        url=e.get("url") or "",
        # `list()` ha già scaricato il contenuto perché l'API lo impone: tenerlo
        # qui evita di riscaricare lo stesso HTML in `fetch()`. Se la pipeline
        # dovesse ricostruire i DocRef da sé, `fetch()` ripiega sulla richiesta.
        extra={"content": e.get("content") or "",
               "feed": feed.get("title") or "",
               "author": e.get("author") or "",
               "starred": bool(e.get("starred"))},
    )


def _entry_document(ref: DocRef, e: dict) -> Document:
    """Entry payload → indexable document."""
    feed = (e.get("feed") or {}).get("title") or ref.extra.get("feed") or ""
    author = e.get("author") or ref.extra.get("author") or ""
    body = _strip_html(e.get("content") or ref.extra.get("content") or "")
    header = [ref.title]
    if feed:
        header.append(f"Feed: {feed}")
    if author:
        header.append(f"Author: {author}")
    text = "\n".join([*header, "", body]).strip() if body else "\n".join(header).strip()
    return Document(
        ref_id=ref.ref_id,
        title=ref.title,
        text=text,
        file_type="text",
        source_date=ref.source_date,
        content_hash=hashlib.md5(text.encode()).hexdigest(),
        metadata={"url": e.get("url") or ref.url, "feed": feed, "author": author,
                  "starred": bool(e.get("starred", ref.extra.get("starred")))},
    )


class Miniflux(Connector):
    key = "miniflux"
    images = ('miniflux',)      # discovery: container image names that mean this service (install/discover.py)
    default_port = 8080
    label = "Miniflux"
    icon = "📰"
    category = "note"
    scope = SCOPE_PER_USER
    summary = "Articles from the RSS feeds you follow, as readable text."
    docs = "https://miniflux.app/"
    unlocks = "Articles from your feeds in search and chat."
    order = 150

    fields = [
        field("url", "Instance URL", "url", required=True,
              placeholder="http://miniflux:8080"),
        field("token", "API key", "secret", required=True,
              help="Miniflux → Settings → API keys → Create a new API key."),
        field("days", "Days to import", "int", default="30"),
        field("starred", "Only starred entries", "bool", default="false",
              help="Narrows the import to what you flagged as worth keeping."),
    ]
    env = {}
    consumers = ["mem0-ingest"]

    async def list(self, conn: Connection) -> list:
        """Entries published inside the window, newest first.

        Niente filtro per stato di lettura, ed è una scelta: `status` cambia
        ogni volta che l'utente apre un articolo, e un elenco che si restringe
        da solo fa sembrare cancellati alla pipeline documenti che esistono
        ancora. La finestra è sulla data di pubblicazione, che non si muove.

        La data si filtra qui e non con `published_after` perché quel parametro
        è comparso in versioni recenti e le build più vecchie accettano solo
        `after`, con un unix timestamp: ordinare e fermarsi funziona ovunque.
        DA VERIFICARE su un'istanza reale se convenga passare a `published_after`
        quando la versione minima supportata sarà più alta.
        """
        import httpx

        days = conn.int_("days", 30)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
        params = {"order": "published_at", "direction": "desc", "limit": _PAGE}
        if _flag(conn, "starred"):
            params["starred"] = "true"

        refs: list = []
        async with httpx.AsyncClient(
                base_url=str(conn.get("url")).rstrip("/"), timeout=60,
                headers={"X-Auth-Token": str(conn.get("token"))}) as c:
            for page in range(_MAX_PAGES):
                r = await c.get("/v1/entries",
                                params={**params, "offset": page * _PAGE})
                r.raise_for_status()
                entries = r.json().get("entries") or []
                for e in entries:
                    # Confronto fra date ISO come stringhe: lecito perché il
                    # formato è a lunghezza fissa. Il fuso orario può spostare
                    # un articolo di qualche ora attorno al bordo, e per una
                    # finestra di giorni non ha alcuna importanza.
                    if (e.get("published_at") or "")[:10] < cutoff:
                        return refs
                    refs.append(_entry_ref(e))
                if len(entries) < _PAGE:
                    break
        return refs

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        """One entry. Uses the content `list()` already paid for, if it survived."""
        if ref.extra.get("content"):
            return _entry_document(ref, {"url": ref.url})

        import httpx

        entry_id = ref.ref_id.removeprefix(_PREFIX)
        async with httpx.AsyncClient(
                base_url=str(conn.get("url")).rstrip("/"), timeout=60,
                headers={"X-Auth-Token": str(conn.get("token"))}) as c:
            r = await c.get(f"/v1/entries/{entry_id}")
            r.raise_for_status()
            return _entry_document(ref, r.json())
