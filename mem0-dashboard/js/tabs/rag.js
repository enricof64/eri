/**
 * Sezione Documenti (RAG) — README.md §"Documenti (RAG)", UI refactor plan
 * §2.1 (restyling di token e markup), §2.3 (gli stati vanno in classi), §3.3
 * (restyling e i18n nella stessa `innerHTML`, non in due passaggi).
 *
 * LA SPECIFICA SBAGLIA IL MOTORE, E QUI È L'ERRORE PEGGIORE POSSIBILE
 * -------------------------------------------------------------------
 * L'handoff descrive questa sezione come «Indice vettoriale sui tuoi file ·
 * Qdrant». Su questo stack Qdrant non esiste: i chunk stanno in **pgvector**,
 * dentro il Postgres del Second Brain (`jarvis_rag`), e la ricerca è **ibrida** —
 * cosine su pgvector + full-text di Postgres (configurazioni `simple` e
 * `italian`), fusi con RRF (k=60) e poi riordinati da un cross-encoder su CPU
 * (`eri-rag-api/server.py:523`). Il sottotitolo in topbar era già stato
 * corretto; qui si correggono i testi della sezione, perché è la scheda che dice
 * all'utente DOVE stanno i suoi documenti: sbagliare il nome del magazzino è
 * peggio che non nominarlo.
 *
 * TEMPI MISURATI il 30/07 contro la produzione. Sono la ragione di ogni stato di
 * attesa di questo file:
 *   · `GET /rag/sources?user_id=alice`   2,4-2,5 s e **1,2 MB** (4.454 righe:
 *     una riga per documento, non per sorgente — l'aggregazione è nostra).
 *   · `POST /rag/search`                  1,5-3,7 s, misurato 2,4 s. Dominato dal
 *     cross-encoder su CPU, ~250 ms per documento. Nessuno spinner "lampo": lo
 *     stato di attesa deve essere credibile per quei secondi, quindi è etichettato
 *     e pulsa (`.rag-dots`), come in Cerca.
 *   · `GET /api/v1/stats?user_id=…`       0,35 s. Da qui vengono i due KPI grossi
 *     (4.548 documenti, 197.314 chunk) *prima* dell'elenco: la riga KPI compare
 *     in mezzo secondo invece di aspettare i due secondi e mezzo del resto.
 *   · `GET /rag/ingest-status`            0,008 s. Stato operativo per sorgente.
 *
 * PERCHÉ `user_ids` VIENE MANDATO INSIEME A `user_id`, non al suo posto.
 * `SearchRequest` accetta `user_ids` (lista) da un commit recente, e una sola
 * chiamata per più scope evita di pagare due volte il rerank. Ma il container
 * `eri-rag-api` in esecuzione **non ha ancora quel codice** (verificato il
 * 30/07: `grep -c user_ids /app/server.py` → 0), e Pydantic ignora i campi
 * sconosciuti in silenzio: mandando solo `user_ids` il server vecchio ripiegava
 * sul default `user_id="alice"` e cercava nel solo scope sbagliato senza dirlo.
 * Mandando entrambi, il server nuovo usa la lista e quello vecchio lo scope
 * primario: peggio caso si perde `family`, mai si guarda nello scope di un'altra
 * persona credendo di guardare nel proprio.
 *
 * SCOSTAMENTI DALLA SPECIFICA, dichiarati (dettaglio nei commenti sotto):
 *   1. la barra di avanzamento non mostra «in corso 64%»: una percentuale di
 *      avanzamento non esiste in questo stack (vedi `sourceState`);
 *   2. i risultati di ricerca non mostrano più il punteggio: `score` mescola due
 *      scale incomparabili (vedi `renderResults`).
 */
import { RAG, api } from '../api.js';
import { escHtml, empty, icon, agoText } from '../ui.js';
import { state, showTab } from '../app.js';
import { t, n, d } from '../i18n.js';

let root, kpiEl, bodyEl, inputEl;

let docs = [];            // una riga per documento, unite su tutti gli scope
let statuses = new Map(); // sorgente → riga di /rag/ingest-status
let totals = null;        // /v1/stats: i due KPI grossi, senza aggregare 4.454 righe
let view = 'sources';     // 'sources' | 'docs' | 'document' | 'search'
let selected = '';        // sorgente aperta in vista 'docs'
let shown = [];           // documenti della sorgente aperta, nell'ordine mostrato
let searchTimer = null;
let ncCounter = 0;        // id progressivi dell'albero Nextcloud
let ncFiles = {};         // id nodo → documento, per caricare i chunk al clic

