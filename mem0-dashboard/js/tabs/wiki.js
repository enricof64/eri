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
 * DA DOVE VIENE L'ALBERO, e perché non è semplicemente «i documenti di SiYuan»
 * ---------------------------------------------------------------------------
 * Nessun endpoint di questo stack elenca i documenti di un taccuino: il proxy
 * `/v1/knowledge/*` espone ricerca, lettura, creazione e append, non un
 * `listDocsByPath`. L'elenco disponibile è quello **già indicizzato nel RAG**
 * (`/rag/sources?source=siyuan`), che però non porta né taccuino né percorso.
 * Il taccuino si ricostruisce dall'unica relazione che esiste davvero, la mappa
 * taccuino → proprietario di `/v1/siyuan/notebooks`: le note di un proprietario
 * appartengono al suo taccuino quando ne possiede uno solo (oggi vale per
 * entrambi: Projects → family, Assistant → assistant). Se un proprietario ne avesse
 * due, le sue note finiscono in un gruppo intestato a lui invece che a un
 * taccuino indovinato — un raggruppamento sbagliato sarebbe indistinguibile da
 * uno giusto, e questo invece si vede.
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

let root, treeEl, noteEl, inputEl;
let notebooks = [];   // {id, name, owner_id, distill_to_memory}
let groups = [];      // {id, name, distill, ambiguous, notes:[…]} — l'albero
let current = null;   // nota aperta: {id, title, group, chunks}
let rawMd = '';       // kramdown della nota aperta, sorgente della modifica
let searchTimer = null;

/* `/rag/sources` numera i documenti SiYuan come `siyuan:<blockid>`; SiYuan
 * conosce solo il blockid. La conversione sta qui e in nessun altro punto. */
const blockId = docId => String(docId || '').replace(/^siyuan:/, '');

