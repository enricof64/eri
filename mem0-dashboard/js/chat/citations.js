// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Citations of an answer (SPEC §37.1): pure helpers, no DOM, no imports —
 * unit-tested in node (mem0-dashboard/tests/citations.test.mjs).
 *
 * The server writes `[n]` markers in the answer and stores `sources` on the
 * message: `{n, kind: "web"|"brain", title, url?, domain?, doc_id?, source?,
 * link?, user_id?}`. Every URL is one a tool returned. Here: the markers of the
 * rendered Markdown become small number chips, and the «Fonti» row is built.
 */

const esc = s => String(s ?? '').replace(/[&<>"']/g,
  c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

/** http(s) only: anything else is not opened. */
export function safeUrl(u) {
  try {
    const x = new URL(String(u || ''));
    return (x.protocol === 'http:' || x.protocol === 'https:') && !x.username && !x.password ? x.href : '';
  } catch { return ''; }
}

/** `example.org` from a URL, without `www.`. */
export function domainOf(u) {
  try { return new URL(String(u || '')).hostname.replace(/^www\./, '').toLowerCase(); } catch { return ''; }
}

/**
 * The message's sources, cleaned and keyed by number:
 * `{n, kind, title, url, domain, docId, userId, source, link, badge}`.
 */
export function sourceList(sources) {
  const out = [];
  const seen = new Set();
  for (const s of Array.isArray(sources) ? sources : []) {
    if (!s || typeof s !== 'object') continue;
    const n = Number(s.n);
    if (!Number.isInteger(n) || n < 1 || seen.has(n)) continue;
    if (s.kind === 'web') {
      const url = safeUrl(s.url);
      if (!url) continue;
      const domain = String(s.domain || domainOf(url));
      out.push({ n, kind: 'web', url, domain, title: String(s.title || domain), docId: '', userId: '',
                 source: '', link: '', badge: (domain[0] || '?').toUpperCase() });
    } else if (s.kind === 'brain') {
      const docId = String(s.doc_id || '');
      if (!docId) continue;
      const link = safeUrl(s.link);
      const source = String(s.source || '');
      const at = {};
      // SPEC §153.3: where in the document the answer read
      if (Number.isInteger(s.chunk) && s.chunk >= 0) at.chunk = s.chunk;
      if (Number.isInteger(s.page) && s.page > 0) at.page = s.page;
      // SPEC §156: the cited chunk spans more than one PDF page
      if (at.page && Number.isInteger(s.page_end) && s.page_end > at.page) at.pageEnd = s.page_end;
      if (typeof s.quote === 'string' && s.quote.trim()) at.quote = s.quote.trim().slice(0, 300);
      out.push({ n, kind: 'brain', url: '', domain: source || 'Brain', title: String(s.title || docId),
                 docId, userId: String(s.user_id || ''), source, link,
                 badge: (source[0] || 'B').toUpperCase(), ...at });
    } else continue;
    seen.add(n);
  }
  return out.sort((a, b) => a.n - b.n);
}

/**
 * Rendered Markdown HTML with each `[n]` (outside code, links and tags) turned
 * into a citation chip. `sources`: the message's list — a marker without a
 * source stays text. `live` (a streaming answer, sources not known yet): every
 * marker becomes an inert chip.
 */
export function linkCitations(html, sources, live = false) {
  const byN = new Map(sourceList(sources).map(s => [s.n, s]));
  if (!byN.size && !live) return html;
  let skip = 0;   // depth inside <code>, <pre>, <a>
  return String(html || '').split(/(<[^>]*>)/).map(part => {
    if (part.startsWith('<')) {
      const m = /^<(\/?)(code|pre|a)\b/i.exec(part);
      if (m) skip = Math.max(0, skip + (m[1] ? -1 : 1));
      return part;
    }
    if (skip) return part;
    return part.replace(/\[(\d{1,3})\]/g, (all, d) => {
      const n = Number(d);
      const s = byN.get(n);
      if (s) {
        const label = esc(s.n + '. ' + s.title + (s.kind === 'web' ? ' — ' + s.domain : ''));
        return '<button type="button" class="chat-cite" data-cite="' + n + '" title="' + label
          + '" aria-label="' + label + '">' + n + '</button>';
      }
      return live ? '<span class="chat-cite chat-cite--live">' + n + '</span>' : all;
    });
  }).join('');
}

/** The last non-empty line of a thought (the collapsed «Sta ragionando…» preview). */
export function lastLine(text, max = 120) {
  const lines = String(text || '').split('\n').map(x => x.trim()).filter(Boolean);
  const l = lines.length ? lines[lines.length - 1] : '';
  return l.length > max ? '…' + l.slice(l.length - max + 1) : l;
}

// ── a source opened at the right spot (SPEC §153.3) ────────────────────────

const RX_SPECIAL = /[.*+?^${}()|[\]\\]/g;

/** A regexp that finds `quote` in a text, whitespace and case aside; null when too short. */
export function quoteRegExp(quote) {
  const words = String(quote || '').split(/\s+/).filter(Boolean);
  if (words.join(' ').length < 4) return null;
  return new RegExp(words.map(w => w.replace(RX_SPECIAL, '\\$&')).join('\\s+'), 'i');
}

/**
 * The document's chunks as HTML, the passage the answer used marked:
 * `{html, hit}` — `hit` = the position of that chunk (-1: none). The chunk is
 * the one whose index is `at.chunk`, else the first holding `at.quote`; inside
 * it the quote is a <mark>. Everything else is escaped text.
 */
export function sourceDocHtml(chunks, at = {}) {
  const list = (Array.isArray(chunks) ? chunks : []).map((c, i) => ({
    index: Number.isInteger(c?.index) ? c.index : i, text: String(c?.text || ''),
    page: Number.isInteger(c?.page_start) && c.page_start > 0 ? c.page_start : 0 }));
  const rx = quoteRegExp(at.quote);
  let hit = Number.isInteger(at.chunk) ? list.findIndex(c => c.index === at.chunk) : -1;
  if (rx && (hit < 0 || !rx.test(list[hit].text))) {
    const q = list.findIndex(c => rx.test(c.text));
    if (q >= 0) hit = q;
  }
  const html = list.map((c, i) => {
    let body = esc(c.text);
    if (i === hit && rx) {
      const m = rx.exec(c.text);
      if (m) body = esc(c.text.slice(0, m.index)) + '<mark>' + esc(m[0]) + '</mark>' + esc(c.text.slice(m.index + m[0].length));
    }
    return '<span class="chat-src-chunk' + (i === hit ? ' chat-src-chunk--hit' : '') + '" data-chunk="'
      + esc(String(c.index)) + '">' + body + '</span>';
  }).join('\n\n');
  // SPEC §156: the page to open — the source's, else the one of the chunk shown
  const page = Number.isInteger(at.page) && at.page > 0 ? at.page : (hit >= 0 ? list[hit].page : 0);
  return { html, hit, page };
}

/**
 * SPEC §156: the original PDF at a page, for the browser's own viewer
 * (`#page=N`; pdf.js also takes `search` and marks the quote's first words).
 * `fileUrl` is the API path `/v1/app/document` returned; '' when there is none.
 */
export function pdfPageUrl(base, fileUrl, page, quote) {
  const path = String(fileUrl || '');
  if (!path.startsWith('/v1/app/document/file?')) return '';
  const frag = [];
  if (Number.isInteger(page) && page > 0) frag.push('page=' + page);
  const words = String(quote || '').split(/\s+/).filter(Boolean).slice(0, 6).join(' ');
  if (words.length >= 8) frag.push('search=' + encodeURIComponent(words), 'phrase=true');
  return String(base || '') + path + (frag.length ? '#' + frag.join('&') : '');
}