/* The file type as a Material icon (DESIGN.md: one icon set, in --t3). */
const FILE_ICONS = [
  [['pdf'], 'picture_as_pdf'],
  [['jpg', 'jpeg', 'png', 'gif', 'webp', 'svg', 'heic'], 'image'],
  [['xlsx', 'xls', 'csv', 'ods'], 'table_chart'],
  [['pptx', 'ppt', 'odp'], 'slideshow'],
  [['doc', 'docx', 'odt', 'rtf', 'md', 'txt', 'text', 'epub'], 'description'],
];
const fileIconName = name => {
  const ext = (String(name).split('.').pop() || '').toLowerCase();
  return (FILE_ICONS.find(([exts]) => exts.includes(ext)) || [null, 'article'])[1];
};

/* Il nome della sorgente è vocabolario dell'interfaccia (Paperless, Nextcloud…),
 * quindi si traduce — ma su chiave derivata e con ripiego sulla chiave grezza,
 * così una sorgente nuova lato ingest compare comunque invece di sparire. */
/* A plural count with the number in the locale's format: the catalog's
 * `{count}` is interpolated raw (i18n.js), and 197314 must read «197.314». */
const withNum = (text, count) => text.replace(String(count), n(count));

const sourceName = key => t(`tab.rag.source.${key}`, null, key);

export async function init(el) {
  root = el;
  // I colori, gli hover e i fondi stanno in css/components.css (blocco
  // «Documenti (RAG)»): dipendono dal tema o da uno stato, e §2.3 vieta di
  // lasciarli inline. Qui restano solo la struttura e le etichette.
  el.innerHTML = `
    <section class="rag" aria-label="${escHtml(t('tab.rag.region'))}">
      <p class="rag-kpis" id="rag-kpis" role="group"
           aria-label="${escHtml(t('tab.rag.kpi_group'))}"></p>
      <div class="rag-field">
        <span class="rag-glyph" aria-hidden="true">${icon('search', { size: 19 })}</span>
        <input id="rag-q" class="rag-input" type="search" autocomplete="off"
               spellcheck="false"
               placeholder="${escHtml(t('tab.rag.placeholder'))}"
               aria-label="${escHtml(t('tab.rag.input_label'))}">
      </div>
      <div id="rag-body"></div>
    </section>`;
  kpiEl = el.querySelector('#rag-kpis');
  bodyEl = el.querySelector('#rag-body');
  inputEl = el.querySelector('#rag-q');

  root.addEventListener('click', onClick);
  inputEl.addEventListener('input', e => onType(e.target.value));

  await load();
}

export async function refresh() {
  if (!root) return;
  await load();
}

// ── caricamento ──────────────────────────────────────────────────────────────

/**
 * Due richieste in parallelo e due rendering, non uno.
 *
 * `/v1/stats` risponde in 0,35 s e sa già quanti documenti e quanti chunk ha
 * l'utente; `/rag/sources` ci mette 2,4 s perché manda 1,2 MB di righe. Aspettare
 * la seconda per disegnare la prima significherebbe due secondi e mezzo di
 * pagina vuota per dei numeri che erano pronti da due.
 */
