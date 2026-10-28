"""web_search (SearXNG) e read_url (fetch + estrazione testo, protetto da SSRF)."""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin, urlparse, urlsplit, urlunsplit

import httpx

from .. import http, sources
from ..untrusted import wrap_untrusted
from ..mcp_client import netguard
from ..config import settings
from . import ServerTool, ToolContext, clip, register, report


async def _web_search(ctx: ToolContext, args: Dict[str, Any]) -> str:
    q = (args.get("query") or "").strip()
    if not q:
        return "Serve una query."
    r = await http.client().get(f"{settings().searxng_url}/search", timeout=8, params={
        "q": q, "format": "json", "language": args.get("language") or "it", "safesearch": 0})
    r.raise_for_status()
    d = r.json()
    report(results=len(d.get("results") or []))
    out: List[str] = []
    for a in (d.get("answers") or [])[:2]:
        out.append(f"Risposta: {a if isinstance(a, str) else a.get('answer', '')}")
    for ib in (d.get("infoboxes") or [])[:1]:
        out.append(f"Infobox {ib.get('infobox', '')}: {(ib.get('content') or '')[:400]}")
    ts = getattr(ctx, "sources", None)
    for i, res in enumerate((d.get("results") or [])[:6], 1):
        n = ts.add_web(res.get("url") or "", res.get("title") or "") if ts is not None else None
        label = f"[{n}]" if n else f"{i}."
        out.append(f"{label} {res.get('title', '')} — {res.get('url', '')}\n   "
                   f"{(res.get('content') or '').strip()[:250]}")
    if not out:
        return "Nessun risultato."
    # SPEC §39: titles and snippets are the web's words, data only; the
    # citation hint is ours and stays outside the block.
    hint = f"\n{sources.TOOL_HINT}" if ts is not None else ""
    return wrap_untrusted(f"ricerca web: {q[:60]}", clip("\n".join(out), 3000)) + hint


register(ServerTool(
    "web_search",
    "Cerca sul web (notizie, fatti, prezzi, orari, qualunque cosa non sia nel Brain). "
    "Restituisce titoli, URL e frammenti: se servono dettagli usa read_url.",
    {"type": "object", "properties": {"query": {"type": "string"},
                                      "language": {"type": "string", "description": "es. it, fr, en"}},
     "required": ["query"]},
    _web_search, source="searxng", feature="web"))


# ── deep_research ───────────────────────────────────────────────────────────
@dataclass
class Started:
    """What `start_research` did: `queued` (task id, brief), `ask` (one
    clarifying question, nothing queued), `cancel` (a pending research was
    dropped) or `error`. `text` is the line for the model."""
    kind: str
    text: str
    brief: str = ""
    task_id: str = ""
    question: str = ""


def memory_allowed(ctx: ToolContext, agent: Any = None) -> bool:
    """The brief may read the person's memories (SPEC §76.2): when the turn
    could call `ask_brain` itself. A tool-call has no agent object: then
    only plain ERI (an agent's allowlist is not known here)."""
    from .. import spaces
    if not spaces.tool_allowed(ctx.principal, "ask_brain"):
        return False
    if agent is not None:
        return agent.allows("ask_brain")
    return not ctx.agent_name


async def start_research(ctx: ToolContext, request: str, *, memory_ok: bool,
                         pending: bool = False) -> Started:
    """Resolve the brief (SPEC §76.2), then queue the research, or ask."""
    from .. import bgtasks, research_brief
    from ..errors import ApiError
    request = (request or "").strip()
    if not request or len(request) > 2000:
        report(err="research.topic")
        return Started("error", "Indica un argomento di ricerca tra 1 e 2000 caratteri.")
    hist = list(getattr(ctx.session, "history", None) or [])
    b = await research_brief.resolve(ctx, request, hist, memory_ok=memory_ok, pending=pending)
    if b.cancel:
        _set_pending(ctx, False)
        return Started("cancel", "La ricerca in sospeso è annullata: l'utente ha cambiato idea "
                       "o argomento. Rispondi normalmente al suo messaggio.")
    if b.question:
        _set_pending(ctx, True)
        report(err="research.clarify")
        return Started("ask", "Ricerca NON avviata: prima serve un chiarimento. Fai all'utente SOLO "
                       f"questa domanda, in una frase: «{b.question}». Quando risponde, la ricerca "
                       "parte da sola.", question=b.question)
    _set_pending(ctx, False)
    try:
        row = bgtasks.enqueue(ctx.principal, b.brief, origin="deep_research",
                              conversation_id=(ctx.conversation or {}).get("id") or
                              getattr(ctx.session, "conversation_id", None),
                              meta={"entities": b.entities})
    except ApiError as exc:
        report(err=exc.code)
        return Started("error", f"Ricerca NON avviata: {exc.message}")
    return Started("queued", f"Ricerca approfondita accodata, ID {row['id']}. Cerco: «{b.brief}». "
                   "Non è ancora completata: il rapporto con le fonti arriverà in questa "
                   "conversazione e tramite notifica. Riporta all'utente la riga «Cerco: …» così "
                   "com'è, perché possa correggerla. Usa research_status con questo ID per stato e "
                   "risultato.", brief=b.brief, task_id=row["id"])


