// SPDX-License-Identifier: MPL-2.0
/**
 * Wiki section — SiYuan notes. README.md §"Wiki" (two columns: 250px tree +
 * note), UI refactor plan §2.1, §2.3, §3.3 (restyling and i18n in the
 * same `innerHTML`).
 *
 * TWO LIVE FAULTS FOUND HERE, BOTH SILENT
 * ---------------------------------------
 * 1. `toast` was used in six places (save, append, create) but **was not
 *    imported**: every successful save ended with a ReferenceError
 *    right after the PUT. The note really was written, the confirmation was not, and the
 *    surrounding `catch` showed «Errore: toast is not defined» on an operation
 *    that had succeeded — the best way to teach people not to trust it.
 * 2. Opening a note from the list didn't work. The list comes from
 *    `/rag/sources`, where the `doc_id` is `siyuan:<blockid>`, and that value
 *    ended up as is in `/v1/knowledge/doc/{id}`. Verified against
 *    production: SiYuan answers `{"code":-1,"msg":"invalid ID argument"}` with
 *    **HTTP 200**, so `r.ok` was true, the markdown was empty and the note
 *    appeared as «Documento vuoto o non trovato». Only search results
 *    could be opened, because they carry the bare `rootID`. The prefix is now
 *    stripped in one place only (`blockId`), and the body's `code` is checked.
 *
 * WHERE THE TREE COMES FROM (updated 2026-11-16, SPEC §237)
 * ---------------------------------------------------------
 * It used to be the list **already indexed in the RAG** (`/rag/sources`), which carries
 * neither path nor folders: a flat alphabetical list. Now it comes from
 * `GET /v1/knowledge/tree` (eri-brain-api, owner only): each document with its
 * SiYuan storage `path`, i.e. the real chain of parents; the
 * construction lives in `wiki-model.js` (pure, with tests). If the route doesn't answer
 * (not the owner, SiYuan off) we fall back to the old list, shown
 * as a flat notebook per owner: never an empty tab.
 * The RAG is still used for the chunk counts in the note's footer.
 * The address is `#wiki/<id>`: it survives reload and the Back button.
 *
 * WHAT OF THE DESIGN WAS NOT DONE, AND WHY (measured, not out of laziness)
 * ------------------------------------------------------------------------
 * · The TAGS at the bottom of the note (`#homelab`, `#networking`). In the real notes
 *   there are none: verified on three documents, zero occurrences of both the
 *   SiYuan `#tag#` syntax and a `tags=` attribute in the kramdown IALs.
 *   A row of tags that never appears is dead code; when tags
 *   exist, the place is the `.wiki-foot` row.
 * · «2 MEMORIE COLLEGATE» in `--violet`. A note↔memory link does not
 *   exist in the data model, and the obvious substitute — searching for the note's title
 *   among the memories — is **measurably meaningless**: on
 *   `POST /v1/memories/search/` the nonsense query «zzz nota inesistente xyz»
 *   scores 0.476-0.495, i.e. **higher** than the top result for
 *   «adguard.md» (0.470). With that distribution any threshold produces
 *   «5 memorie collegate» under every note, invoices included. In its place, at the
 *   bottom of the note, there are two true facts: how many chunks of this note are in
 *   the index, and whether the notebook distills its notes into memories
 *   (`distill_to_memory`), which is the wiki↔memories relationship that really exists.
 */
import { RAG } from '../api.js';
import { escHtml, toast, modal, empty, mdToHtml, icon, orb } from '../ui.js';
import { t, n } from '../i18n.js';
import {
  buildTree, flatDocs, breadcrumb, expandTo, visibleRows, parseRoute, buildRoute, isWikiHash,
  trail, siblings, buildToc, rankTitles, splitMatch, clipMarked, touchRecent, togglePin, pruneIds, shortcutAction,
} from './wiki-model.js';

const TREE_KEY = 'sb-wiki-tree';   // open folders and closed notebooks, per device

let root, treeEl, noteEl, inputEl;
let notebooks = [];   // {id, name, owner_id, distill_to_memory}
let tree = { books: [], byId: new Map() };   // the real tree (wiki-model.js)
let treeMode = 'tree';        // 'tree' | 'flat' (SiYuan did not answer: indexed list only)
let treeState = 'loading';    // 'loading' | 'ready' | 'error'
let treeError = '';
let expanded = new Set();     // ids of the documents whose children are shown
let closedBooks = new Set();  // `book:<id>` of the notebooks the person closed
let chunksById = new Map();   // RAG chunk count per note id, filled in the background
let ragLoaded = false;
let current = null;   // nota aperta: {id, title}
let rawMd = '';       // kramdown of the open note, source for editing
let searchTimer = null;
let loadSeq = 0;      // a slow answer for an old note must not paint over a newer one
let hashBound = false;

/* `/rag/sources` numbers SiYuan documents as `siyuan:<blockid>`; SiYuan
 * only knows the blockid. The conversion lives here and nowhere else. */
const blockId = docId => String(docId || '').replace(/^siyuan:/, '');