async function load() {
  view = 'sources';
  if (inputEl) inputEl.value = '';
  bodyEl.innerHTML = waiting(t('tab.rag.loading_sources'));
  kpiEl.innerHTML = kpiSkeleton();

  // `scopes` viene da /v1/stats e non è indovinato qui: è la lista che il server
  // considera leggibile da questo utente (sé stesso più i gruppi condivisi), ed è
  // la stessa su cui ha contato i totali. Aggregare l'elenco su scope diversi da
  // quelli dei KPI farebbe due numeri che non tornano nella stessa schermata.
  const statsP = api(`/v1/stats?user_id=${encodeURIComponent(state.user)}`)
    .catch(() => null);
  const statusP = fetch(`${RAG}/ingest-status`)
    .then(r => r.ok ? r.json() : { sources: [] })
    .catch(() => ({ sources: [] }));

  totals = await statsP;
  const scopes = totals?.scopes?.length ? totals.scopes : [state.user];
  renderKpis();

  try {
    const rows = await Promise.all(scopes.map(u =>
      fetch(`${RAG}/sources?user_id=${encodeURIComponent(u)}`)
        .then(r => r.ok ? r.json() : { sources: [] })));
    // Un documento condiviso può comparire in due scope: `doc_id` più sorgente è
    // la sua identità (lo è anche lato server, che raggruppa su quelle colonne),
    // e contarlo due volte gonfierebbe sia l'elenco sia la quota della barra.
    const seen = new Set();
    docs = [];
    for (const r of rows)
      for (const s of (r.sources || [])) {
        const k = `${s.source}\u0000${s.doc_id}`;
        if (seen.has(k)) continue;
        seen.add(k);
        docs.push(s);
      }
    statuses = new Map(((await statusP).sources || []).map(s => [s.source, s]));
    renderKpis();
    renderSources();
  } catch (e) {
    bodyEl.innerHTML = empty(t('tab.rag.error', { message: e.message }));
  }
}

// ── riga KPI ─────────────────────────────────────────────────────────────────

/* Totals inline (DESIGN.md §4 «Documenti»): one mono line instead of four
 * KPI cards. Before the numbers arrive it holds a dash, so the line keeps its
 * height and the list below does not jump. */
function kpiSkeleton() {
  return '<span class="rag-total">—</span>';
}

function renderKpis() {
  // The two totals come from /v1/stats when it answers (counted in SQL over
  // every scope); otherwise from what the list already says — less, but true.
  // No dash where a number exists, no number where none does.
  const nDocs = totals?.documents?.total ?? (docs.length || null);
  const nChunks = totals?.documents?.chunks
    ?? (docs.length ? docs.reduce((s, x) => s + (Number(x.chunks) || 0), 0) : null);
  const nSources = docs.length ? new Set(docs.map(x => x.source || '?')).size : null;

  // The last index: the newest `updated_at` of /rag/ingest-status — when an
  // ingest really closed a round. Not `generated_at` of /v1/stats, which is
  // only when we asked.
  const last = [...statuses.values()]
    .map(s => s.updated_at).filter(Boolean).sort().pop();

  const parts = [];
  if (nDocs != null) parts.push(withNum(t('tab.rag.docs_count', { count: nDocs }), nDocs));
  if (nChunks != null) parts.push([withNum(t('tab.rag.chunks_count', { count: nChunks }), nChunks), t('tab.rag.chunk_hint')]);
  if (nSources != null) parts.push(withNum(t('tab.rag.sources_count', { count: nSources }), nSources));
  if (last) parts.push(t('tab.rag.last_index', { ago: agoText(last) }));
  kpiEl.innerHTML = parts.length
    ? parts.map(x => [].concat(x)).map(([text, hint]) =>
      `<span class="rag-total"${hint ? ` title="${escHtml(hint)}"` : ''}>${escHtml(text)}</span>`).join('')
    : kpiSkeleton();
  if (last) kpiEl.title = d(last, { dateStyle: 'short', timeStyle: 'short' });
}

// ── card «SORGENTI INDICIZZATE» ──────────────────────────────────────────────

/**
 * Stato operativo di una sorgente, e il primo dei due scostamenti dichiarati.
 *
 * La specifica vuole un'etichetta fra «sincronizzata», «in corso 64%» e «in
 * pausa». Le prime due parole esistono, il 64% no: `ingest_source_status`
 * conosce **due soli** stati, `complete` e `failed`
 * (`mem0-ingest/ingest.py:2888`), scritti a fine giro — non c'è nessun
 * contatore di avanzamento da nessuna parte, e «in pausa» non è uno stato che
 * questo ingest sappia rappresentare. Inventare una percentuale in una scheda
 * che serve a dire se i documenti sono indicizzati sarebbe la bugia più
 * costosa possibile.
 *
 * Quindi: il PALLINO e l'ETICHETTA dicono lo stato vero (quello che l'API sa),
 * e la BARRA — che la specifica vuole, ed è utile — misura un'altra cosa vera,
 * la quota di chunk che quella sorgente occupa nell'indice. È il numero che
 * risponde alla domanda per cui si guarda questa card («dove stanno i miei
 * documenti»): misurato, Nextcloud da sola è il 92% dei documenti. La barra non
 * mostra cifre, così non può essere letta come un avanzamento; la quota sta nel
 * `title` a parole.
 */