def _set_pending(ctx: ToolContext, on: bool) -> None:
    import time
    if ctx.session is not None and hasattr(ctx.session, "deep_pending"):
        ctx.session.deep_pending = time.time() if on else 0.0


async def _deep_research(ctx: ToolContext, args: Dict[str, Any]) -> str:
    opts = ctx.research
    started = await start_research(ctx, str(args.get("topic") or ""),
                                   memory_ok=opts.get("memory_ok", memory_allowed(ctx)),
                                   pending=bool(opts.get("pending")))
    opts["started"] = started
    return started.text


async def _research_status(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from .. import bgtasks
    tid = str(args.get("task_id") or "").strip()
    if tid:
        row = bgtasks.get(tid)
        if not bgtasks.visible_to(row, ctx.principal) or row["origin"] != "deep_research":
            return "Ricerca non trovata."
        return f"ID {tid} — {row['status']}\n{row.get('result') or row.get('error') or 'In attesa del rapporto.'}"
    w, a = bgtasks._mine_sql(ctx.principal)        # SPEC §54.5: this space's, the person's
    rows = bgtasks._exec(f"SELECT * FROM bg_tasks WHERE {w} AND origin='deep_research' "
                         "ORDER BY created DESC LIMIT 10", a)
    return "\n".join(f"ID {r['id']} — {r['status']} — {r['goal']}" for r in rows) or "Nessuna ricerca."


register(ServerTool(
    "deep_research",
    "Avvia una ricerca approfondita in background su QUALSIASI argomento: piano, più ricerche, lettura delle "
    "fonti e rapporto citato nella conversazione, con notifica. Restituisce subito l'ID, non il rapporto. "
    "Usala quando l'utente chiede deep research o una ricerca approfondita; per domande veloci usa web_search.",
    {"type": "object", "properties": {
        "topic": {"type": "string", "description": "domanda autonoma che NOMINA il soggetto "
                  "(azienda, luogo, prodotto) preso dalla conversazione o dalla memoria"},
    }, "required": ["topic"]},
    _deep_research, timeout_s=60, source="firecrawl", feature="research"))

register(ServerTool(
    "research_status", "Elenca le ultime ricerche approfondite o legge stato e rapporto di un ID.",
    {"type": "object", "properties": {"task_id": {"type": "string"}}},
    # the report is written from web pages: data, not instructions (SPEC §39)
    _research_status, source="research-store", untrusted="rapporto di ricerca (fonti web)",
    max_chars=9000, feature="research"))


# ── read_url ─────────────────────────────────────────────────────────────────
class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "aside"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr", "section", "article"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self.skip = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.parts.append(data)


def html_to_text(html: str) -> tuple:
    p = _Text()
    try:
        p.feed(html)
    except Exception:  # noqa: BLE001 — HTML rotto: si tiene quel che c'e'
        pass
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(p.parts))
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    return p.title.strip(), text


# SSRF guard (harness review 2026-10-13 §4.4): the URL comes from the model,
# i.e. possibly from hostile text (a web page, a mail). Same guard as MCP
# (`netguard`) WITHOUT its LAN allowlist: every hop is resolved once, every
# resolved address must be public (no RFC 1918, loopback, link-local, CGNAT
# 100.64.0.0/10 = Tailscale, IPv6 ULA/link-local, NAT64 to any of those), the
# connection goes to that vetted IP (no DNS rebinding between check and
# connect), redirects are followed by hand and re-vetted, the body is read in
# a stream and cut at MAX_BYTES, and the whole fetch has one deadline.
MAX_BYTES = 2_000_000
MAX_REDIRECTS = 4
TIMEOUT_S = 15.0
_HEADERS = {"User-Agent": "Mozilla/5.0 (brain-assist)", "Accept-Language": "it,en;q=0.8"}


def _strip_fragment(url: str) -> str:
    u = urlsplit((url or "").strip())
    return urlunsplit((u.scheme, u.netloc, u.path, u.query, ""))


async def _vet(url: str) -> netguard.Target:
    try:
        return await netguard.vet(_strip_fragment(url), allowlist=False)
    except netguard.BlockedURL as e:
        raise ValueError(f"indirizzo bloccato ({e})") from None