function loadTreeState() {
  try {
    const j = JSON.parse(localStorage.getItem(TREE_KEY) || '{}');
    expanded = new Set(Array.isArray(j.open) ? j.open.filter(x => typeof x === 'string') : []);
    closedBooks = new Set(Array.isArray(j.closed) ? j.closed.filter(x => typeof x === 'string') : []);
  } catch { expanded = new Set(); closedBooks = new Set(); }
}
function saveTreeState() {
  // Only ids that still exist: a deleted note must not keep a slot forever.
  const open = [...expanded].filter(id => tree.byId.has(id)).slice(0, 500);
  try { localStorage.setItem(TREE_KEY, JSON.stringify({ open, closed: [...closedBooks] })); } catch { /* private window: not remembered */ }
}

export async function init(el) {
  root = el;
  // A fresh container: nothing is open until the address or a click says so.
  current = null; rawMd = ''; loadSeq++;
  // Colors, hover, active state and the two columns live in css/components.css
  // («Wiki» block): §2.3 forbids leaving inline a value that changes with the
  // theme or with a state. Only the tree indentations stay inline, which
  // depend on the level and are one-off layout.
  el.innerHTML = `
    <section class="wiki" aria-label="${escHtml(t('tab.wiki.region'))}">
      <div class="wiki-side">
        <div class="wiki-tools">
          <div class="wiki-field">
            <span class="wiki-glyph" aria-hidden="true">${icon('search', { size: 19 })}</span>
            <input id="wiki-q" class="wiki-input" type="search" autocomplete="off"
                   spellcheck="false" aria-keyshortcuts="/"
                   placeholder="${escHtml(t('tab.wiki.placeholder'))}"
                   aria-label="${escHtml(t('tab.wiki.input_label'))}">
            <kbd class="wiki-kbd" aria-hidden="true">/</kbd>
          </div>
          <button type="button" class="wiki-new" data-action="new"
                  title="${escHtml(t('tab.wiki.new'))}"
                  aria-label="${escHtml(t('tab.wiki.new'))}">${icon('add', { size: 20 })}</button>
        </div>
        <div id="wiki-quick" class="wiki-quick"></div>
        <h2 class="wiki-tree-label" id="wiki-tree-label">${escHtml(t('tab.wiki.tree_label'))}</h2>
        <div id="wiki-tree" class="wiki-tree" aria-labelledby="wiki-tree-label"></div>
      </div>
      <article class="wiki-note" id="wiki-note" aria-live="polite"></article>
    </section>`;
  treeEl = el.querySelector('#wiki-tree');
  noteEl = el.querySelector('#wiki-note');
  inputEl = el.querySelector('#wiki-q');

  root.addEventListener('click', onClick);
  // Typing searches after a short pause (titles are already on screen); Enter
  // opens the first title, or searches the text if there are none. SiYuan's full-text
  // search costs 20-35 ms measured: no long debounce.
  inputEl.addEventListener('keydown', onSearchKey);
  treeEl.addEventListener('keydown', onListKey);
  inputEl.addEventListener('input', () => {
    clearTimeout(searchTimer);
    const q = inputEl.value.trim();
    if (!q) { clearSearch(); return; }
    renderResults(q, null);   // the titles at once, the text when SiYuan answers
    searchTimer = setTimeout(() => search(q), 250);
  });

  noteEl.innerHTML = placeholder(t('tab.wiki.pick'));
  loadTreeState(); loadNav();
  if (!keyBound) { keyBound = true; window.addEventListener('keydown', onGlobalKey); }
  if (!hashBound) { hashBound = true; window.addEventListener('hashchange', onHash); }
  await loadTree();
  // A deep link (`#wiki/<id>`) opens its note; the tree opens up to it.
  const id = parseRoute(location.hash);
  if (id) openNote(id);
}

export async function refresh() {
  if (!root) return;
  const q = inputEl?.value.trim();
  if (q) await search(q);
  else await loadTree();
}

// ── albero ───────────────────────────────────────────────────────────────────

async function loadTree() {
  treeState = 'loading';
  treeEl.innerHTML = waiting(t('tab.wiki.loading_tree'));
  try {
    notebooks = await fetch('/api/v1/siyuan/notebooks')
      .then(r => r.ok ? r.json() : { notebooks: [] })
      .then(j => j.notebooks || [])
      .catch(() => []);   // SiYuan off: fall back to the RAG documents only

    // The real tree: every document with its storage path (owner-only route).
    const treeJson = await fetch('/api/v1/knowledge/tree')
      .then(r => r.ok ? r.json() : null)
      .catch(() => null);
    // `WIKI_SIYUAN_SOURCE=off` (the server says `siyuan_source: false`): the pages live in the native
    // wiki now. No SiYuan tree, no RAG fallback list: a pointer to the native wiki instead.
    if (treeJson && treeJson.siyuan_source === false) {
      treeState = 'ready';
      treeEl.innerHTML = `<p class="settings-note"><a href="wiki.html">${escHtml(t('nwiki.switch_wiki'))}</a></p>`;
      return;
    }
    const docs = treeJson && Array.isArray(treeJson.docs) ? treeJson.docs : null;
    const rag = loadRag();   // chunk counts; and the whole list when the tree route fails
    if (docs) {
      treeMode = 'tree';
      tree = buildTree(docs, notebooks);
      rag.then(() => { if (current) renderFoot(); });
    } else {
      treeMode = 'flat';
      tree = await rag.then(flatFromRag);
    }
    treeState = 'ready';
    if (current) expandTo(tree, current.id, expanded);
    renderTree();
  } catch (e) {
    treeState = 'error'; treeError = e.message;
    renderTree();
  }
}