function sourceState(src, lastIndexed) {
  const row = statuses.get(src);
  // No status row: the source has never reported a round. What is known is
  // when its newest chunks were written (`indexed_at` of /rag/sources): that
  // age replaces «stato non noto» (DESIGN.md §4).
  if (!row) return { kind: 'unknown', error: '', at: lastIndexed || '' };
  if (row.status === 'complete') return { kind: 'synced', error: '', at: row.updated_at || '' };
  return { kind: 'failed', error: (row.details || {}).last_error || '', at: row.updated_at || '' };
}

/** The state's words: «sincronizzata 2 h fa», «non riuscito 1 g fa»,
 *  «indicizzata 3 g fa»; just the state when no time is known. */
function stateText(st) {
  if (st.at) return t(`tab.rag.state_ago.${st.kind}`, { ago: agoText(st.at) });
  return st.kind === 'unknown' ? '' : t(`tab.rag.state.${st.kind}`);
}

const TONE = { synced: 'aqua', failed: 'rose', unknown: '' };

function renderSources() {
  view = 'sources';
  if (!docs.length) {
    bodyEl.innerHTML = `<div class="rag-panel">${panelHead(0)}
      <div class="rag-empty">
        <p>${escHtml(t('tab.rag.empty'))}</p>
        <button type="button" class="btn" data-action="connect">${escHtml(t('tab.rag.connect'))}</button>
      </div></div>`;
    return;
  }

  const by = new Map();
  for (const s of docs) {
    const k = s.source || 'unknown';
    const e = by.get(k) || { docs: 0, chunks: 0, last: '' };
    e.docs++;
    e.chunks += Number(s.chunks) || 0;
    if (s.indexed_at && s.indexed_at > e.last) e.last = s.indexed_at;
    by.set(k, e);
  }
  const allChunks = [...by.values()].reduce((s, e) => s + e.chunks, 0) || 1;
  // Ordine per peso nell'indice e non alfabetico: la prima riga è quella che
  // contiene quasi tutto, ed è l'informazione che si cerca aprendo la card.
  const rows = [...by.entries()].sort((a, b) => b[1].chunks - a[1].chunks);
  // The bar is sqrt-scaled against the biggest source (DESIGN.md §4): linear,
  // Nextcloud at 92% left every other source an invisible sliver.
  const maxRoot = Math.sqrt(rows[0][1].chunks) || 1;

  bodyEl.innerHTML = `<div class="rag-panel">${panelHead(rows.length)}
    <ul class="rag-src-list">` + rows.map(([src, info]) => {
      const st = sourceState(src, info.last);
      const when = stateText(st);
      const share = info.chunks / allChunks;
      // Precisione crescente al calare della quota. Misurato: Nextcloud è il
      // 99% dei chunk, e con la sola cifra intera TUTTE le altre nove sorgenti
      // dicevano «0%» — compresa Paperless, che di chunk ne ha 1.228. Uno zero
      // al posto di un numero piccolo non è arrotondamento, è cancellazione.
      const pct = n(share, {
        style: 'percent',
        maximumFractionDigits: share < 0.001 ? 3 : (share < 0.01 ? 2 : 0),
      });
      return `<li>
        <button type="button" class="rag-src" data-action="show-source" data-src="${escHtml(src)}"
                aria-label="${escHtml(t('tab.rag.open_source', { source: sourceName(src) }))}">
          <span class="tdot" data-tone="${escHtml(TONE[st.kind])}" aria-hidden="true"></span>
          <span class="rag-src-id">
            <span class="rag-src-name">${escHtml(sourceName(src))}</span>
            <span class="rag-src-key">${escHtml(src)}</span>
          </span>
          <span class="rag-src-nums">
            <span class="rag-src-docs">${escHtml(withNum(t('tab.rag.docs_count', { count: info.docs }), info.docs))}</span>
            <span class="rag-src-chunks">${escHtml(withNum(t('tab.rag.chunks_count', { count: info.chunks }), info.chunks))}</span>
          </span>
          <span class="rag-bar" title="${escHtml(t('tab.rag.share', { pct }))}" aria-hidden="true">
            <span class="rag-bar-fill"
                  style="width:${Math.max(3, Math.round(Math.sqrt(info.chunks) / maxRoot * 100))}%"></span>
          </span>
          <span class="rag-state" data-state="${escHtml(st.kind)}"
                ${st.error ? `title="${escHtml(st.error)}"` : ''}>${escHtml(when)}</span>
        </button>
      </li>`;
    }).join('') + `</ul></div>`;
}

