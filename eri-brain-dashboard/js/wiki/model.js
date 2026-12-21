// SPDX-License-Identifier: MPL-2.0
/**
 * The native wiki, pure part (SPEC §806): no DOM, no fetch, so `node --test` covers it.
 *
 * Addresses: `#wp/<page id>` is a page of the native wiki. (`#wiki/<id>` belongs to the SiYuan
 * «Wiki» tab, which stays untouched; the two never share a hash.) A project filter rides along as
 * `?project=pr_…`.
 */

export const PAGE_ID_RE = /^[0-9A-HJKMNP-TV-Z]{26}$/;
export const PROJECT_ID_RE = /^pr_[0-9A-HJKMNP-TV-Z]{26}$/;

/** `#wp/<id>` → the id, else ''. */
export function pageIdFromHash(hash) {
  const m = /^#wp\/([^/?#]+)/.exec(String(hash || ''));
  return m && PAGE_ID_RE.test(m[1]) ? m[1] : '';
}

export const pageHash = id => (PAGE_ID_RE.test(String(id || '')) ? `#wp/${id}` : '#wp');

export const isWikiPageHash = hash => /^#wp(\/|$)/.test(String(hash || ''));

/** Project filter from a query string (`?project=pr_…`), validated. */
export function projectFromSearch(search) {
  const v = new URLSearchParams(String(search || '')).get('project') || '';
  return PROJECT_ID_RE.test(v) ? v : '';
}

/** Sidebar groups: Server, Home, then one group per work project, then the rest. */
export function groupWikis(wikis, projectNames = {}) {
  const groups = [];
  const isRef = w => w.kind === 'reference';
  const by = (kind) => wikis.filter(w => w.kind === kind);
  if (by('server').length) groups.push({ id: 'server', wikis: by('server') });
  if (by('home').length) groups.push({ id: 'home', wikis: by('home') });
  const work = wikis.filter(w => !isRef(w) && (w.kind === 'work-project' || (w.space || '').startsWith('ws_')));
  const seen = new Set();
  for (const w of work) {
    const key = w.project_id || w.space;
    if (seen.has(key)) continue;
    seen.add(key);
    groups.push({ id: `project:${key}`, title: projectNames[w.project_id] || w.title,
      project_id: w.project_id || '', wikis: work.filter(x => (x.project_id || x.space) === key) });
  }
  const rest = wikis.filter(w => !['server', 'home', 'work-project'].includes(w.kind) && !isRef(w) && !(w.space || '').startsWith('ws_'));
  if (rest.length) groups.push({ id: 'other', wikis: rest });
  // reference wikis (a vehicle manual, an imported handbook) come last and are muted: read, rarely written
  const refs = wikis.filter(isRef);
  if (refs.length) groups.push({ id: 'reference', wikis: refs, muted: true });
  return groups;
}

/** Depth-first rows of a tree for an ARIA `tree`: {node, depth, open, hasKids}. */
export function flattenTree(tree, openIds) {
  const out = [];
  const walk = (nodes, depth) => {
    for (const n of nodes) {
      const kids = n.children || [];
      const key = n.id || n.path;
      const open = openIds.has(key);
      out.push({ node: n, depth, open, hasKids: kids.length > 0, key });
      if (open && kids.length) walk(kids, depth + 1);
    }
  };
  walk(tree || [], 0);
  return out;
}

/** Path of titles from the root down to `id` ([] when absent). */
export function breadcrumbs(tree, id) {
  const walk = (nodes, trail) => {
    for (const n of nodes) {
      const t = [...trail, n];
      if (n.id === id) return t;
      const hit = walk(n.children || [], t);
      if (hit) return hit;
    }
    return null;
  };
  return (walk(tree || [], []) || []).map(n => ({ id: n.id, title: n.title }));
}

/** Every folder key on the way to `id`, so the tree can open itself on a deep link. */
export function ancestorKeys(tree, id) {
  const trail = breadcrumbs(tree, id);
  const keys = [];
  const walk = (nodes) => {
    for (const n of nodes) {
      if (trail.some(b => b.id === n.id && n.id !== id)) keys.push(n.id || n.path);
      else if (!n.id && (n.children || []).length && JSON.stringify(n).includes(`"id":"${id}"`)) keys.push(n.path);
      walk(n.children || []);
    }
  };
  walk(tree || []);
  return keys;
}