/** `/rag/sources` of every notebook owner: chunk counts, and the flat fallback. */
async function loadRag() {
  // A notebook with no assigned owner ends up in the RAG anyway under the ingest's
  // fallback user ('family'): always asking for it avoids the wiki
  // appearing empty until someone has opened Settings → Sources.
  const owners = [...new Set(notebooks.map(x => x.owner_id).filter(Boolean))];
  if (!owners.length) owners.push('family');
  const out = [];
  const seen = new Set();
  await Promise.all(owners.map(async owner => {
    try {
      const r = await fetch(`${RAG}/sources?user_id=${encodeURIComponent(owner)}&source=siyuan`);
      if (!r.ok) return;
      const list = [];
      for (const doc of (await r.json()).sources || []) {
        if (seen.has(doc.doc_id)) continue;   // same document on two scopes
        seen.add(doc.doc_id);
        list.push({
          id: blockId(doc.doc_id),
          // The title is the file name: the trailing `.md` is transport
          // noise, not part of the note's name.
          title: (doc.title || doc.doc_id || '').replace(/\.md$/, '') || t('tab.wiki.untitled'),
          chunks: Number(doc.chunks) || 0,
        });
      }
      out.push({ owner, list });
    } catch { /* this owner is missing: the others still count */ }
  }));
  chunksById = new Map(out.flatMap(o => o.list.map(x => [x.id, x.chunks])));
  ragLoaded = true;
  return out;
}

/** The old list as a tree of one flat book per owner: nothing is lost. */
function flatFromRag(out) {
  const docs = [];
  const books = [];
  for (const { owner, list } of out) {
    if (!list.length) continue;
    const own = notebooks.filter(nb => nb.owner_id === owner);
    const single = own.length === 1 ? own[0] : null;
    const box = single ? single.id : `owner-${owner}`;
    books.push({ id: box, name: single ? single.name : t('tab.wiki.owner_group', { owner }) });
    docs.push(...flatDocs(list, box));
  }
  return buildTree(docs, books);
}

function renderTree() {
  if (treeState === 'loading') { treeEl.innerHTML = waiting(t('tab.wiki.loading_tree')); return; }
  if (treeState === 'error') {
    treeEl.innerHTML = `<div class="wiki-state" role="alert">${escHtml(t('tab.wiki.tree_error', { message: treeError }))}
      <button type="button" class="btn" data-action="retry">${escHtml(t('tab.wiki.retry'))}</button></div>`;
    return;
  }
  if (!tree.books.length) {
    treeEl.innerHTML = `<div class="wiki-state">${escHtml(t('tab.wiki.empty_tree'))}
      <button type="button" class="btn btn--primary" data-action="new">${escHtml(t('tab.wiki.new'))}</button></div>`;
    return;
  }
  const rows = visibleRows(tree, expanded, closedBooks);
  treeEl.setAttribute('role', 'tree');
  treeEl.innerHTML = (treeMode === 'flat'
    ? '<p class="wiki-hint">' + escHtml(t('tab.wiki.tree_fallback')) + '</p>' : '') + rows.map(rowHtml).join('');
  // The open note is in view: a long tree must not hide where you are.
  renderQuick();
  // Scroll the tree's own box, never the page: scrollIntoView would also move
  // the whole page under the person's eyes.
  const act = treeEl.querySelector('.wiki-node.active');
  if (act) {
    const tr = treeEl.getBoundingClientRect(), ar = act.getBoundingClientRect();
    if (ar.top < tr.top) treeEl.scrollTop -= tr.top - ar.top;
    else if (ar.bottom > tr.bottom) treeEl.scrollTop += ar.bottom - tr.bottom;
  }
}

/* One sidebar row. Built by concatenation with every value through escHtml, in
 * one place: the markup of a tree row has many small attributes, and spreading
 * them over template interpolations is how an unescaped one slips in. */
function rowHtml(r) {
  // The spec's indentation is `8px + level·16px`. It is inline because
  // it depends on the tree level.
  const pad = 8 + r.depth * 16;
  const name = escHtml(r.title || t('tab.wiki.untitled'));
  if (r.kind === 'book') {
    return '<div class="wiki-row wiki-row--book" role="treeitem" aria-level="1" aria-expanded="' + escHtml(String(r.open)) + '">'
      + '<button type="button" class="wiki-node wiki-node--book" data-action="toggle-book" data-key="' + escHtml(r.key)
      + '" style="padding-left:' + escHtml(String(pad)) + 'px">'
      + '<span class="wiki-node-glyph" aria-hidden="true">' + icon(r.open ? 'folder_open' : 'folder', { size: 17 }) + '</span>'
      + '<span class="wiki-node-name">' + name + '</span>'
      + '<span class="wiki-node-count">' + escHtml(n(r.count)) + '</span></button></div>';
  }
  const active = !!(current && current.id === r.id);
  const twist = r.hasKids
    ? '<button type="button" class="wiki-twist ' + (r.open ? 'open' : 'shut') + '" data-action="toggle" data-id="' + escHtml(r.id)
      + '" aria-label="' + escHtml(t('tab.wiki.toggle_label', { name: r.title })) + '">' + icon('chevron_right', { size: 16 }) + '</button>'
    : '<span class="wiki-twist wiki-twist--none" aria-hidden="true"></span>';
  return '<div class="wiki-row" role="treeitem" aria-level="' + escHtml(String(r.depth + 1)) + '"'
    + (r.hasKids ? ' aria-expanded="' + escHtml(String(r.open)) + '"' : '')
    + ' aria-selected="' + escHtml(String(active)) + '">'
    + '<span class="wiki-node' + (active ? ' active' : '') + '" style="padding-left:' + escHtml(String(pad - 4)) + 'px">' + twist
    + '<button type="button" class="wiki-open" data-action="open" data-id="' + escHtml(r.id) + '"' + (active ? ' aria-current="page"' : '') + '>'
    + '<span class="wiki-node-glyph" aria-hidden="true">' + icon('description', { size: 16 }) + '</span>'
    + '<span class="wiki-node-name">' + name + '</span></button></span></div>';
}

