/**
 * Sezione Wiki — note SiYuan. README.md §"Wiki" (due colonne: albero 250px +
 * nota), UI refactor plan §2.1, §2.3, §3.3 (restyling e i18n nella
 * stessa `innerHTML`).
 *
 * DUE GUASTI VIVI TROVATI QUI, ENTRAMBI SILENZIOSI
 * ------------------------------------------------
 * 1. `toast` era usato in sei punti (salvataggio, append, creazione) ma **non
 *    era importato**: ogni salvataggio riuscito finiva con un ReferenceError
 *    subito dopo la PUT. La nota veniva scritta davvero, la conferma no, e il
 *    `catch` attorno mostrava «Errore: toast is not defined» su un'operazione
 *    andata a buon fine — il modo migliore per insegnare a non fidarsi.
 * 2. Aprire una nota dall'elenco non funzionava. L'elenco viene da
 *    `/rag/sources`, dove il `doc_id` è `siyuan:<blockid>`, e quel valore
 *    finiva tale e quale in `/v1/knowledge/doc/{id}`. Verificato contro la
 *    produzione: SiYuan risponde `{"code":-1,"msg":"invalid ID argument"}` con
 *    **HTTP 200**, quindi `r.ok` era vero, il markdown era vuoto e la nota
 *    appariva come «Documento vuoto o non trovato». Solo i risultati di ricerca
 *    si aprivano, perché quelli portano il `rootID` nudo. Il prefisso ora si
 *    toglie in un punto solo (`blockId`), e il `code` del corpo viene guardato.
 *
 * DA DOVE VIENE L'ALBERO (aggiornato 2026-11-16, SPEC §237)
 * ---------------------------------------------------------
 * Prima era l'elenco **già indicizzato nel RAG** (`/rag/sources`), che non porta
 * né percorso né cartelle: una lista piatta alfabetica. Ora viene da
 * `GET /v1/knowledge/tree` (mem0-api, solo proprietario): ogni documento con il
 * suo `path` di archiviazione SiYuan, cioè la catena vera dei genitori; la
 * costruzione sta in `wiki-model.js` (pura, con test). Se la rotta non risponde
 * (non proprietario, SiYuan spento) si ripiega sulla vecchia lista, mostrata
 * come un taccuino piatto per proprietario: mai una scheda vuota.
 * Il RAG serve ancora per i conteggi dei chunk nel piede della nota.
 * L'indirizzo è `#wiki/<id>`: sopravvive al ricaricamento e al tasto Indietro.
 *
 * COSA DEL DESIGN NON È STATO FATTO, E PERCHÉ (misurato, non per pigrizia)
 * -----------------------------------------------------------------------
 * · I TAG in fondo alla nota (`#homelab`, `#networking`). Nelle note vere non
 *   ce n'è nessuno: verificato su tre documenti, zero occorrenze sia della
 *   sintassi `#tag#` di SiYuan sia di un attributo `tags=` negli IAL kramdown.
 *   Una fila di tag che non compare mai è codice morto; quando i tag
 *   esisteranno, il posto è la riga `.wiki-foot`.
 * · «2 MEMORIE COLLEGATE» in `--violet`. Un collegamento nota↔memoria non
 *   esiste nel modello dati, e la sostituzione ovvia — cercare il titolo della
 *   nota fra le memorie — è **misurabilmente priva di significato**: su
 *   `POST /v1/memories/search/` la query senza senso «zzz nota inesistente xyz»
 *   ottiene punteggi 0,476-0,495, cioè **più alti** del primo risultato di
 *   «adguard.md» (0,470). Con quella distribuzione qualunque soglia produce
 *   «5 memorie collegate» sotto ogni nota, fatture comprese. Al suo posto, in
 *   fondo alla nota, ci sono due fatti veri: quanti chunk di questa nota stanno
 *   nell'indice, e se il taccuino distilla le sue note in memorie
 *   (`distill_to_memory`), che è la relazione wiki↔memorie realmente esistente.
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
let rawMd = '';       // kramdown della nota aperta, sorgente della modifica
let searchTimer = null;
let loadSeq = 0;      // a slow answer for an old note must not paint over a newer one
let hashBound = false;

/* `/rag/sources` numera i documenti SiYuan come `siyuan:<blockid>`; SiYuan
 * conosce solo il blockid. La conversione sta qui e in nessun altro punto. */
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
  // Colori, hover, stato attivo e le due colonne stanno in css/components.css
  // (blocco «Wiki»): §2.3 vieta di lasciare inline un valore che cambia con il
  // tema o con uno stato. Restano inline le sole indentazioni dell'albero, che
  // dipendono dal livello e sono layout una-tantum.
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
  // Digitare cerca dopo una pausa breve (i titoli sono già a schermo); Invio
  // apre il primo titolo, o cerca nel testo se non ce ne sono. La ricerca
  // full-text di SiYuan costa 20-35 ms misurati: niente debounce lungo.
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
      .catch(() => []);   // SiYuan spento: si ripiega sui soli documenti del RAG

    // The real tree: every document with its storage path (owner-only route).
    const docs = await fetch('/api/v1/knowledge/tree')
      .then(r => r.ok ? r.json() : null)
      .then(j => j && Array.isArray(j.docs) ? j.docs : null)
      .catch(() => null);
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
  // Un taccuino senza proprietario assegnato finisce comunque nel RAG sotto
  // l'utente di ripiego dell'ingest ('family'): chiederlo sempre evita che la
  // wiki appaia vuota finché nessuno ha aperto Impostazioni → Sorgenti.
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
        if (seen.has(doc.doc_id)) continue;   // stesso documento su due scope
        seen.add(doc.doc_id);
        list.push({
          id: blockId(doc.doc_id),
          // Il titolo è il nome del file: il `.md` finale è rumore di
          // trasporto, non parte del nome della nota.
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
  // L'indentazione della specifica è `8px + livello·16px`. Sta inline perché
  // dipende dal livello dell'albero.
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

// ── ricerca e apertura rapida ────────────────────────────────────────────────
// Digitando compaiono SUBITO i titoli che combaciano (calcolati sull'albero già
// in memoria, nessuna chiamata), e poco dopo il testo trovato da SiYuan. «/»
// porta il cursore qui da qualunque punto della pagina; Ctrl/Cmd+K non si tocca,
// è la palette globale «Chiedi al brain».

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
      // `rootID` è il documento che contiene il blocco: aprire il blocco
      // significa aprire la sua nota, ed è ciò che rende navigabile un
      // risultato che punta a un titolo o a un paragrafo in mezzo al testo.
      const path = String(b.hPath || '').replace(/^\//, '') || t('tab.wiki.untitled');
      return hitHtml(b.rootID || b.id, escHtml(path), segsHtml(clipMarked(b.content)));
    }).join('') + '</ul>';
  }
  treeEl.innerHTML = html;
  const quick = root.querySelector('#wiki-quick');
  if (quick) quick.innerHTML = '';
}