function panelHead(count) {
  return `<div class="rag-panel-head">
    <span class="rag-panel-icon" aria-hidden="true">${icon('folder', { size: 19 })}</span>
    <h2 class="rag-panel-title">${escHtml(t('tab.rag.sources_title'))}</h2>
    <span class="rag-panel-count">${escHtml(t('tab.rag.sources_count', { count }))}</span>
    <button type="button" class="rag-link" data-action="connect">${icon('add_link', { size: 17 })}<span class="rag-link-label">${escHtml(t('tab.rag.connect_short'))}</span></button>
    <button type="button" class="icon-btn rag-reload" data-action="reload"
            aria-label="${escHtml(t('tab.rag.reload'))}" title="${escHtml(t('tab.rag.reload'))}">${icon('refresh', { size: 18 })}</button>
  </div>`;
}

// ── vista di una sorgente ────────────────────────────────────────────────────

function showSource(src) {
  view = 'docs';
  selected = src;
  if (inputEl) inputEl.value = '';
  shown = docs.filter(s => (s.source || 'unknown') === src);

  const crumbs = breadcrumb([
    { label: t('tab.rag.crumb_root'), action: 'back-sources' },
    { label: sourceName(src) },
  ]);

  let body;
  if (src === 'nextcloud' && shown.length) {
    ncCounter = 0;
    ncFiles = {};
    const tree = ncTree(shown);
    const chunks = shown.reduce((s, x) => s + (Number(x.chunks) || 0), 0);
    body = `<div class="rag-toolbar">
        <button type="button" class="rag-link" data-action="nc-collapse">${escHtml(t('tab.rag.collapse_all'))}</button>
        <button type="button" class="rag-link" data-action="nc-expand">${escHtml(t('tab.rag.expand_all'))}</button>
        <span class="rag-toolbar-meta">${escHtml(withNum(t('tab.rag.docs_count', { count: shown.length }), shown.length))} · ${escHtml(withNum(t('tab.rag.chunks_count', { count: chunks }), chunks))}</span>
      </div>
      <div class="rag-tree">${ncNode(tree)}</div>`;
  } else if (shown.length) {
    body = `<ul class="rag-doc-list">` + shown.map((doc, i) =>
      `<li><button type="button" class="rag-doc" data-action="open-doc" data-idx="${i}">
        <span class="rag-doc-glyph" aria-hidden="true">${icon(fileIconName(doc.title || doc.doc_id || ''), { size: 18 })}</span>
        <span class="rag-doc-title">${escHtml(doc.title || doc.doc_id || '—')}</span>
        <span class="rag-doc-chunks">${escHtml(withNum(t('tab.rag.chunks_count', { count: Number(doc.chunks) || 0 }), Number(doc.chunks) || 0))}</span>
        <span class="rag-doc-arrow" aria-hidden="true">${icon('chevron_right', { size: 18 })}</span>
      </button></li>`).join('') + `</ul>`;
  } else {
    body = empty(t('tab.rag.no_docs'));
  }
  bodyEl.innerHTML = crumbs + body;
}

// ── albero Nextcloud ─────────────────────────────────────────────────────────
// Nextcloud tende a essere la gran parte dell'indice (migliaia di documenti): un
// elenco piatto di migliaia di righe non è consultabile, e l'albero ricostruito dal `doc_id`
// è l'unica gerarchia disponibile — /rag/sources non manda un percorso.
const NC_PREFIX = '/remote.php/dav/files/admin/';