/* The breadcrumb's trail, same reasoning: folders are links, the notebook and
 * the current note are text. */
function crumbsHtml(crumbs, shownTitle) {
  const sep = '<span class="wiki-crumb-sep" aria-hidden="true">›</span>';
  return crumbs.slice(0, -1).map(c => {
    const label = escHtml(c.title || t('tab.wiki.untitled'));
    return c.kind === 'book'
      ? '<span class="wiki-crumb">' + label + '</span>' + sep
      : '<button type="button" class="wiki-crumb wiki-crumb--link" data-action="open" data-id="' + escHtml(c.id) + '">' + label + '</button>' + sep;
  }).join('') + '<span class="wiki-crumb-current" aria-current="page">' + escHtml(shownTitle) + '</span>';
}

// ── search and quick open ─────────────────────────────────────────────────────
// While typing, matching titles appear IMMEDIATELY (computed on the tree already
// in memory, no call), and shortly after the text found by SiYuan. «/»
// brings the cursor here from anywhere on the page; Ctrl/Cmd+K is not touched,
// it is the global «Chiedi al brain» palette.

let searchSeq = 0;

/** `[{text, hit}]` as escaped HTML: the matches wrapped in <mark>. One place, one escape. */
function segsHtml(segs) {
  return segs.map(g => g.hit ? '<mark>' + escHtml(g.text) + '</mark>' : escHtml(g.text)).join('');
}

function hitHtml(id, path, textHtml) {
  return '<li><button type="button" class="wiki-hit" data-action="open" data-id="' + escHtml(id) + '">'
    + '<span class="wiki-hit-path">' + path + '</span>'
    + (textHtml ? '<span class="wiki-hit-text">' + textHtml + '</span>' : '') + '</button></li>';
}

/** `text` is null while SiYuan has not answered, an array when it has, an Error if it failed. */
function renderResults(q, text) {
  treeEl.removeAttribute('role');
  const titles = rankTitles(tree, q, 10);
  let html = '';
  if (titles.length) {
    html += '<h3 class="wiki-tree-sub">' + escHtml(t('tab.wiki.results_titles')) + '</h3><ul class="wiki-hits">'
      + titles.map(h => hitHtml(h.id, escHtml(h.where || tree.byId.get(h.id)?.hpath || ''), segsHtml(splitMatch(h.title, q)))).join('') + '</ul>';
  }
  html += '<h3 class="wiki-tree-sub">' + escHtml(t('tab.wiki.results_text')) + '</h3>';
  if (text === null) {
    html += waiting(t('tab.wiki.searching'));
  } else if (text instanceof Error) {
    html += empty(t('tab.wiki.error', { message: text.message }));
  } else if (!text.length) {
    html += empty(t('tab.wiki.no_results', { query: q }));
  } else {
    html += '<ul class="wiki-hits">' + text.map(b => {
      // `rootID` is the document that contains the block: opening the block
      // means opening its note, and it is what makes navigable a
      // result that points to a heading or a paragraph in the middle of the text.
      const path = String(b.hPath || '').replace(/^\//, '') || t('tab.wiki.untitled');
      return hitHtml(b.rootID || b.id, escHtml(path), segsHtml(clipMarked(b.content)));
    }).join('') + '</ul>';
  }
  treeEl.innerHTML = html;
  const quick = root.querySelector('#wiki-quick');
  if (quick) quick.innerHTML = '';
}

/**
 * SiYuan's `fullTextSearchBlock` returns the block text with the
 * highlighting **already inside**: `content` literally contains
 * `<mark>caddy</mark>.md` (verified against production). `clipMarked`
 * (wiki-model.js) splits it into plain-text pieces with the «highlighted» flag
 * and `segsHtml` escapes each piece: no SiYuan HTML ever reaches the page,
 * and the result remains a window around the first term found instead of
 * the first 180 characters, where the term often isn't.
 */
async function search(q) {
  if (!q) { clearSearch(); return; }
  const seq = ++searchSeq;
  renderResults(q, null);
  try {
    const r = await fetch('/api/v1/knowledge/search', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query: q, limit: 20 }),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const blocks = ((await r.json()).data || {}).blocks || [];
    if (seq === searchSeq) renderResults(q, blocks);
  } catch (e) {
    if (seq === searchSeq) renderResults(q, e);
  }
}

function clearSearch() {
  searchSeq++;
  renderTree();
}