export async function init(el) {
  root = el;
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
                   spellcheck="false"
                   placeholder="${escHtml(t('tab.wiki.placeholder'))}"
                   aria-label="${escHtml(t('tab.wiki.input_label'))}">
          </div>
          <button type="button" class="wiki-new" data-action="new"
                  title="${escHtml(t('tab.wiki.new'))}"
                  aria-label="${escHtml(t('tab.wiki.new'))}">${icon('add', { size: 20 })}</button>
        </div>
        <h2 class="wiki-tree-label" id="wiki-tree-label">${escHtml(t('tab.wiki.tree_label'))}</h2>
        <div id="wiki-tree" class="wiki-tree" aria-labelledby="wiki-tree-label"></div>
      </div>
      <article class="wiki-note" id="wiki-note" aria-live="polite"></article>
    </section>`;
  treeEl = el.querySelector('#wiki-tree');
  noteEl = el.querySelector('#wiki-note');
  inputEl = el.querySelector('#wiki-q');

  root.addEventListener('click', onClick);
  // Invio cerca subito; digitare cerca dopo una pausa breve. La ricerca
  // full-text di SiYuan costa 20-35 ms misurati: non ha bisogno del debounce
  // lungo che serve invece ai documenti, dove ogni battuta paga un
  // cross-encoder su CPU.
  inputEl.addEventListener('keydown', e => {
    if (e.key !== 'Enter') return;
    e.preventDefault();
    clearTimeout(searchTimer);
    search(inputEl.value.trim());
  });
  inputEl.addEventListener('input', () => {
    clearTimeout(searchTimer);
    const q = inputEl.value.trim();
    searchTimer = setTimeout(() => q ? search(q) : renderTree(), 300);
  });

  noteEl.innerHTML = placeholder(t('tab.wiki.pick'));
  await loadTree();
}

export async function refresh() {
  if (!root) return;
  const q = inputEl?.value.trim();
  if (q) await search(q);
  else await loadTree();
}

// ── albero ───────────────────────────────────────────────────────────────────

async function loadTree() {
  treeEl.innerHTML = waiting(t('tab.wiki.loading_tree'));
  try {
    notebooks = await fetch('/api/v1/siyuan/notebooks')
      .then(r => r.ok ? r.json() : { notebooks: [] })
      .then(j => j.notebooks || [])
      .catch(() => []);   // SiYuan spento: si ripiega sui soli documenti del RAG

    // Un taccuino senza proprietario assegnato finisce comunque nel RAG sotto
    // l'utente di ripiego dell'ingest ('family'): chiederlo sempre evita che la
    // wiki appaia vuota finché nessuno ha aperto Impostazioni → Sorgenti.
    const owners = [...new Set(notebooks.map(x => x.owner_id).filter(Boolean))];
    if (!owners.length) owners.push('family');

    const byOwner = new Map();
    const seen = new Set();
    await Promise.all(owners.map(async owner => {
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
      byOwner.set(owner, list);
    }));

    groups = [];
    for (const owner of owners) {
      const list = (byOwner.get(owner) || []).sort((a, b) => a.title.localeCompare(b.title));
      if (!list.length) continue;
      const own = notebooks.filter(nb => nb.owner_id === owner);
      const single = own.length === 1 ? own[0] : null;
      groups.push({
        id: single ? single.id : `owner-${owner}`,
        name: single ? single.name : t('tab.wiki.owner_group', { owner }),
        distill: single ? !!single.distill_to_memory : false,
        ambiguous: !single,
        notes: list,
      });
    }
    // Il taccuino più pieno per primo: è quello che si apre per lavorare.
    groups.sort((a, b) => b.notes.length - a.notes.length);
    renderTree();
  } catch (e) {
    treeEl.innerHTML = empty(t('tab.wiki.error', { message: e.message }));
  }
}

function renderTree() {
  if (!groups.length) {
    treeEl.innerHTML = empty(t('tab.wiki.empty_tree'));
    return;
  }
  // L'indentazione della specifica è `8px + livello·16px`: 8 per i taccuini,
  // 24 per le note. Sta inline perché dipende dal livello dell'albero.
  treeEl.innerHTML = groups.map(g => `
    <div class="wiki-book">
      <button type="button" class="wiki-node wiki-node--book" data-action="toggle-book"
              data-book="${escHtml(g.id)}" aria-expanded="true"
              aria-controls="wiki-book-${escHtml(g.id)}" style="padding-left:8px">
        <span class="wiki-node-glyph" aria-hidden="true">${icon('folder', { size: 17 })}</span>
        <span class="wiki-node-name">${escHtml(g.name)}</span>
        <span class="wiki-node-count">${escHtml(n(g.notes.length))}</span>
      </button>
      <ul class="wiki-book-notes" id="wiki-book-${escHtml(g.id)}">` +
      g.notes.map(note => `<li>
        <button type="button" class="wiki-node${current && current.id === note.id ? ' active' : ''}"
                data-action="open" data-id="${escHtml(note.id)}" style="padding-left:24px">
          <span class="wiki-node-glyph" aria-hidden="true">${icon('description', { size: 16 })}</span>
          <span class="wiki-node-name">${escHtml(note.title)}</span>
        </button></li>`).join('') +
      `</ul>
    </div>`).join('');
}

// ── ricerca ──────────────────────────────────────────────────────────────────

/**
 * `fullTextSearchBlock` di SiYuan restituisce il testo del blocco con
 * l'evidenziazione **già dentro**: `content` contiene letteralmente
 * `<mark>caddy</mark>.md` (verificato contro la produzione). Passato da
 * `escHtml` si vedeva `&lt;mark&gt;`, ed è il motivo per cui il codice
 * precedente li cancellava con una `replace` — cioè buttava via l'unica cosa
 * che dice *perché* quel risultato è un risultato.
 *
 * Qui si tengono, con un passaggio unico su tutto l'HTML già assemblato e già
 * scappato: vedi `unmark()`.
 */
async function search(q) {
  if (!q) { renderTree(); return; }
  treeEl.innerHTML = waiting(t('tab.wiki.searching'));
  try {
    const r = await fetch('/api/v1/knowledge/search', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query: q, limit: 20 }),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const blocks = ((await r.json()).data || {}).blocks || [];
    if (!blocks.length) {
      treeEl.innerHTML = `<h3 class="wiki-tree-sub">${escHtml(t('tab.wiki.results_label'))}</h3>` +
        empty(t('tab.wiki.no_results', { query: q }));
      return;
    }
    const html = `<h3 class="wiki-tree-sub">${escHtml(t('tab.wiki.results_count', { count: blocks.length }))}</h3>
      <ul class="wiki-hits">` + blocks.map(b => {
        // `rootID` è il documento che contiene il blocco: aprire il blocco
        // significa aprire la sua nota, ed è ciò che rende navigabile un
        // risultato che punta a un titolo o a un paragrafo in mezzo al testo.
        const id = b.rootID || b.id;
        const path = String(b.hPath || '').replace(/^\//, '');
        return `<li>
          <button type="button" class="wiki-hit" data-action="open" data-id="${escHtml(id)}">
            <span class="wiki-hit-path">${escHtml(path || t('tab.wiki.untitled'))}</span>
            <span class="wiki-hit-text">${escHtml(String(b.content || '').slice(0, 180))}</span>
          </button></li>`;
      }).join('') + `</ul>`;
    treeEl.innerHTML = unmark(html);   // un solo passaggio, sulla stringa finita
  } catch (e) {
    treeEl.innerHTML = empty(t('tab.wiki.error', { message: e.message }));
  }
}

/**
 * Ripristina i SOLI `<mark>` con cui SiYuan circonda i termini trovati, su una
 * stringa in cui ogni `<`, `>`, `"`, `'` e `&` è già entità.
 *
 * PERCHÉ è sicuro: si de-scappano esattamente due sequenze fisse, senza
 * attributi. `&lt;mark onload=…&gt;` resta testo — non combacia con nessuna
 * delle due — e così ogni altro tag, `<script>` compreso. L'unico effetto
 * collaterale possibile è che una nota contenente alla lettera «<mark>» venga
 * vista come evidenziazione: un tag senza attributi né contenuto eseguibile,
 * prezzo giusto per la leggibilità.
 *
 * PERCHÉ non è dentro l'interpolazione: ui-lint conta come non scappato ogni
 * `${…}` che non inizi per `escHtml(`/`t(`, e avrebbe ragione — sarebbe l'unico
 * punto da cui l'HTML potrebbe rientrare senza che si veda. Un passaggio unico
 * sull'HTML finito si verifica leggendo una riga; cinquanta interpolazioni
 * «quasi sicure» no. Stessa tecnica, e stesso motivo, di `js/tabs/cerca.js`.
 */
function unmark(html) {
  return html.replace(/&lt;mark&gt;/g, '<mark>').replace(/&lt;\/mark&gt;/g, '</mark>');
}

// ── nota ─────────────────────────────────────────────────────────────────────

function findNote(id) {
  for (const g of groups) {
    const note = g.notes.find(x => x.id === id);
    if (note) return { note, group: g };
  }
  return null;   // aperta da un risultato di ricerca: non è nell'albero del RAG
}

async function openNote(id) {
  const found = findNote(id);
  current = { id, title: found?.note.title || '', group: found?.group || null,
              chunks: found ? found.note.chunks : null };
  renderTree();
  // On a phone the list gives way to the reader (list → detail).
  root.querySelector('.wiki')?.classList.add('has-note');
  if (window.matchMedia('(max-width: 899.98px)').matches) window.scrollTo(0, 0);
  noteEl.innerHTML = waiting(t('tab.wiki.loading_note'));
  try {
    const j = await fetch(`/api/v1/knowledge/doc/${encodeURIComponent(id)}`).then(r => r.json());
    // SiYuan risponde 200 anche quando fallisce, con `code: -1` nel corpo: è la
    // trappola che teneva vuoto questo pannello. `r.ok` non basta.
    if (j && j.code) throw new Error(j.msg || `SiYuan code ${j.code}`);
    rawMd = j.markdown || (j.data && (j.data.kramdown || j.data.content)) || '';
    renderNote();
  } catch (e) {
    noteEl.innerHTML = placeholder(t('tab.wiki.error', { message: e.message }));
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
  const shownTitle = title || current.title || t('tab.wiki.untitled');
  const book = current.group?.name || '';
  // Unico URL esterno del file, ed è il collegamento all'editor vero: SiYuan
  // gira sulla stessa macchina della dashboard, sulla porta 6806.
  const siyuanUrl = `http://${location.hostname}:6806/stage/build/desktop/?id=${encodeURIComponent(current.id)}`;

  // «In breve» (DESIGN.md §4): ERI writes the summary on request, in the
  // dock — no summary is made up or cached here.
  const briefPrompt = t('tab.wiki.brief_prompt', { title: shownTitle, id: current.id });

  noteEl.innerHTML = `
    <button type="button" class="wiki-back" data-action="back">${icon('arrow_back', { size: 18 })}${escHtml(t('tab.wiki.back'))}</button>
    <nav class="wiki-crumbs" aria-label="${escHtml(t('tab.wiki.crumbs_label'))}">
      ${book ? `<span class="wiki-crumb">${escHtml(book)}</span>
                <span class="wiki-crumb-sep" aria-hidden="true">›</span>` : ''}
      <span class="wiki-crumb-current" aria-current="page">${escHtml(shownTitle)}</span>
    </nav>
    <header class="wiki-head">
      <h1 class="wiki-title">${escHtml(shownTitle)}</h1>
      <div class="wiki-actions">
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
    <footer class="wiki-foot">
      <span class="wiki-foot-item">${escHtml(current.chunks == null
        ? t('tab.wiki.not_indexed')
        : t('tab.wiki.indexed', { count: current.chunks }))}</span>
      ${current.group?.distill
        ? `<span class="wiki-foot-item wiki-foot-item--mem">${escHtml(t('tab.wiki.distilled'))}</span>` : ''}
      ${current.group?.ambiguous
        ? `<span class="wiki-foot-item">${escHtml(t('tab.wiki.book_unknown'))}</span>` : ''}
    </footer>`;
}

// ── modifica e append, dentro il pannello ────────────────────────────────────
// Prima vivevano in una finestra modale sopra un elenco. Con la nota già in una
// colonna sua, la modale sarebbe una seconda copia dello stesso testo sopra la
// prima: si modifica dove si legge.

function startEdit() {
  const body = noteEl.querySelector('#wiki-body');
  if (!body) return;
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
    root.querySelector('.wiki')?.classList.remove('has-note');
    current = null; renderTree();
    noteEl.innerHTML = placeholder(t('tab.wiki.pick'));
    return;
  }
  if (act === 'open') { openNote(el.dataset.id); return; }
  if (act === 'toggle-book') {
    // `CSS.escape`: l'id del gruppo è un id di taccuino SiYuan
    // (`20260419231420-1deid1f`) o `owner-<utente>`, e un selettore costruito a
    // mano su valori altrui è esattamente il modo in cui un querySelector
    // smette di funzionare il giorno in cui qualcuno rinomina qualcosa.
    const list = root.querySelector(`#wiki-book-${CSS.escape(el.dataset.book)}`);
    if (!list) return;
    const closed = list.classList.toggle('collapsed');
    el.setAttribute('aria-expanded', closed ? 'false' : 'true');
    return;
  }
  if (act === 'edit') { startEdit(); return; }
  if (act === 'edit-cancel') { renderNote(); return; }
  if (act === 'edit-save') { saveEdit(); return; }
  if (act === 'append') { startAppend(); return; }
  if (act === 'append-cancel') { noteEl.querySelector('.wiki-append')?.remove(); return; }
  if (act === 'append-save') { saveAppend(); return; }
}
