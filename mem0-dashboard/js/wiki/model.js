// SPDX-License-Identifier: AGPL-3.0-only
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
  const by = (kind) => wikis.filter(w => w.kind === kind);
  if (by('server').length) groups.push({ id: 'server', wikis: by('server') });
  if (by('home').length) groups.push({ id: 'home', wikis: by('home') });
  const work = wikis.filter(w => w.kind === 'work-project' || (w.space || '').startsWith('ws_'));
  const seen = new Set();
  for (const w of work) {
    const key = w.project_id || w.space;
    if (seen.has(key)) continue;
    seen.add(key);
    groups.push({ id: `project:${key}`, title: projectNames[w.project_id] || w.title,
      project_id: w.project_id || '', wikis: work.filter(x => (x.project_id || x.space) === key) });
  }
  const rest = wikis.filter(w => !['server', 'home', 'work-project'].includes(w.kind) && !(w.space || '').startsWith('ws_'));
  if (rest.length) groups.push({ id: 'other', wikis: rest });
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
 * Image resolver for renderMarkdown: a page-relative path that lands in the wiki's `_assets/` folder (the importers write
 * `../_assets/siyuan/x.jpeg`) becomes the authenticated asset route; anything else is returned as it is.
 * `base` is the public prefix of the assistant API (same cookie as the page calls).
 */
export function assetUrl(page, url, base) {
  const u = String(url || '');
  if (!page || /^([a-z][a-z0-9+.-]*:|\/)/i.test(u)) return u;
  const parts = String(page.path || '').split('/').slice(0, -1);
  for (const seg of u.split('?')[0].split('#')[0].split('/')) {
    if (seg === '..') { if (!parts.length) return u; parts.pop(); } else if (seg && seg !== '.') { let d = seg; try { d = decodeURIComponent(seg); } catch { /* keep as written */ } parts.push(d); }
  }
  if (parts[0] !== '_assets' || parts.length < 2) return u;
  return `${base}/v1/wiki/wikis/${encodeURIComponent(page.space)}/${encodeURIComponent(page.wiki)}/assets/${parts.slice(1).map(encodeURIComponent).join('/')}`;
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