/**
 * The body with `[[wikilinks]]` turned into Markdown links the renderer understands:
 * a resolved link → `[label](#wp/<id>)`, an unresolved one → `[label](#wp-new/<title>)` so a click
 * offers to create it. Code blocks and inline code are left alone. `outgoing` is what
 * `GET /page/{id}/outgoing` returned (target_text → id).
 */
export function linkify(body, outgoing) {
  const ids = new Map();
  for (const l of outgoing || []) if (l.id) ids.set(String(l.target_text).toLowerCase().trim(), l.id);
  let fence = '';
  return String(body || '').split('\n').map((line) => {
    const f = /^\s{0,3}(```+|~~~+)/.exec(line);
    if (f) { const c = f[1][0]; fence = !fence ? c : (fence === c ? '' : fence); return line; }
    if (fence || !line.includes('[[')) return line;
    return line.split(/(`[^`]*`)/).map((part, i) => i % 2 ? part : part.replace(
      /(!?)\[\[([^\[\]\n|#]+?)(?:#([^\[\]\n|]*))?(?:\|([^\[\]\n]*))?\]\]/g,
      (_m, bang, target, anchor, label) => {
        if (bang) return `_(embed: ${target.trim()})_`;           // the server's /render expands embeds
        const name = target.trim();
        const shown = (label || name).trim();
        const id = ids.get(name.toLowerCase());
        return id ? `[${shown}](#wp/${id})` : `[${shown}](#wp-new/${encodeURIComponent(name)})`;
      })).join('');
  }).join('\n');
}

/** `#wp-new/<title>` → the title, else ''. */
export function newTitleFromHref(href) {
  const m = /^#wp-new\/(.+)$/.exec(String(href || ''));
  try { return m ? decodeURIComponent(m[1]) : ''; } catch { return ''; }
}

/** Parse the search box the way the server does, only to highlight operators in the UI. */
export function queryChips(q) {
  const chips = [];
  for (const m of String(q || '').matchAll(/(?:^|\s)(-?)(tag|path|file|type|status|prop):("[^"]*"|\S+)/g)) {
    chips.push({ op: m[2], value: m[3].replace(/^"|"$/g, ''), neg: !!m[1] });
  }
  return chips;
}

export const OPERATORS = ['tag:', 'path:', 'file:', 'type:', 'status:', 'prop:'];

/** Suggest links while typing `[[…`: titles and aliases that contain the fragment. */
export function suggestLinks(pages, fragment, limit = 8) {
  const f = String(fragment || '').toLowerCase().trim();
  if (!f) return [];
  const out = [];
  for (const p of pages) {
    const names = [p.title, ...(p.aliases || [])];
    const at = names.findIndex(n => n.toLowerCase().includes(f));
    if (at >= 0) out.push({ id: p.id, title: p.title, via: at === 0 ? '' : names[at], rank: names[at].toLowerCase().startsWith(f) ? 0 : 1 });
  }
  return out.sort((a, b) => a.rank - b.rank || a.title.localeCompare(b.title)).slice(0, limit);
}

/** Error code → i18n key; unknown codes fall back to the server's message. */
export function errorKey(code) {
  return {
    'wiki.disabled': 'nwiki.err_disabled', 'wiki.not_found': 'nwiki.err_not_found', 'wiki.forbidden': 'nwiki.err_forbidden',
    'wiki.stale': 'nwiki.err_stale', 'wiki.conflict': 'nwiki.err_conflict', 'wiki.secret': 'nwiki.err_secret',
    'wiki.too_large': 'nwiki.err_too_large', 'wiki.exists': 'nwiki.err_exists',
  }[code] || '';
}

/** What an edit conflict means for the editor: keep the person's text, show the server's. */
export function resolveStale(localBody, serverPage) {
  return { keep: localBody, server: serverPage.body, rev: serverPage.rev, same: localBody.trim() === String(serverPage.body || '').trim() };
}

// ── navigation (same behaviour as core:wiki on the phones) ────────────────────

const keyOf = n => n.id || n.path;

function findNode(tree, key) {
  const walk = (nodes) => {
    for (const n of nodes || []) {
      if (keyOf(n) === key) return n;
      const hit = walk(n.children);
      if (hit) return hit;
    }
    return null;
  };
  return walk(tree);
}

/** Direct children of a page (or folder key), in tree order: `{id, title, path, count}`; [] for a leaf. */
export function childrenOf(tree, id) {
  const n = findNode(tree, id);
  return ((n && n.children) || []).map(c => ({ id: c.id || null, title: c.title, path: c.path || '', count: (c.children || []).length }));
}

/** Previous and next page among the pages that share this page's parent: `{prev, next}` (null at the ends). */
export function siblings(tree, id) {
  const walk = (nodes) => {
    const pages = (nodes || []).filter(n => n.id);
    const at = pages.findIndex(n => n.id === id);
    if (at >= 0) {
      const pick = n => (n ? { id: n.id, title: n.title } : null);
      return { prev: pick(pages[at - 1]), next: pick(pages[at + 1]) };
    }
    for (const n of nodes || []) { const hit = walk(n.children); if (hit) return hit; }
    return null;
  };
  return walk(tree) || { prev: null, next: null };
}

/** Plain text of a heading: inline markers and link syntax removed. */
function plainHeading(s) {
  return String(s)
    .replace(/!?\[\[([^\]|]*\|)?([^\]]*)\]\]/g, '$2')
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/[`*_~]/g, '')
    .trim();
}

/**
 * Headings of a Markdown body: `[{level, text, id, index}]`. Front matter and fenced code are skipped.
 * `id` is `nw-h-<index>`: the view stamps the same ids on the rendered headings, in document order.
 */
export function outline(markdown) {
  const lines = String(markdown || '').replace(/\r\n?/g, '\n').split('\n');
  let at = 0;
  if (/^---[ \t]*$/.test(lines[0] || '')) {
    const end = lines.findIndex((l, i) => i > 0 && /^(---|\.\.\.)[ \t]*$/.test(l));
    if (end > 0 && lines.slice(1, end).some(l => /^[\w"'. -]+\s*:/.test(l))) at = end + 1;
  }
  const out = [];
  let fence = '';
  for (let i = at; i < lines.length; i++) {
    const f = /^ {0,3}(`{3,}|~{3,})/.exec(lines[i]);
    if (f) { const c = f[1][0]; fence = !fence ? c : (fence === c ? '' : fence); continue; }
    if (fence) continue;
    const m = /^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$/.exec(lines[i]);
    if (m && plainHeading(m[2])) out.push({ level: m[1].length, text: plainHeading(m[2]), id: `nw-h-${out.length}`, index: out.length });
  }
  return out;
}

/** A trail of crumbs shortened to at most `max` items: first, an ellipsis item holding the hidden ones, then the last ones. */
export function crumbsCollapsed(trail, max = 4) {
  const list = trail || [];
  const m = Math.max(3, max | 0);
  if (list.length <= m) return list.slice();
  const tail = list.slice(list.length - (m - 2));
  return [list[0], { ellipsis: true, hidden: list.slice(1, list.length - (m - 2)) }, ...tail];
}

/** The "recently opened" list: newest first, no duplicates, at most `max`. */
export function pushRecent(list, item, max = 8) {
  if (!item || !item.id) return (list || []).slice(0, max);
  return [{ id: item.id, title: item.title || '' }, ...(list || []).filter(x => x && x.id !== item.id)].slice(0, max);
}

/**
 * The path inside the wiki's `_assets/` folder that a page-relative image address points at, decoded
 * (`../../_assets/siyuan/a%201.jpeg` from `chap/sec/_index.md` is `siyuan/a 1.jpeg`), or '' when the address is
 * absolute, a URL, climbs out of the wiki, or lands anywhere but `_assets/`. Kotlin `WikiLogic.assetPath` is the same
 * function; both are driven by the same case table (`wiki-asset-url.test.mjs`, `WikiLogicTest`).
 */
export function assetPath(pagePath, url) {
  const u = String(url || '');
  if (/^([a-z][a-z0-9+.-]*:|\/)/i.test(u)) return '';
  const parts = String(pagePath || '').split('/').slice(0, -1);
  for (const seg of u.split('?')[0].split('#')[0].split('/')) {
    if (seg === '..') { if (!parts.length) return ''; parts.pop(); } else if (seg && seg !== '.') { let d = seg; try { d = decodeURIComponent(seg); } catch { /* keep as written */ } parts.push(d); }
  }
  return parts[0] === '_assets' && parts.length >= 2 ? parts.slice(1).join('/') : '';
}

/**
 * Image resolver for renderMarkdown: a page-relative path that lands in the wiki's `_assets/` folder (the importers write
 * `../_assets/siyuan/x.jpeg`) becomes the authenticated asset route; anything else is returned as it is.
 * `base` is the public prefix of the assistant API (same cookie as the page calls).
 */
export function assetUrl(page, url, base) {
  const u = String(url || '');
  if (!page) return u;
  const rest = assetPath(page.path, u);
  if (!rest) return u;
  return `${base}/v1/wiki/wikis/${encodeURIComponent(page.space)}/${encodeURIComponent(page.wiki)}/assets/${rest.split('/').map(encodeURIComponent).join('/')}`;
}

/** Wikilink resolver for renderMarkdown: target text → `#wp/<id>` or null. Outgoing links first, then titles and aliases. */
export function wikilinkResolver(outgoing, pages) {
  const ids = new Map();
  const add = (name, id) => { const k = String(name || '').toLowerCase().trim(); if (k && id && !ids.has(k)) ids.set(k, id); };
  for (const l of outgoing || []) if (l.id) add(l.target_text, l.id);
  for (const p of pages || []) { add(p.title, p.id); for (const a of p.aliases || []) add(a, p.id); }
  return (target) => { const id = ids.get(String(target || '').toLowerCase().trim()); return id ? pageHash(id) : null; };
}

/** Can pages be added to this wiki? The server says writable; a reference wiki and a SiYuan source stay as they are (same rule as the apps). */
export function canCreateIn(wiki) {
  if (!wiki || wiki.writable !== true) return false;
  const kind = String(wiki.kind || '').toLowerCase();
  return kind !== 'reference' && kind !== 'siyuan';
}

/** Why a page cannot be edited: '' (it can), 'wiki' (a read-only wiki) or 'siyuan' (imported from SiYuan, read-only). */
export function readOnlyReason(page, wiki) {
  const props = (page && page.props) || {};
  const src = String(props.import_kind || props.source || (page && page.source) || '').toLowerCase();
  if (src === 'siyuan' || String((wiki && wiki.kind) || '').toLowerCase() === 'siyuan') return 'siyuan';
  if (wiki && wiki.writable === false) return 'wiki';
  return '';
}

/** The words of a search box that should be marked in a snippet: operators (`tag:x`) and `-excluded` words are not. */
export function searchTerms(q) {
  const out = [];
  for (const raw of String(q || '').match(/"[^"]*"|\S+/g) || []) {
    if (/^-/.test(raw) || /^(tag|path|file|type|status|prop):/i.test(raw)) continue;
    const w = raw.replace(/^"|"$/g, '').trim().toLowerCase();
    if (w && !out.includes(w)) out.push(w);
  }
  return out.sort((a, b) => b.length - a.length);
}

/**
 * Split TEXT into `[{t, hit}]` around the terms, case-insensitive. The caller escapes each piece on its own, so a mark is never
 * inserted into already-escaped HTML and a snippet that contains `<script>` stays text.
 */
export function splitHits(text, terms) {
  const src = String(text || '');
  const ts = (terms || []).filter(Boolean);
  if (!src || !ts.length) return src ? [{ t: src, hit: false }] : [];
  const low = src.toLowerCase();
  const spans = [];
  for (const t of ts) {
    for (let i = low.indexOf(t); i >= 0; i = low.indexOf(t, i + t.length)) spans.push([i, i + t.length]);
  }
  spans.sort((a, b) => a[0] - b[0] || b[1] - a[1]);
  const out = [];
  let at = 0;
  for (const [a, b] of spans) {
    if (b <= at) continue;
    const from = Math.max(a, at);
    if (from > at) out.push({ t: src.slice(at, from), hit: false });
    out.push({ t: src.slice(from, b), hit: true });
    at = b;
  }
  if (at < src.length) out.push({ t: src.slice(at), hit: false });
  return out;
}

/** The "pinned pages" list: toggles an entry in; newest pin first; capped. */
export function togglePin(list, item, max = 20) {
  if (!item || !item.id) return (list || []).slice(0, max);
  const has = (list || []).some(x => x && x.id === item.id);
  if (has) return list.filter(x => x && x.id !== item.id);
  return [{ id: item.id, title: item.title || '' }, ...(list || [])].slice(0, max);
}
export const isPinned = (list, id) => (list || []).some(x => x && x.id === id);
/** Keep the stored title of a pinned or recent entry in step with the page (a rename). */
export function retitle(list, id, title) {
  return (list || []).map(x => (x && x.id === id ? { ...x, title } : x));
}

/** A search hit with its place: «Wiki / Parent / …» from the hit's path, for the result row. */
export function hitPlace(hit, wikis) {
  const w = (wikis || []).find(x => x.space === hit.space && x.slug === hit.wiki);
  const dirs = String(hit.path || '').split('/').slice(0, -1).filter(d => d !== '_index.md');
  return [w ? w.title : hit.wiki, ...dirs].filter(Boolean).join(' / ');
}

/** Duplicate keeps the original's name visible: «<title> (copy)» in the person's language comes from i18n, this only trims. */
export const duplicateTitle = (title, suffix) => `${String(title || '').trim()} ${suffix}`.trim().slice(0, 200);

/** Is this wiki a reference one (muted, read-only by nature)? */
export const isReference = w => !!w && w.kind === 'reference';

/** Fuzzy rank of `name` for `q` (both lower case): 0 prefix, 1 word start, 2 contains, 3 letters in order, 9 no match. */
export function fuzzyRank(name, q) {
  if (!q) return 0;
  const n = String(name || '').toLowerCase();
  if (n.startsWith(q)) return 0;
  if (n.split(/[\s\-_/.:]+/).some(w => w.startsWith(q))) return 1;
  if (n.includes(q)) return 2;
  let at = 0;
  for (const ch of q) { at = n.indexOf(ch, at); if (at < 0) return 9; at++; }
  return q.length >= 3 ? 3 : 9;
}

/**
 * The quick switcher (Ctrl/Cmd-K): what to offer for what was typed. Nothing typed = pinned, then recent. Typed = pages of the open wiki,
 * pinned and recent ones first among equals, matched on title and aliases. Each item is `{id, title, via, group}`; `group` says where it comes from.
 */
export function switcherItems(query, { pins = [], recent = [], pages = [], limit = 12 } = {}) {
  const q = String(query || '').trim().toLowerCase();
  const seen = new Set();
  const out = [];
  const add = (it) => { if (it && it.id && !seen.has(it.id)) { seen.add(it.id); out.push(it); } };
  if (!q) {
    pins.forEach(p => add({ id: p.id, title: p.title, via: '', group: 'pin' }));
    recent.forEach(p => add({ id: p.id, title: p.title, via: '', group: 'recent' }));
    return out.slice(0, limit);
  }
  const fav = new Set([...pins, ...recent].map(x => x.id));
  const scored = [];
  for (const p of [...pins, ...recent, ...pages]) {
    if (!p || !p.id) continue;
    const names = [p.title, ...(p.aliases || [])];
    let best = 9, via = '';
    names.forEach((nm, i) => { const r = fuzzyRank(nm, q); if (r < best) { best = r; via = i === 0 ? '' : nm; } });
    if (best < 9) scored.push({ id: p.id, title: p.title, via, rank: best + (fav.has(p.id) ? -0.5 : 0), group: 'page' });
  }
  scored.sort((a, b) => a.rank - b.rank || a.title.localeCompare(b.title));
  scored.forEach(add);
  return out.slice(0, limit);
}

/** The languages offered for a code block (empty = plain text). Kotlin `WikiLogic.CODE_LANGS` is the same list; both highlighters know every one. */
export const CODE_LANGS = ['', 'javascript', 'typescript', 'python', 'bash', 'json', 'yaml', 'sql', 'html', 'css', 'go', 'rust', 'kotlin', 'swift', 'java', 'cpp', 'markdown'];
