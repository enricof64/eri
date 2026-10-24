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
      out.push({ n, kind: 'brain', url: '', domain: source || 'Brain', title: String(s.title || docId),
                 docId, userId: String(s.user_id || ''), source, link,
                 badge: (source[0] || 'B').toUpperCase() });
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
