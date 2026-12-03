// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Documents (RAG) section — README.md §"Documents (RAG)", UI refactor plan
 * §2.1 (restyling of tokens and markup), §2.3 (states go in classes), §3.3
 * (restyling and i18n in the same `innerHTML`, not in two passes).
 *
 * THE SPEC GETS THE ENGINE WRONG, AND HERE IT IS THE WORST POSSIBLE ERROR
 * -----------------------------------------------------------------------
 * The handoff describes this section as «Vector index on your files ·
 * Qdrant». On this stack Qdrant does not exist: the chunks live in **pgvector**,
 * inside the Second Brain's Postgres (`eri_rag`), and search is **hybrid** —
 * cosine on pgvector + Postgres full-text (`simple` and
 * `italian` configurations), fused with RRF (k=60) and then reranked by a cross-encoder on CPU
 * (`eri-rag-api/server.py:523`). The subtitle in the topbar had already been
 * corrected; here the section's texts are corrected, because it is the card that tells
 * the user WHERE their documents live: getting the name of the store wrong is
 * worse than not naming it.
 *
 * TIMINGS MEASURED on 30/07 against production. They are the reason for every wait state in
 * this file:
 *   · `GET /rag/sources?user_id=alice`   2.4-2.5 s and **1.2 MB** (4,454 rows:
 *     one row per document, not per source — the aggregation is ours).
 *   · `POST /rag/search`                  1.5-3.7 s, measured 2.4 s. Dominated by the
 *     cross-encoder on CPU, ~250 ms per document. No "flash" spinner: the wait
 *     state must be credible for those seconds, so it is labeled
 *     and pulses (`.rag-dots`), as in Search.
 *   · `GET /api/v1/stats?user_id=…`       0.35 s. This is where the two big KPIs come from
 *     (4,548 documents, 197,314 chunks) *before* the list: the KPI row appears
 *     in half a second instead of waiting for the two and a half seconds of the rest.
 *   · `GET /rag/ingest-status`            0.008 s. Operational state per source.
 *
 * WHY `user_ids` IS SENT TOGETHER WITH `user_id`, not instead of it.
 * `SearchRequest` has accepted `user_ids` (list) since a recent commit, and a single
 * call for several scopes avoids paying for the rerank twice. But the running `eri-rag-api`
 * container **does not have that code yet** (verified on 30/07:
 * `grep -c user_ids /app/server.py` → 0), and Pydantic silently ignores unknown
 * fields: sending only `user_ids`, the old server fell back to the default
 * `user_id="alice"` and searched only the wrong scope without saying so.
 * Sending both, the new server uses the list and the old one the primary
 * scope: worst case `family` is lost, never looking in another person's scope
 * believing it is one's own.
 *
 * DEVIATIONS FROM THE SPEC, declared (details in the comments below):
 *   1. the progress bar does not show «in progress 64%»: a progress
 *      percentage does not exist in this stack (see `sourceState`);
 *   2. search results no longer show the score: `score` mixes two
 *      incomparable scales (see `renderResults`).
 */
import { RAG, api } from '../api.js';
import { escHtml, empty, icon, agoText } from '../ui.js';
import { state, showTab } from '../app.js';
import { t, n, d } from '../i18n.js';
import { sourceHealth } from './rag-source-model.js';

let root, kpiEl, bodyEl, inputEl;

let docs = [];            // one row per document, merged across all scopes
let overviewBy = new Map(); // source → row of /v1/ingest/overview (owner only; empty for the others)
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

/* The source name is interface vocabulary (Paperless, Nextcloud…),
 * so it is translated — but on a derived key and with a fallback to the raw key,
 * so that a source new on the ingest side still appears instead of vanishing. */
/* A plural count with the number in the locale's format: the catalog's
 * `{count}` is interpolated raw (i18n.js), and 197314 must read «197.314». */
const withNum = (text, count) => text.replace(String(count), n(count));

const sourceName = key => t(`tab.rag.source.${key}`, null, key);