function ncTree(list) {
  const rootNode = { folders: {}, files: [] };
  for (const doc of list) {
    let path = doc.doc_id || '';
    if (path.startsWith(NC_PREFIX)) path = path.slice(NC_PREFIX.length);
    const parts = path.split('/').filter(Boolean);
    const name = parts.pop() || path;
    let node = rootNode;
    for (const part of parts) {
      node.folders[part] = node.folders[part] || { folders: {}, files: [] };
      node = node.folders[part];
    }
    node.files.push({ name, doc });
  }
  return rootNode;
}

function ncChunks(node) {
  let total = node.files.reduce((s, f) => s + (Number(f.doc.chunks) || 0), 0);
  for (const sub of Object.values(node.folders)) total += ncChunks(sub);
  return total;
}

function ncNode(node, level = 0) {
  let html = '';
  for (const name of Object.keys(node.folders).sort()) {
    const sub = node.folders[name];
    const subChunks = ncChunks(sub);
    const id = `ncf-${ncCounter++}`;
    // `padding-left` calcolato: è layout una-tantum che dipende dal livello, il
    // solo caso che §2.3 lascia inline. Colori e fondi sono nella classe.
    html += `<div class="rag-node">
      <button type="button" class="rag-folder" data-action="nc-folder" data-folder="${escHtml(id)}"
              aria-expanded="false" aria-controls="${escHtml(id)}-children"
              style="padding-left:${8 + level * 16}px">
        <span class="rag-folder-arrow" aria-hidden="true">${icon('chevron_right', { size: 18 })}</span>
        <span class="rag-folder-name">${escHtml(name)}</span>
        <span class="rag-folder-count">${escHtml(withNum(t('tab.rag.chunks_count', { count: subChunks }), subChunks))}</span>
      </button>
      <div class="rag-children collapsed" id="${escHtml(id)}-children">${ncNode(sub, level + 1)}</div>
    </div>`;
  }
  for (const file of node.files.slice().sort((a, b) => a.name.localeCompare(b.name))) {
    const id = `ncfile-${ncCounter++}`;
    ncFiles[id] = file.doc;
    html += `<div class="rag-node">
      <button type="button" class="rag-file" data-action="nc-file" data-file="${escHtml(id)}"
              aria-expanded="false" aria-controls="${escHtml(id)}-chunks"
              style="padding-left:${8 + level * 16}px">
        <span class="rag-file-glyph" aria-hidden="true">${icon(fileIconName(file.name), { size: 18 })}</span>
        <span class="rag-file-name">${escHtml(file.name)}</span>
        <span class="rag-file-count">${escHtml(withNum(t('tab.rag.chunks_count', { count: Number(file.doc.chunks) || 0 }), Number(file.doc.chunks) || 0))}</span>
      </button>
      <div class="rag-inline hidden" id="${escHtml(id)}-chunks"></div>
    </div>`;
  }
  return html;
}

async function toggleNcFile(id, btn) {
  const box = root.querySelector(`#${id}-chunks`);
  if (!box) return;
  if (!box.classList.contains('hidden')) {
    box.classList.add('hidden');
    btn?.setAttribute('aria-expanded', 'false');
    return;
  }
  box.classList.remove('hidden');
  btn?.setAttribute('aria-expanded', 'true');
  if (box.dataset.loaded) return;
  box.innerHTML = waiting(t('tab.rag.loading_chunks'));
  const doc = ncFiles[id];
  try {
    const data = await fetchDoc(doc.doc_id);
    const chunks = data.chunks || [];
    box.innerHTML = chunks.length
      ? chunks.map(ch => chunkBlock(ch, chunks.length, 'rag-chunk--inline')).join('')
      : empty(t('tab.rag.no_chunks'));
    box.dataset.loaded = '1';
  } catch (e) {
    box.innerHTML = `<p class="rag-error">${escHtml(t('tab.rag.error', { message: e.message }))}</p>`;
  }
}

// ── documento ────────────────────────────────────────────────────────────────

function fetchDoc(docId) {
  return fetch(`${RAG}/document?doc_id=${encodeURIComponent(docId)}` +
               `&user_id=${encodeURIComponent(state.user)}`)
    .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); });
}

function chunkBlock(ch, total, extra = '') {
  return `<article class="rag-chunk ${escHtml(extra)}">
    <div class="rag-chunk-idx">§ ${escHtml(n((ch.index | 0) + 1))} / ${escHtml(n(total))}</div>
    <p class="rag-chunk-text">${escHtml(ch.text || '')}</p>
  </article>`;
}