function onSearchKey(e) {
  if (e.key === 'Escape') { e.preventDefault(); inputEl.value = ''; clearTimeout(searchTimer); clearSearch(); return; }
  if (e.key === 'ArrowDown') { e.preventDefault(); (treeEl.querySelector('.wiki-hit') || treeEl.querySelector('.wiki-open'))?.focus(); return; }
  if (e.key !== 'Enter') return;
  e.preventDefault();
  clearTimeout(searchTimer);
  const q = inputEl.value.trim();
  // Enter opens the best title straight away; the text search is for «find where I wrote it».
  const best = q && treeEl.querySelector('.wiki-hit');
  if (best) { navigate(best.dataset.id); inputEl.blur(); } else search(q);
}

/** Arrow keys move between results (and between tree rows) once focus is in the list. */
function onListKey(e) {
  if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
  const items = [...treeEl.querySelectorAll('.wiki-hit, .wiki-open, .wiki-twist, .wiki-node--book')];
  const i = items.indexOf(document.activeElement);
  if (i === -1) return;
  e.preventDefault();
  if (e.key === 'ArrowUp' && i === 0) { inputEl.focus(); return; }
  items[Math.max(0, Math.min(items.length - 1, i + (e.key === 'ArrowDown' ? 1 : -1)))]?.focus();
}

let keyBound = false;
function onGlobalKey(e) {
  if (!root || !root.isConnected) return;
  if (shortcutAction(e) !== 'search') return;
  e.preventDefault();
  inputEl.focus(); inputEl.select();
}

// ── recenti e fissate ────────────────────────────────────────────────────────

let pins = [];
let recent = [];
const NAV_KEY = 'sb-wiki-nav';

function loadNav() {
  try {
    const j = JSON.parse(localStorage.getItem(NAV_KEY) || '{}');
    pins = Array.isArray(j.pins) ? j.pins.filter(x => typeof x === 'string') : [];
    recent = Array.isArray(j.recent) ? j.recent.filter(x => typeof x === 'string') : [];
  } catch { pins = []; recent = []; }
}
function saveNav() {
  try { localStorage.setItem(NAV_KEY, JSON.stringify({ pins, recent })); } catch { /* private window: not remembered */ }
}

/** Pinned and recent notes above the tree, only when there is something to show. */
function renderQuick() {
  const el = root.querySelector('#wiki-quick');
  if (!el) return;
  const pinned = pruneIds(pins, tree);
  const rec = pruneIds(recent, tree).filter(id => !pinned.includes(id)).slice(0, 5);
  const list = (ids, label) => ids.length
    ? '<h3 class="wiki-tree-sub">' + escHtml(label) + '</h3><ul class="wiki-hits wiki-quick-list">'
      + ids.map(id => {
        const node = tree.byId.get(id);
        const where = trail(tree, id).slice(0, -1).map(x => x.title).join(' › ');
        return hitHtml(id, escHtml(where), '<strong>' + escHtml(node.title || t('tab.wiki.untitled')) + '</strong>');
      }).join('') + '</ul>' : '';
  el.innerHTML = list(pinned, t('tab.wiki.quick_pinned')) + list(rec, t('tab.wiki.quick_recent'));
}

// ── nota ─────────────────────────────────────────────────────────────────────

function titleOfId(id) { return tree.byId.get(id)?.title || ''; }

/** Opens a note by changing the hash; `onHash` does the loading. A click on the
 * note that is already open just reloads it. */
function navigate(id) {
  const route = buildRoute(id);
  if (location.hash === route) openNote(id); else location.hash = route;
}

function onHash() {
  // The tab is gone (the person moved elsewhere): app.js owns that case.
  if (!root || !root.isConnected) return;
  // Back to the entry that had no address: the list, not a note left on screen.
  // Other hashes (settings, return links) are not ours to touch.
  if (location.hash === '' || location.hash === '#') { closeNote(); return; }
  if (!isWikiHash(location.hash)) return;
  const id = parseRoute(location.hash);
  if (id) { if (!current || current.id !== id) openNote(id); return; }
  closeNote();
}

function closeNote() {
  root.querySelector('.wiki')?.classList.remove('has-note');
  current = null;
  rawMd = '';
  renderTree();
  noteEl.innerHTML = placeholder(t('tab.wiki.pick'));
}

async function openNote(id) {
  const seq = ++loadSeq;
  current = { id, title: titleOfId(id) };
  // The tree opens up to the note and scrolls to it: where you are is visible.
  expandTo(tree, id, expanded);
  if (tree.byId.get(id)?.children.length) expanded.add(id);   // a page that is a folder shows its children
  closedBooks.delete(`book:${tree.byId.get(id)?.box}`);
  saveTreeState();
  renderTree();
  // On a phone the list gives way to the reader (list → detail).
  root.querySelector('.wiki')?.classList.add('has-note');
  if (window.matchMedia('(max-width: 899.98px)').matches) window.scrollTo(0, 0);
  noteEl.innerHTML = waiting(t('tab.wiki.loading_note'));
  try {
    const j = await fetch(`/api/v1/knowledge/doc/${encodeURIComponent(id)}`).then(r => r.json());
    if (seq !== loadSeq) return;
    // SiYuan answers 200 even when it fails, with `code: -1` in the body: it is the
    // trap that kept this panel empty. `r.ok` is not enough.
    if (j && j.code) { const e = new Error(j.msg || `SiYuan code ${j.code}`); e.notFound = true; throw e; }
    rawMd = j.markdown || (j.data && (j.data.kramdown || j.data.content)) || '';
    recent = touchRecent(recent, id); saveNav();
    if (!inputEl.value) renderQuick();
    renderNote();
  } catch (e) {
    if (seq !== loadSeq) return;
    noteEl.innerHTML = `<div class="wiki-state wiki-state--note" role="alert">
      ${escHtml(e.notFound ? t('tab.wiki.not_found') : t('tab.wiki.error', { message: e.message }))}
      <button type="button" class="btn" data-action="${e.notFound ? 'back' : 'reload-note'}">${escHtml(t(e.notFound ? 'tab.wiki.back_to_wiki' : 'tab.wiki.retry'))}</button></div>`;
  }
}