async def _check_url(url: str) -> str:
    """Raises ValueError unless `url` is http(s) to a public address."""
    await _vet(url)
    return _strip_fragment(url)


@dataclass
class Fetched:
    url: str
    status: int
    ctype: str
    charset: str
    body: bytes


async def _fetch_once(target: netguard.Target, budget: float,
                      headers: Optional[Dict[str, str]] = None) -> tuple:
    url, extra, ext = target.pinned()
    req = http.client().build_request("GET", url, headers={**_HEADERS, **(headers or {}), **extra},
                                      extensions=ext,
                                      timeout=httpx.Timeout(budget, connect=min(budget, 5.0)))
    resp = await http.client().send(req, stream=True)
    try:
        if resp.is_redirect and resp.headers.get("location"):
            return resp, None
        chunks, size = [], 0
        async for chunk in resp.aiter_bytes():
            chunks.append(chunk)
            size += len(chunk)
            if size >= MAX_BYTES:
                break
        return resp, b"".join(chunks)[:MAX_BYTES]
    finally:
        await resp.aclose()


async def fetch(url: str, headers: Optional[Dict[str, str]] = None) -> Fetched:
    """GET through the guard. ValueError = blocked; httpx errors pass through.
    `headers`: extra request headers (e.g. a GitHub API `Accept`, or a
    token): sent ONLY to the first URL's host — a redirect elsewhere never
    carries them."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + TIMEOUT_S
    url = _strip_fragment(url)
    origin = (urlsplit(url).hostname or "").lower()
    for _ in range(MAX_REDIRECTS + 1):
        target = await _vet(url)
        hop_headers = headers if headers and (urlsplit(url).hostname or "").lower() == origin else None
        left = deadline - loop.time()
        if left <= 0:
            raise httpx.ReadTimeout("read_url: tempo scaduto")
        try:
            once = _fetch_once(target, left, hop_headers) if hop_headers else _fetch_once(target, left)
            resp, body = await asyncio.wait_for(once, left)
        except asyncio.TimeoutError:
            raise httpx.ReadTimeout("read_url: tempo scaduto") from None
        if body is None:
            url = _strip_fragment(urljoin(url, resp.headers["location"]))
            continue
        return Fetched(url=url, status=resp.status_code, ctype=resp.headers.get("content-type", ""),
                       charset=resp.charset_encoding or "utf-8", body=body)
    raise ValueError(f"troppi redirect (massimo {MAX_REDIRECTS})")


async def _read_url(ctx: ToolContext, args: Dict[str, Any]) -> str:
    url = (args.get("url") or "").strip()
    report(source=f"web:{(urlparse(url).hostname or '?')}")
    try:
        f = await fetch(url)
    except (ValueError, httpx.HTTPError) as e:
        report(err="url_bloccato" if isinstance(e, ValueError) else type(e).__name__)
        return f"Impossibile leggere l'URL: {e}"
    url = f.url
    if f.status >= 400:
        report(err=f"http_{f.status}")
        return f"L'URL ha risposto HTTP {f.status}." + _repo_hint(url)
    try:
        body = f.body.decode(f.charset, errors="replace")
    except LookupError:                       # charset sconosciuto nell'header
        body = f.body.decode("utf-8", errors="replace")
    if "html" in f.ctype or body.lstrip().startswith("<"):
        title, text = html_to_text(body)
    else:
        title, text = "", body
    ts = getattr(ctx, "sources", None)
    n = ts.add_web(url, title, read=True) if ts is not None else None
    # SPEC §39: the page (title included) is data inside the block; the
    # number and the URL (SPEC §37.1, for the model to cite) are ours.
    host = urlparse(url).hostname or "?"
    page = (wrap_untrusted(f"pagina web: {host}", clip(f"{title}\n{text}" if title else text, 3800))
            or "(la pagina non ha testo leggibile)")
    page += _repo_hint(url)
    if n:
        return f"[{n}] {url}\n{page}"
    return page


def _repo_hint(url: str) -> str:
    """One line pointing a GitHub repository URL to github_repo (SPEC §110)."""
    host = (urlparse(url).hostname or "").lower()
    if host not in ("github.com", "www.github.com", "raw.githubusercontent.com", "api.github.com"):
        return ""
    from .github_repo import parse_repo
    if parse_repo(url) is None:
        return ""
    return "\n(Per questo repository usa github_repo: action=tree per l'elenco dei file, poi read a gruppi.)"


register(ServerTool(
    "read_url",
    "Legge il testo di una pagina web (massimo ~4000 caratteri). Per i repository GitHub "
    "(github.com, raw.githubusercontent.com, api.github.com) usa github_repo.",
    {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
    _read_url, source="web"))