export async function init(el) {
  root = el;
  // Colors, hovers and backgrounds live in css/components.css (block
  // «Documents (RAG)»): they depend on the theme or on a state, and §2.3 forbids
  // leaving them inline. Only the structure and the labels remain here.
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
 * Two requests in parallel and two renderings, not one.
 *
 * `/v1/stats` answers in 0.35 s and already knows how many documents and chunks
 * the user has; `/rag/sources` takes 2.4 s because it sends 1.2 MB of rows. Waiting for
 * the second to draw the first would mean two and a half seconds of
 * empty page for numbers that were ready after two.
 */
async function load() {
  view = 'sources';
  if (inputEl) inputEl.value = '';
  bodyEl.innerHTML = waiting(t('tab.rag.loading_sources'));
  kpiEl.innerHTML = kpiSkeleton();

  // `scopes` comes from /v1/stats and is not guessed here: it is the list that the server
  // considers readable by this user (themselves plus the shared groups), and it is
  // the same one on which it counted the totals. Aggregating the list over different scopes
  // than the KPIs would give two numbers that do not match on the same screen.
  const statsP = api(`/v1/stats?user_id=${encodeURIComponent(state.user)}`)
    .catch(() => null);
  const statusP = fetch(`${RAG}/ingest-status`)
    .then(r => r.ok ? r.json() : { sources: [] })
    .catch(() => ({ sources: [] }));

  // Which sources still have a connector behind them (owner only: anyone else gets no labels from it).
  const overviewP = api('/v1/ingest/overview').then(o => (o && o.sources) || []).catch(() => []);

  totals = await statsP;
  const scopes = totals?.scopes?.length ? totals.scopes : [state.user];
  renderKpis();

  try {
    const rows = await Promise.all(scopes.map(u =>
      fetch(`${RAG}/sources?user_id=${encodeURIComponent(u)}`)
        .then(r => r.ok ? r.json() : { sources: [] })));
    // A shared document can appear in two scopes: `doc_id` plus source is
    // its identity (it is also server-side, which groups on those columns),
    // and counting it twice would inflate both the list and the share of the bar.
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
    overviewBy = new Map(((await overviewP) || []).map(s => [s.source, s]));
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
 * Operational state of a source, and the first of the two declared deviations.
 *
 * The spec wants a label among «synchronized», «in progress 64%» and «paused».
 * The first two words exist, the 64% does not: `ingest_source_status`
 * knows **only two** states, `complete` and `failed`
 * (`mem0-ingest/ingest.py:2888`), written at the end of a run — there is no
 * progress counter anywhere, and «paused» is not a state that
 * this ingest knows how to represent. Inventing a percentage in a card
 * that serves to say whether documents are indexed would be the most
 * costly lie possible.
 *
 * So: the DOT and the LABEL say the true state (what the API knows),
 * and the BAR — which the spec wants, and which is useful — measures another true thing,
 * the share of chunks that source occupies in the index. It is the number that
 * answers the question this card is looked at for («where are my
 * documents»): measured, Nextcloud alone is 92% of the documents. The bar does not
 * show figures, so it cannot be read as progress; the share is in the
 * `title` in words.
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
  // Ordered by weight in the index and not alphabetically: the first row is the one that
  // contains almost everything, and it is the information one looks for when opening the card.
  const rows = [...by.entries()].sort((a, b) => b[1].chunks - a[1].chunks);
  // The bar is sqrt-scaled against the biggest source (DESIGN.md §4): linear,
  // Nextcloud at 92% left every other source an invisible sliver.
  const maxRoot = Math.sqrt(rows[0][1].chunks) || 1;

  bodyEl.innerHTML = `<div class="rag-panel">${panelHead(rows.length)}
    <ul class="rag-src-list">` + rows.map(([src, info]) => {
      const st = sourceState(src, info.last);
      const when = stateText(st);
      const share = info.chunks / allChunks;
      const health = sourceHealth({ src, lastIndexed: info.last, status: statuses.get(src) || null,
                                    overview: overviewBy.get(src) || null });
      const healthHtml = health
        ? `<span class="rag-health" data-health="${escHtml(health.kind)}" title="${escHtml(t(`tab.rag.health.hint_${health.kind}`))}">${escHtml(
            health.kind === 'stale' ? t('tab.rag.health.stale', { days: health.days }) : t('tab.rag.health.disconnected'))}</span>`
        : '';
      // Increasing precision as the share shrinks. Measured: Nextcloud is
      // 99% of the chunks, and with the integer figure alone ALL the other nine sources
      // said «0%» — Paperless included, which has 1,228 chunks. A zero
      // in place of a small number is not rounding, it is erasure.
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
            ${healthHtml}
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

// ── view of a source ─────────────────────────────────────────────────────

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

// ── Nextcloud tree ───────────────────────────────────────────────────────────
// Nextcloud tends to be most of the index (thousands of documents): a
// flat list of thousands of rows is not browsable, and the tree rebuilt from `doc_id`
// is the only hierarchy available — /rag/sources does not send a path.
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
    // Computed `padding-left`: it is one-off layout that depends on the level, the
    // only case that §2.3 leaves inline. Colors and backgrounds are in the class.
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
  // 600 ms and not 400: every keystroke costs 1.5-3.7 s of retrieval with a
  // cross-encoder on a CPU shared with everything else in the house. The earlier short
  // debounce sent a full search in the middle of a word.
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
      // Both fields, for the reason explained at the top of the file: `user_ids`
      // for the new server, `user_id` because the running one ignores it.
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
 * Second declared deviation: **the score is no longer shown.**
 *
 * `/v1/search` returns in `score` the cosine when the chunk comes from the
 * vector leg and `rrf*K` (0.90-0.98) when it comes only from the full-text
 * leg — the server itself says so (`eri-rag-api/server.py`, comment on
 * `SearchRequest.user_ids`). The previous code wrote «↑0.55» next to
 * «↑0.95» as if they were the same measure: they were two different scales, and the
 * worse result looked like the better one. The order of the list, on the other hand,
 * is correct — it is the cross-encoder's — so order is the only signal that
 * remains. A wrong number is worse than no number.
 *
 * The time shown is the one measured by the client (`performance.now()`), not a
 * server value: /v1/search does not send `took_ms`. It is the time the person
 * actually waited, and the label declares it as such.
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
      // The result leads to the whole document: `doc_id` and `source` are there, and
      // an excerpt without a way to see the rest of the document forced people to
      // find it again by hand in the source tree.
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

/** Cuts the excerpt to 320 characters on a word boundary. */
function clip(s) {
  s = String(s || '');
  if (s.length <= 320) return s;
  const cut = s.slice(0, 320);
  const sp = cut.lastIndexOf(' ');
  return (sp > 240 ? cut.slice(0, sp) : cut) + '…';
}

// ── pezzi condivisi ──────────────────────────────────────────────────────────

/**
 * Labeled wait state, not a spinner.
 *
 * The two slow paths of this section last 2.4 s (list) and 1.5-3.7 s
 * (search): a mute spinner for three seconds reads as "stuck". The
 * dots pulse with `sb-pulse` and the three delays live in components.css;
 * `prefers-reduced-motion` stops them via the global block in tokens.css, and then
 * the label remains — which is the part that informs.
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

// ── event delegation ──────────────────────────────────────────────────────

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
    // `selected` is set here because the «‹ source» breadcrumb of the
    // document opened from a search must go back to the right source, not to
    // the one visited before the search.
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