/**
 * The note's title is the markdown's H1 when there is one, and in that case the line
 * is removed from the body: otherwise it would appear twice, once in the spec's
 * 21px header and once as the first `<h1>` of the body.
 */
function splitTitle(md) {
  const m = md.match(/^#\s+(.+?)\s*$/m);
  if (!m) return { title: '', body: md };
  return { title: m[1].trim(), body: md.replace(m[0], '') };
}

function renderNote() {
  if (!rawMd.trim()) { noteEl.innerHTML = placeholder(t('tab.wiki.doc_empty')); return; }
  const { title, body } = splitTitle(rawMd);
  const shownTitle = title || current.title || titleOfId(current.id) || t('tab.wiki.untitled');
  const crumbs = breadcrumb(tree, current.id);
  // The only external URL in the file, and it is the link to the real editor: SiYuan
  // runs on the same machine as the dashboard, on port 6806.
  const siyuanUrl = `http://${location.hostname}:6806/stage/build/desktop/?id=${encodeURIComponent(current.id)}`;

  // «In breve» (DESIGN.md §4): ERI writes the summary on request, in the
  // dock — no summary is made up or cached here.
  const briefPrompt = t('tab.wiki.brief_prompt', { title: shownTitle, id: current.id });

  noteEl.innerHTML = `
    <button type="button" class="wiki-back" data-action="back">${icon('arrow_back', { size: 18 })}${escHtml(t('tab.wiki.back'))}</button>
    <nav class="wiki-crumbs" aria-label="${escHtml(t('tab.wiki.crumbs_label'))}">
    </nav>
    <header class="wiki-head">
      <h1 class="wiki-title">${escHtml(shownTitle)}</h1>
      <div class="wiki-actions">
        <button type="button" class="wiki-action" id="wiki-pin" data-action="pin" aria-pressed="false"></button>
        <button type="button" class="wiki-action" data-action="edit">${icon('edit', { size: 16 })}${escHtml(t('tab.wiki.edit'))}</button>
        <button type="button" class="wiki-action" data-action="append">${icon('add', { size: 16 })}${escHtml(t('tab.wiki.append'))}</button>
        <a class="wiki-action" href="${escHtml(siyuanUrl)}" target="_blank" rel="noopener">${icon('open_in_new', { size: 16 })}${escHtml(t('tab.wiki.open_siyuan'))}</a>
      </div>
    </header>
    <section class="wiki-brief" aria-label="${escHtml(t('tab.wiki.brief_title'))}">
      <span class="wiki-brief-orb" aria-hidden="true">${orb(28, { nohalo: true })}</span>
      <div class="wiki-brief-main">
        <h2 class="wiki-brief-h">${escHtml(t('tab.wiki.brief_title'))}</h2>
        <p class="wiki-brief-t">${escHtml(t('tab.wiki.brief_body'))}</p>
      </div>
      <button type="button" class="wiki-brief-go" data-ask="${escHtml(briefPrompt)}">${icon('auto_awesome', { size: 16 })}${escHtml(t('tab.wiki.brief_go'))}</button>
    </section>
    <div class="wiki-body" id="wiki-body">${mdToHtml(body)}</div>
    <footer class="wiki-foot" id="wiki-foot"></footer>`;
  noteEl.querySelector('.wiki-crumbs').innerHTML = crumbsHtml(crumbs, shownTitle);
  renderFoot();
  syncPin();
  renderAids();
}

/** The foot facts: filled in when the note renders and again when the RAG list
 * (loaded in the background) arrives. */
/** In-page contents (long notes) and previous/next in the same folder. */
function renderAids() {
  const body = noteEl.querySelector('#wiki-body');
  if (!body || !current) return;
  const heads = [...body.querySelectorAll('h2, h3')].filter(h => h.textContent.trim());
  const toc = buildToc(heads.map(h => ({ level: Number(h.tagName[1]), text: h.textContent })));
  toc.forEach((x, i) => { heads[i].id = x.id; });
  body.parentNode.querySelector('.wiki-toc')?.remove();
  if (toc.length) {
    const d = document.createElement('details');
    d.className = 'wiki-toc';
    d.open = true;
    d.innerHTML = '<summary>' + escHtml(t('tab.wiki.toc')) + '</summary><ul>'
      + toc.map(x => '<li class="wiki-toc-l' + escHtml(String(x.level)) + '"><button type="button" data-action="toc" data-target="' + escHtml(x.id) + '">' + escHtml(x.text) + '</button></li>').join('') + '</ul>';
    body.before(d);
  }
  noteEl.querySelector('.wiki-pn')?.remove();
  const { prev, next } = siblings(tree, current.id);
  if (prev || next) {
    const nav = document.createElement('nav');
    nav.className = 'wiki-pn';
    nav.setAttribute('aria-label', t('tab.wiki.pn_label'));
    const one = (node, dir) => node
      ? '<button type="button" class="wiki-pn-' + dir + '" data-action="open" data-id="' + escHtml(node.id) + '"><span class="wiki-pn-dir">'
        + escHtml(t(dir === 'prev' ? 'tab.wiki.prev' : 'tab.wiki.next')) + '</span><span class="wiki-pn-title">' + escHtml(node.title || t('tab.wiki.untitled')) + '</span></button>'
      : '<span></span>';
    nav.innerHTML = one(prev, 'prev') + one(next, 'next');
    body.after(nav);
  }
}

function syncPin() {
  const b = noteEl.querySelector('#wiki-pin');
  if (!b || !current) return;
  const on = pins.includes(current.id);
  b.setAttribute('aria-pressed', on ? 'true' : 'false');
  b.innerHTML = icon('keep', { size: 16, fill: on }) + escHtml(t(on ? 'tab.wiki.unpin' : 'tab.wiki.pin'));
}

function renderFoot() {
  const foot = noteEl.querySelector('#wiki-foot');
  if (!foot || !current) return;
  const book = notebooks.find(nb => nb.id === tree.byId.get(current.id)?.box);
  const chunks = chunksById.get(current.id);
  const items = [];
  if (chunks != null) items.push(`<span class="wiki-foot-item">${escHtml(t('tab.wiki.indexed', { count: chunks }))}</span>`);
  else if (ragLoaded) items.push(`<span class="wiki-foot-item">${escHtml(t('tab.wiki.not_indexed'))}</span>`);
  if (book?.distill_to_memory) items.push(`<span class="wiki-foot-item wiki-foot-item--mem">${escHtml(t('tab.wiki.distilled'))}</span>`);
  foot.innerHTML = items.join('');
}

// ── edit and append, inside the panel ─────────────────────────────────────────
// They used to live in a modal window above a list. With the note already in a
// column of its own, the modal would be a second copy of the same text above the
// first: you edit where you read.

function startEdit() {
  const body = noteEl.querySelector('#wiki-body');
  if (!body) return;
  noteEl.querySelector('.wiki-toc')?.remove();   // no stale contents above the editor
  noteEl.querySelector('.wiki-pn')?.remove();
  // The kramdown IALs (`{: id=… }`) are stripped for editing: updateBlock
  // rewrites the whole document anyway, and leaving them would mean asking
  // a person not to touch lines they don't understand.
  const editable = rawMd.replace(/\n?\{:[^}]*\}/g, '');
  body.innerHTML = `
    <label class="visually-hidden" for="wiki-editor">${escHtml(t('tab.wiki.editor_label'))}</label>
    <textarea id="wiki-editor" class="wiki-editor" rows="20"></textarea>
    <div class="wiki-edit-bar">
      <button type="button" class="btn" data-action="edit-cancel">${escHtml(t('common.cancel'))}</button>
      <button type="button" class="btn btn--primary" data-action="edit-save">${escHtml(t('common.save'))}</button>
    </div>`;
  const ta = body.querySelector('#wiki-editor');
  ta.value = editable;
  ta.focus();
}