/**
 * `fullTextSearchBlock` di SiYuan restituisce il testo del blocco con
 * l'evidenziazione **già dentro**: `content` contiene letteralmente
 * `<mark>caddy</mark>.md` (verificato contro la produzione). `clipMarked`
 * (wiki-model.js) lo spezza in pezzi di testo semplice con il flag «evidenziato»
 * e `segsHtml` scappa ogni pezzo: nessun HTML di SiYuan arriva mai alla pagina,
 * e il risultato resta una finestra attorno al primo termine trovato invece
 * dei primi 180 caratteri, dove il termine spesso non c'è.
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
    // SiYuan risponde 200 anche quando fallisce, con `code: -1` nel corpo: è la
    // trappola che teneva vuoto questo pannello. `r.ok` non basta.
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
 * Il titolo della nota è l'H1 del markdown quando c'è, e in quel caso la riga
 * viene tolta dal corpo: altrimenti comparirebbe due volte, una nella testata
 * da 21px della specifica e una come primo `<h1>` del corpo.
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
  // Unico URL esterno del file, ed è il collegamento all'editor vero: SiYuan
  // gira sulla stessa macchina della dashboard, sulla porta 6806.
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

// ── modifica e append, dentro il pannello ────────────────────────────────────
// Prima vivevano in una finestra modale sopra un elenco. Con la nota già in una
// colonna sua, la modale sarebbe una seconda copia dello stesso testo sopra la
// prima: si modifica dove si legge.

function startEdit() {
  const body = noteEl.querySelector('#wiki-body');
  if (!body) return;
  noteEl.querySelector('.wiki-toc')?.remove();   // no stale contents above the editor
  noteEl.querySelector('.wiki-pn')?.remove();
  // Gli IAL kramdown (`{: id=… }`) si tolgono per la modifica: updateBlock
  // riscrive comunque tutto il documento, e lasciarli significherebbe chiedere
  // a una persona di non toccare righe che non capisce.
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

// ── nuova nota ───────────────────────────────────────────────────────────────
// Resta in una finestra modale, e questa volta è la scelta giusta: è l'unica
// azione che non riguarda la nota aperta, e occupare la colonna della lettura
// per crearne un'altra farebbe perdere il posto in cui si stava.

async function newNote() {
  let list = [];
  let preferred = '';   // SIYUAN_DEFAULT_NOTEBOOK di mem0-api: niente nomi cablati
  try {
    const nbData = await (await fetch('/api/v1/knowledge/notebooks')).json();
    preferred = nbData.default || '';
    list = (nbData.notebooks || []).filter(nb => !nb.closed);
  } catch { /* elenco vuoto: il POST userà comunque il taccuino di default */ }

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
          // La barra è il separatore di percorso di SiYuan: un titolo che la
          // contiene creerebbe una gerarchia invece di una nota.
          path: `/${title.replace(/\//g, '-')}`,
          markdown: md.startsWith('#') ? md : `# ${title}\n\n${md}`,
          notebook: bk.querySelector('#wn-notebook')?.value || null,
        }),
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      bk.remove();
      // Detto per intero di proposito: la nota esiste in SiYuan da subito, ma
      // nell'albero — che legge il RAG — comparirà solo dopo l'ingest.
      toast(t('tab.wiki.created'));
      await loadTree();
    } catch (err) { toast(t('tab.wiki.error', { message: err.message })); }
  });
}

// ── pezzi condivisi ──────────────────────────────────────────────────────────

/* Attesa etichettata invece di uno spinner muto. Qui gli endpoint sono veloci
 * (20-35 ms la ricerca, ~30 ms una nota), ma `/rag/sources` per l'albero costa
 * qualche decimo: l'etichetta dice cosa si sta aspettando, e con
 * `prefers-reduced-motion` — che spegne l'animazione dal blocco globale di
 * tokens.css — resta lei, che è la parte che informa. */
function waiting(label) {
  return `<div class="wiki-wait" role="status">
    <span class="wiki-dots" aria-hidden="true"><i></i><i></i><i></i></span>
    <span class="wiki-wait-label">${escHtml(label)}</span>
  </div>`;
}

function placeholder(text) {
  return `<div class="wiki-placeholder">${escHtml(text)}</div>`;
}

// ── delega degli eventi ──────────────────────────────────────────────────────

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