async function showDocument(docId, title, src) {
  view = 'document';
  const crumbs = breadcrumb([
    { label: t('tab.rag.crumb_root'), action: 'back-sources' },
    { label: sourceName(src), action: 'back-source' },
    { label: title },
  ]);
  bodyEl.innerHTML = crumbs + waiting(t('tab.rag.loading_doc'));
  try {
    const data = await fetchDoc(docId);
    const chunks = data.chunks || [];
    bodyEl.innerHTML = crumbs +
      `<h2 class="rag-label">${escHtml(withNum(t('tab.rag.chunks_count', { count: chunks.length }), chunks.length))}</h2>
       <div class="rag-chunks">${chunks.map(ch => chunkBlock(ch, chunks.length)).join('')}</div>`;
  } catch (e) {
    bodyEl.innerHTML = crumbs + empty(t('tab.rag.error', { message: e.message }));
  }
}

// ── ricerca ──────────────────────────────────────────────────────────────────

function onType(value) {
  clearTimeout(searchTimer);
  const q = value.trim();
  if (!q) {
    if (view === 'docs' && selected) showSource(selected);
    else renderSources();
    return;
  }
  view = 'search';
  // 600 ms e non 400: ogni battuta costa 1,5-3,7 s di retrieval con un
  // cross-encoder su CPU condivisa con tutto il resto della casa. Il debounce
  // corto di prima mandava una ricerca completa a metà parola.
  searchTimer = setTimeout(() => search(q), 600);
}