async function saveEdit() {
  const md = noteEl.querySelector('#wiki-editor')?.value ?? '';
  try {
    const r = await fetch(`/api/v1/knowledge/doc/${encodeURIComponent(current.id)}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ markdown: md }),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    toast(t('tab.wiki.saved'));
    await openNote(current.id);
  } catch (e) { toast(t('tab.wiki.error', { message: e.message })); }
}

function startAppend() {
  const body = noteEl.querySelector('#wiki-body');
  if (!body || body.querySelector('#wiki-append')) return;
  const box = document.createElement('div');
  box.className = 'wiki-append';
  box.innerHTML = `
    <label class="visually-hidden" for="wiki-append">${escHtml(t('tab.wiki.append_label'))}</label>
    <textarea id="wiki-append" class="wiki-editor" rows="4"
              placeholder="${escHtml(t('tab.wiki.append_placeholder'))}"></textarea>
    <div class="wiki-edit-bar">
      <button type="button" class="btn" data-action="append-cancel">${escHtml(t('common.cancel'))}</button>
      <button type="button" class="btn btn--primary" data-action="append-save">${escHtml(t('tab.wiki.append'))}</button>
    </div>`;
  body.appendChild(box);
  box.querySelector('#wiki-append').focus();
}

async function saveAppend() {
  const md = noteEl.querySelector('#wiki-append')?.value.trim();
  if (!md) return;
  try {
    const r = await fetch('/api/v1/knowledge/append', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ parent_id: current.id, markdown: md }),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    toast(t('tab.wiki.appended'));
    await openNote(current.id);
  } catch (e) { toast(t('tab.wiki.error', { message: e.message })); }
}

// ── new note ──────────────────────────────────────────────────────────────────
// It stays in a modal window, and this time it is the right choice: it is the only
// action that doesn't concern the open note, and occupying the reading column
// to create another would lose the place where you were.

async function newNote() {
  let list = [];
  let preferred = '';   // eri-brain-api's SIYUAN_DEFAULT_NOTEBOOK: no hardcoded names
  try {
    const nbData = await (await fetch('/api/v1/knowledge/notebooks')).json();
    preferred = nbData.default || '';
    list = (nbData.notebooks || []).filter(nb => !nb.closed);
  } catch { /* empty list: the POST will use the default notebook anyway */ }

  const bk = modal(`
    <h2 id="wiki-new-title" class="wiki-modal-title">${escHtml(t('tab.wiki.new_title'))}</h2>
    <div class="wiki-form">
      <div class="wiki-form-row">
        <input id="wn-title" type="text" placeholder="${escHtml(t('tab.wiki.title_placeholder'))}"
               aria-label="${escHtml(t('tab.wiki.title_placeholder'))}">
        <select id="wn-notebook" aria-label="${escHtml(t('tab.wiki.notebook_label'))}">${
          list.map(nb => `<option value="${escHtml(nb.id)}"${preferred && nb.name === preferred ? ' selected' : ''}>${escHtml(nb.name)}</option>`).join('')
        }</select>
      </div>
      <textarea id="wn-md" class="wiki-editor" rows="10"
                placeholder="${escHtml(t('tab.wiki.content_placeholder'))}"
                aria-label="${escHtml(t('tab.wiki.content_placeholder'))}"></textarea>
      <div class="wiki-edit-bar">
        <button type="button" class="btn" data-action="wn-cancel">${escHtml(t('common.cancel'))}</button>
        <button type="button" class="btn btn--primary" data-action="wn-save">${escHtml(t('tab.wiki.create'))}</button>
      </div>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'wiki-new-title');
  setTimeout(() => bk.querySelector('#wn-title')?.focus(), 50);

  bk.addEventListener('click', async e => {
    const act = e.target.closest('[data-action]')?.dataset.action;
    if (act === 'wn-cancel') { bk.remove(); return; }
    if (act !== 'wn-save') return;
    const title = bk.querySelector('#wn-title').value.trim();
    if (!title) { toast(t('tab.wiki.title_required')); return; }
    const md = bk.querySelector('#wn-md').value.trim();
    try {
      const r = await fetch('/api/v1/knowledge/note', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          // The slash is SiYuan's path separator: a title that
          // contains it would create a hierarchy instead of a note.
          path: `/${title.replace(/\//g, '-')}`,
          markdown: md.startsWith('#') ? md : `# ${title}\n\n${md}`,
          notebook: bk.querySelector('#wn-notebook')?.value || null,
        }),
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      bk.remove();
      // Stated in full on purpose: the note exists in SiYuan immediately, but
      // in the tree — which reads the RAG — it will appear only after the ingest.
      toast(t('tab.wiki.created'));
      await loadTree();
    } catch (err) { toast(t('tab.wiki.error', { message: err.message })); }
  });
}