async function search(query) {
  bodyEl.innerHTML = waiting(t('tab.rag.searching'));
  const t0 = performance.now();
  try {
    const scopes = totals?.scopes?.length ? totals.scopes : [state.user];
    const r = await fetch(`${RAG}/search`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      // Entrambi i campi, per la ragione spiegata in testa al file: `user_ids`
      // per il server nuovo, `user_id` perché quello in esecuzione lo ignora.
      body: JSON.stringify({ query, user_id: state.user, user_ids: scopes, limit: 12 }),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const data = await r.json();
    renderResults(data.results || [], query, performance.now() - t0);
  } catch (e) {
    bodyEl.innerHTML = empty(t('tab.rag.error', { message: e.message }));
  }
}

/**
 * Secondo scostamento dichiarato: **il punteggio non si mostra più.**
 *
 * `/v1/search` restituisce in `score` la cosine quando il chunk arriva dalla
 * gamba vettoriale e `rrf*K` (0,90-0,98) quando arriva solo dalla gamba
 * full-text — lo dice il server stesso (`eri-rag-api/server.py`, commento su
 * `SearchRequest.user_ids`). Il codice precedente scriveva «↑0,55» accanto a
 * «↑0,95» come se fossero la stessa misura: erano due scale diverse, e il
 * risultato peggiore sembrava il migliore. L'ordine della lista è invece
 * corretto — è quello del cross-encoder — quindi l'ordine è l'unico segnale che
 * resta. Un numero sbagliato è peggio di nessun numero.
 *
 * Il tempo mostrato è quello misurato dal client (`performance.now()`), non un
 * valore del server: /v1/search non manda `took_ms`. È il tempo che la persona
 * ha davvero aspettato, ed è dichiarato come tale dall'etichetta.
 */
function renderResults(results, query, ms) {
  if (!results.length) {
    bodyEl.innerHTML = empty(t('tab.rag.no_results', { query }));
    return;
  }
  bodyEl.innerHTML =
    `<div class="rag-results-meta">
      <span class="rag-label">${escHtml(t('tab.rag.results_count', { count: results.length }))}</span>
      <span class="rag-took">${escHtml(t('tab.rag.took', { ms: n(Math.round(ms)) }))}</span>
    </div>` +
    results.map(res => {
      const src = res.source || 'unknown';
      const full = res.text || '';
      // Il risultato porta al documento intero: `doc_id` e `source` ci sono, e
      // un estratto senza il modo di vedere il resto del documento costringeva a
      // ritrovarlo a mano nell'albero delle sorgenti.
      return `<article class="rag-hit" data-source="${escHtml(src)}">
        <button type="button" class="rag-hit-open" data-action="open-hit"
                data-doc="${escHtml(res.doc_id || '')}" data-src="${escHtml(src)}"
                data-title="${escHtml(res.title || res.doc_id || '—')}">
          <span class="rag-hit-head">
            <span class="rag-src-badge"><span class="tdot" data-tone="aqua" aria-hidden="true"></span>${escHtml(sourceName(src))}</span>
            <span class="rag-hit-title">${escHtml(res.title || res.doc_id || '—')}</span>
            ${res.user_id && res.user_id !== state.user
              ? `<span class="badge">${escHtml(res.user_id)}</span>` : ''}
          </span>
          <span class="rag-hit-text">${escHtml(clip(full))}</span>
        </button>
      </article>`;
    }).join('');
}

/** Taglia l'estratto a 320 caratteri su un confine di parola. */
function clip(s) {
  s = String(s || '');
  if (s.length <= 320) return s;
  const cut = s.slice(0, 320);
  const sp = cut.lastIndexOf(' ');
  return (sp > 240 ? cut.slice(0, sp) : cut) + '…';
}

// ── pezzi condivisi ──────────────────────────────────────────────────────────

/**
 * Stato di attesa etichettato, non uno spinner.
 *
 * I due percorsi lenti di questa sezione durano 2,4 s (elenco) e 1,5-3,7 s
 * (ricerca): uno spinner muto per tre secondi si legge come "bloccato". I
 * puntini pulsano con `sb-pulse` e i tre ritardi vivono in components.css;
 * `prefers-reduced-motion` li ferma dal blocco globale di tokens.css, e allora
 * resta l'etichetta — che è la parte che informa.
 */
function waiting(label) {
  return `<div class="rag-wait" role="status">
    <span class="rag-dots" aria-hidden="true"><i></i><i></i><i></i></span>
    <span class="rag-wait-label">${escHtml(label)}</span>
  </div>`;
}

function breadcrumb(items) {
  return '<nav class="rag-crumbs" aria-label="' + escHtml(t('tab.rag.crumbs_label')) + '">' +
    items.map((item, i) => {
      const sep = i > 0 ? '<span class="rag-crumb-sep" aria-hidden="true">›</span>' : '';
      if (i === items.length - 1)
        return `${sep}<span class="rag-crumb-current" aria-current="page">${escHtml(item.label)}</span>`;
      return `${sep}<button type="button" class="rag-crumb" data-action="${escHtml(item.action || '')}">${escHtml(item.label)}</button>`;
    }).join('') + '</nav>';
}

// ── delega degli eventi ──────────────────────────────────────────────────────

function onClick(e) {
  const el = e.target.closest('[data-action]');
  if (!el) return;
  const act = el.dataset.action;

  if (act === 'connect') { showTab('sistema'); return; }
  if (act === 'reload') { load(); return; }
  if (act === 'show-source') { showSource(el.dataset.src); return; }
  if (act === 'back-sources') {
    if (inputEl) inputEl.value = '';
    renderSources();
    return;
  }
  if (act === 'back-source') { showSource(selected); return; }
  if (act === 'open-hit') {
    // `selected` viene impostato qui perché il briciolo di pane «‹ sorgente» del
    // documento aperto da una ricerca deve tornare alla sorgente giusta, non a
    // quella visitata prima della ricerca.
    selected = el.dataset.src;
    showDocument(el.dataset.doc, el.dataset.title, el.dataset.src);
    return;
  }
  if (act === 'open-doc') {
    const doc = shown[Number(el.dataset.idx)];
    if (doc) showDocument(doc.doc_id, doc.title || doc.doc_id, doc.source);
    return;
  }
  if (act === 'nc-folder') {
    const id = el.dataset.folder;
    const children = root.querySelector(`#${id}-children`);
    if (!children) return;
    const collapsed = children.classList.toggle('collapsed');
    el.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
    return;
  }
  if (act === 'nc-file') { toggleNcFile(el.dataset.file, el); return; }
  if (act === 'nc-collapse' || act === 'nc-expand') {
    const collapse = act === 'nc-collapse';
    root.querySelectorAll('.rag-children').forEach(x => x.classList.toggle('collapsed', collapse));
    root.querySelectorAll('.rag-folder').forEach(x => x.setAttribute('aria-expanded', collapse ? 'false' : 'true'));
  }
}