// ── pezzi condivisi ──────────────────────────────────────────────────────────

/* Labeled wait instead of a mute spinner. Here the endpoints are fast
 * (20-35 ms for search, ~30 ms for a note), but `/rag/sources` for the tree costs
 * a few tenths: the label says what is being waited for, and with
 * `prefers-reduced-motion` — which turns the animation off from the global block in
 * tokens.css — it remains, which is the part that informs. */
function waiting(label) {
  return `<div class="wiki-wait" role="status">
    <span class="wiki-dots" aria-hidden="true"><i></i><i></i><i></i></span>
    <span class="wiki-wait-label">${escHtml(label)}</span>
  </div>`;
}

function placeholder(text) {
  return `<div class="wiki-placeholder">${escHtml(text)}</div>`;
}

// ── event delegation ──────────────────────────────────────────────────────────

function onClick(e) {
  const ask = e.target.closest('[data-ask]');
  if (ask) { import('../dock.js').then(m => m.askDock(ask.dataset.ask)); return; }
  const el = e.target.closest('[data-action]');
  if (!el) return;
  const act = el.dataset.action;

  if (act === 'new') { newNote(); return; }
  if (act === 'back') {
    // Out of the note: `#wiki` is the list. The browser's Back does the same.
    if (location.hash === '#wiki' || !isWikiHash(location.hash)) closeNote(); else location.hash = '#wiki';
    return;
  }
  if (act === 'retry') { loadTree(); return; }
  if (act === 'reload-note') { if (current) openNote(current.id); return; }
  if (act === 'open') {
    // A pick from the results ends the search: the tree is back, on that note.
    if (el.closest('.wiki-hits') && inputEl.value) { inputEl.value = ''; clearTimeout(searchTimer); searchSeq++; }
    navigate(el.dataset.id);
    return;
  }
  if (act === 'toc') {
    const target = document.getElementById(el.dataset.target);
    if (target) target.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' });
    return;
  }
  if (act === 'pin') { if (current) { pins = togglePin(pins, current.id); saveNav(); syncPin(); if (!inputEl.value) renderQuick(); } return; }
  if (act === 'toggle') {
    const id = el.dataset.id;
    if (!expanded.delete(id)) expanded.add(id);
    saveTreeState(); renderTree();
    return;
  }
  if (act === 'toggle-book') {
    if (!closedBooks.delete(el.dataset.key)) closedBooks.add(el.dataset.key);
    saveTreeState(); renderTree();
    return;
  }
  if (act === 'edit') { startEdit(); return; }
  if (act === 'edit-cancel') { renderNote(); return; }
  if (act === 'edit-save') { saveEdit(); return; }
  if (act === 'append') { startAppend(); return; }
  if (act === 'append-cancel') { noteEl.querySelector('.wiki-append')?.remove(); return; }
  if (act === 'append-save') { saveAppend(); return; }
}
