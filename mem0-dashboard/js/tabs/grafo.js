/**
 * Sezione Grafo — il grafo semantico della conoscenza.
 *
 * README.md §"Grafo" (canvas + inspector 300px, legenda a pill, conteggio mono),
 * UI refactor plan §2.1, §2.3 (classi invece di inline), §3.3-3.4
 * (restyling e i18n nella stessa `innerHTML`), §7.
 *
 * La specifica dice esplicitamente che il canvas «resta quello già implementato,
 * da ristilare con i token, non da riscrivere»: la simulazione a forze D3, la
 * ego-view, il salvataggio delle posizioni e i filtri sono quelli di prima. Ciò
 * che cambia è dove stanno i colori e in che lingua sono le parole.
 *
 * IL DEBITO DI COLORE, che era il vero motivo di questa sezione
 * -------------------------------------------------------------
 * Erano 30 esadecimali cablati, il file peggiore del progetto e tre quarti del
 * debito residuo. Ora sono zero: la mappatura tipo → tinta e la ruota delle
 * comunità stanno in `css/components.css` (blocco «Grafo»), che spiega per
 * esteso *perché* quella e non un'altra. Qui restano solo i due attributi che la
 * pilotano, `data-type` e `data-com`, che sono dati e non colori.
 *
 * Nota della consegna, e vale la pena ripeterla: `fill` e `stroke` come attributi
 * SVG non sono «stile inline» nel senso di §2.3 — sono attributi di presentazione
 * — ma un colore scritto lì nessun tema può ridefinirlo. Stessa regola, quindi
 * niente `.attr('fill', …)` calcolato in JS: i cerchi prendono il colore da una
 * classe e da `--tone`.
 *
 * TRE COSE TROVATE GUARDANDO I DATI VERI, non il codice
 * -----------------------------------------------------
 * Snapshot reale (`/v1/graph/snapshot?user_id=alice`): 1.671 nodi, 2.555 link.
 *
 * 1. GUASTO VIVO E SILENZIOSO. `renderRelatedInto` chiamava
 *    `/v1/graph/related/<nome>?limit=15` senza `user_id`. L'endpoint risponde
 *    **422** (`{"detail":"parametro 'user_id' mancante"}`), il `catch {}` lo
 *    inghiottiva, e i due blocchi «DOCUMENTI COLLEGATI» ed «ENTITÀ CORRELATE»
 *    non comparivano mai — su nessuna entità, per nessun utente. Verificato con
 *    curl in entrambi i modi: senza `user_id` 422, con `user_id` una risposta
 *    piena. Il parametro c'è ora.
 * 2. `Project` NON era nella mappa dei colori. È il terzo tipo per numerosità
 *    (231 nodi su 1.671) e finiva tutto nel grigio del ramo di default, insieme
 *    ai tipi davvero sconosciuti. Ora ha il suo colore, `--accent`, che è quello
 *    che la specifica gli assegna.
 * 3. `Event` e `Organization` avevano lo STESSO esadecimale (`#fb923c`): 8 chiavi
 *    per 7 tinte. La palette «distinta» non lo era.
 *
 * QUELLO CHE NON C'È, e non è una dimenticanza
 * --------------------------------------------
 * · Nessun conteggio di «memorie collegate» oltre quelle che l'API restituisce:
 *   `/v1/graph/entity/<nome>` dà al massimo 5 memorie (limite lato server), e
 *   mostrarne il numero come se fosse il totale sarebbe una cifra inventata.
 * · Le comunità non hanno un nome: il backend le numera e basta (477 gruppi).
 *   La legenda mostra «Gruppo N · dimensione», che è tutto ciò che esiste.
 */
import { api } from '../api.js';
import { escHtml, spinner, empty, icon } from '../ui.js';
import { topEntity, typeCounts, neighbours, ringPoints } from './graph-ring.js';
import * as GL from './graph-layout.js';
import { state, showTab } from '../app.js';
import * as LiveBrain from './live-brain.js';   // SPEC §221: the Live Brain View overlay
import { t, n as num, d as fmtDate } from '../i18n.js';

// ── stato della vista ────────────────────────────────────────────────────────
let activeTypeFilter = null;   // null = tutti i tipi
let focusEntity = null;        // radice della ego-view (null = grafo intero)
const FOCUS_HOPS = 2;          // raggio del vicinato quando c'è un focus
let minMentions = 1;           // soglia di importanza (node.count)
let colorMode = 'type';        // 'type' | 'community'

// Dodici tinte sulla ruota, contro 477 comunità: la tinta si ripete ~40 volte e
// distingue solo localmente — che è l'unico servizio che può rendere a quel
// rapporto. Il numero vive qui e in `css/components.css`, dove ci sono le
// dodici regole `[data-com="…"]`: cambiarne uno solo lascerebbe i gruppi in
// coda senza colore.
const COMMUNITY_SLOTS = 12;
const communitySlot = c => ((Math.trunc(c || 0) % COMMUNITY_SLOTS) + COMMUNITY_SLOTS) % COMMUNITY_SLOTS;

/* Le etichette dei tipi arrivano dal backend già in inglese (`Person`,
 * `Organization`, …). La chiave si costruisce dal valore e il valore stesso fa
 * da ripiego: un tipo nuovo inventato dall'estrattore LLM appare col suo nome
 * inglese invece che con una chiave grezza a schermo. */
const typeLabel = ty => t(`tab.grafo.type.${ty || 'Entity'}`, null, ty || 'Entity');

/* Chi ha chiesto di non vedere animazioni. Letto a ogni disegno e non una volta
 * sola: la preferenza si cambia a sistema operativo acceso, e il grafo si
 * ridisegna a ogni filtro. */
const reducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

// I link hanno source/target come stringhe prima della simulazione e come
// riferimenti al nodo dopo che D3 li ha mutati.
function lid(x) { return (x && typeof x === 'object') ? x.id : x; }

// Rete ego in ampiezza: radice + tutto ciò che sta entro `hops` passi.
function egoSet(rootId, links, hops) {
  const adj = {};
  links.forEach(l => { const s = lid(l.source), tg = lid(l.target);
    (adj[s] = adj[s] || []).push(tg); (adj[tg] = adj[tg] || []).push(s); });
  const seen = new Set([rootId]); let frontier = [rootId];
  for (let h = 0; h < hops; h++) {
    const nxt = [];
    frontier.forEach(id => (adj[id] || []).forEach(m => { if (!seen.has(m)) { seen.add(m); nxt.push(m); } }));
    frontier = nxt;
  }
  return seen;
}

// ── posizioni salvate in localStorage ────────────────────────────────────────
let currentGraphKey = null;
function posKey(user, hash) { return `graphpos:${user}:${hash}`; }
function loadPositions(key) {
  try { return JSON.parse(localStorage.getItem(key) || '{}'); } catch { return {}; }
}
function savePositions(nodes) {
  if (!currentGraphKey) return;
  const pos = {};
  nodes.forEach(nd => { if (nd.x != null && nd.y != null) pos[nd.id] = [Math.round(nd.x), Math.round(nd.y)]; });
  try { localStorage.setItem(currentGraphKey, JSON.stringify(pos)); } catch {}
}

let root;
let snapshotData = null;   // snapshot in cache, condiviso fra le due viste
let graphZoomBehavior = null;
let d3 = null;             // libreria D3 caricata pigramente
let lastNodes = null;      // nodes from last drawGraph call, for fitView
let radiusOf = null;       // radius function from drawGraph, for fitView
let live = null;           // Live Brain View layer over the full graph (null elsewhere)

// ── caricatore di D3 ─────────────────────────────────────────────────────────
async function loadD3() {
  if (d3) return d3;
  // d3@7.8.5, non-ESM: si carica come <script> e si presenta su window.d3, per
  // cui questo resta un iniettore di tag e non un import. Il src è locale dal
  // 29/07: era cdnjs, cioè una dipendenza di rete per aprire il grafo e una
  // richiesta a Cloudflare a ogni apertura (vendor/README.md). La CSP in
  // nginx.conf ora rifiuterebbe comunque un src esterno.
  if (window.d3) { d3 = window.d3; return d3; }
  await new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = 'vendor/d3/d3.min.js';
    s.onload = resolve;
    s.onerror = reject;
    document.head.appendChild(s);
  });
  d3 = window.d3;
  return d3;
}

// ── punti d'ingresso del modulo ──────────────────────────────────────────────
const isMobile = () => matchMedia('(max-width: 899.98px)').matches;

/* The redesign opens on the ring (DESIGN.md §4): one entity in the centre,
 * its strongest neighbours around it, on desktop and phone alike. The D3
 * force graph stays, one segmented control away («Grafo completo»). */
let mode = 'ring';           // 'ring' | 'full'
let ringRoot = null;         // id of the entity in the centre

export async function init(el) {
  root = el;
  if (mode === 'full' && !isMobile()) await initDesktop(el);
  else await initRing(el);
}

export async function refresh() {
  if (!root) return;
  snapshotData = null;
  await init(root);
}

/** The segmented control between the two views (DESIGN.md §2). */
function modeSegHtml() {
  const item = (m, label) => `<button type="button" class="seg-item${mode === m ? ' active' : ''}" data-mode="${escHtml(m)}" aria-pressed="${String(mode === m)}"><span class="seg-label">${escHtml(label)}</span></button>`;
  return `<div class="space-seg graph-mode" role="group" aria-label="${escHtml(t('tab.grafo.mode_label'))}">`
    + item('ring', t('tab.grafo.mode_ring')) + item('full', t('tab.grafo.mode_full')) + '</div>';
}

// ─────────────────────────────────────────────────────────────────────────────
// RING — the centred entity and its neighbours (desktop and mobile)
// ─────────────────────────────────────────────────────────────────────────────
async function initRing(el) {
  if (live) { live.destroy(); live = null; }
  mode = 'ring';
  el.innerHTML = `
    <section class="graph graph--ring" aria-label="${escHtml(t('tab.grafo.region'))}">
      <div class="graph-top">
        <label class="graph-field">
          <span class="graph-glyph" aria-hidden="true">${icon('search', { size: 19 })}</span>
          <input id="graph-goto" class="graph-input" list="graph-nodes" type="search"
                 autocomplete="off" placeholder="${escHtml(t('tab.grafo.goto'))}"
                 aria-label="${escHtml(t('tab.grafo.goto_label'))}">
          <datalist id="graph-nodes"></datalist>
        </label>
        ${modeSegHtml()}
      </div>
      <div id="graph-types" class="graph-types" role="group" aria-label="${escHtml(t('tab.grafo.legend_label'))}"></div>
      <div class="graph-ring-wrap">
        <div class="graph-ring-card">
          <div id="graph-ring" class="graph-ring">${spinner()}</div>
          <p id="graph-ring-foot" class="graph-ring-foot" aria-live="polite"></p>
        </div>
        <aside id="entity-panel" class="graph-inspector"
               aria-label="${escHtml(t('tab.grafo.inspector_label'))}" hidden></aside>
      </div>
    </section>`;

  el.removeEventListener('click', handleDesktopClick);
  el.removeEventListener('click', handleRingClick);
  el.addEventListener('click', handleRingClick);
  // `change`: with a datalist the field fires `input` at every key.
  el.querySelector('#graph-goto').addEventListener('change', e => {
    const name = e.target.value.trim();
    if (!name) return;
    const nd = findNode(name);
    e.target.value = '';
    if (nd) recentre(nd.id, true);
  });

  try {
    if (!snapshotData) snapshotData = await api(`/v1/graph/snapshot?user_id=${encodeURIComponent(state.user)}`);
  } catch (e) {
    el.querySelector('#graph-ring').innerHTML = empty(t('tab.grafo.error', { msg: e.message }));
    return;
  }
  const nodes = snapshotData.nodes || [];
  populateGotoList(nodes);
  if (!nodes.length) { el.querySelector('#graph-ring').innerHTML = empty(t('tab.grafo.empty')); return; }
  if (!ringRoot || !nodes.some(nd => nd.id === ringRoot)) ringRoot = topEntity(nodes)?.id ?? null;
  renderTypes();
  renderRing();
}

function findNode(name) {
  const q = String(name).toLowerCase();
  const nodes = snapshotData?.nodes || [];
  return nodes.find(nd => String(nd.label).toLowerCase() === q) || nodes.find(nd => nd.id === name);
}

/** Type chips with counts (DESIGN.md §4): «Tutti» + one per type; pressed =
 *  the ring shows only that type around the centre. */
function renderTypes() {
  const el = root.querySelector('#graph-types');
  if (!el) return;
  const all = snapshotData?.nodes || [];
  const chip = (ty, label, count) => {
    const on = (activeTypeFilter || null) === ty;
    return `<button type="button" class="graph-chip${on ? ' active' : ''}" ${ty ? `data-action="type" data-type="${escHtml(ty)}"` : 'data-action="type-all"'} aria-pressed="${String(on)}">`
      + (ty ? `<span class="graph-dot" aria-hidden="true"></span>` : '')
      + `${escHtml(label)}<span class="graph-chip-n">${escHtml(num(count))}</span></button>`;
  };
  el.innerHTML = chip(null, t('tab.grafo.all_types'), all.length)
    + typeCounts(all).map(([ty, c]) => chip(ty, typeLabel(ty), c)).join('');
}

function renderRing() {
  const box = root.querySelector('#graph-ring');
  const foot = root.querySelector('#graph-ring-foot');
  if (!box) return;
  const byId = new Map((snapshotData?.nodes || []).map(nd => [nd.id, nd]));
  const centre = byId.get(ringRoot);
  if (!centre) { box.innerHTML = empty(t('tab.grafo.empty')); foot.textContent = ''; return; }
  const max = isMobile() ? 8 : 12;
  const { shown, total } = neighbours(snapshotData, ringRoot, { max, type: activeTypeFilter });
  const pts = ringPoints(shown.length, isMobile() ? 36 : 38);
  const linesHtml = pts.map(p => `<line x1="50" y1="50" x2="${escHtml(String(p.x))}" y2="${escHtml(String(p.y))}"/>`).join('');
  const ty = centre.type || 'Entity';
  box.innerHTML = `<svg class="graph-ring-lines" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">${linesHtml}</svg>`
    + `<button type="button" class="graph-ring-centre" data-type="${escHtml(ty)}" data-action="ring-open" data-name="${escHtml(centre.label)}">`
    +   `<span class="graph-dot" aria-hidden="true"></span>`
    +   `<span class="graph-ring-name">${escHtml(centre.label)}</span>`
    +   `<span class="graph-ring-meta">${escHtml(typeLabel(ty))} · ${escHtml(t('tab.grafo.mentions', { count: centre.count || 0, value: num(centre.count || 0) }))}</span>`
    + `</button>`
    + shown.map((x, i) => {
      const nty = x.node.type || 'Entity';
      return `<button type="button" class="graph-ring-node" data-type="${escHtml(nty)}" data-action="ring-go" data-id="${escHtml(x.node.id)}"`
        + ` style="left:${escHtml(String(pts[i].x))}%;top:${escHtml(String(pts[i].y))}%"`
        + ` title="${escHtml(typeLabel(nty))}"><span class="graph-dot" aria-hidden="true"></span><span class="graph-ring-label">${escHtml(x.node.label)}</span></button>`;
    }).join('');
  foot.textContent = total
    ? t('tab.grafo.ring_shown', { count: total, shown: num(shown.length), total: num(total) })
    : t(activeTypeFilter ? 'tab.grafo.ring_none_type' : 'tab.grafo.ring_none');
}

function recentre(id, openPanel) {
  ringRoot = id;
  renderRing();
  const nd = (snapshotData?.nodes || []).find(x => x.id === id);
  if (openPanel && nd) openEntityPanel(nd.label, isMobile());
}

async function handleRingClick(e) {
  const m = e.target.closest('[data-mode]');
  if (m) { if (m.dataset.mode === 'full') { mode = 'full'; await initDesktop(root); } return; }
  const go = e.target.closest('[data-action="ring-go"]');
  if (go) { recentre(go.dataset.id, true); return; }
  const open = e.target.closest('[data-action="ring-open"]');
  if (open) { openEntityPanel(open.dataset.name, isMobile()); return; }
  const all = e.target.closest('[data-action="type-all"]');
  if (all) { activeTypeFilter = null; renderTypes(); renderRing(); return; }
  const pill = e.target.closest('[data-action="type"]');
  if (pill) {
    activeTypeFilter = activeTypeFilter === pill.dataset.type ? null : pill.dataset.type;
    renderTypes(); renderRing(); return;
  }
  if (e.target.closest('[data-action="goto-memory"]')) { showTab('memorie'); return; }
  if (e.target.closest('[data-action="goto-doc"]'))    { showTab('wiki'); return; }
  const nav = e.target.closest('[data-action="nav-entity"]');
  if (nav) { const nd = findNode(nav.dataset.name); if (nd) recentre(nd.id, true); return; }
  if (e.target.closest('[data-action="close-panel"]')) { closeInspector(); return; }
}

// ─────────────────────────────────────────────────────────────────────────────
// DESKTOP — simulazione a forze D3
// ─────────────────────────────────────────────────────────────────────────────
async function initDesktop(el) {
  if (live) { live.destroy(); live = null; }
  mode = 'full';
  el.innerHTML = `
    <section class="graph" aria-label="${escHtml(t('tab.grafo.region'))}">
      <div class="graph-top graph-top--full">${modeSegHtml()}</div>
      <div class="graph-card">
        <header class="graph-head">
          <div class="graph-field">
            <span class="graph-glyph" aria-hidden="true">${icon('search', { size: 19 })}</span>
            <input id="graph-goto" class="graph-input" list="graph-nodes" type="search"
                   autocomplete="off" placeholder="${escHtml(t('tab.grafo.goto'))}"
                   aria-label="${escHtml(t('tab.grafo.goto_label'))}">
            <datalist id="graph-nodes"></datalist>
          </div>
          <div id="graph-legend" class="graph-legend" role="group"
               aria-label="${escHtml(t('tab.grafo.legend_label'))}"></div>
          <span id="graph-count" class="graph-count" aria-live="polite">—</span>
          <div class="graph-tools">
            <label class="graph-range" title="${escHtml(t('tab.grafo.min_title'))}">
              <span aria-hidden="true">≥</span>
              <input id="graph-min" type="range" min="1" max="15" value="1"
                     aria-label="${escHtml(t('tab.grafo.min_label'))}">
              <span id="graph-min-val" class="graph-range-val">1</span>
            </label>
            <button type="button" class="graph-btn" id="btn-color" aria-pressed="false"
                    title="${escHtml(t('tab.grafo.color_title'))}">${escHtml(t('tab.grafo.color_type'))}</button>
            <button type="button" class="graph-btn" id="btn-unfocus" hidden
                    title="${escHtml(t('tab.grafo.unfocus_title'))}">${icon('close', { size: 16 })}${escHtml(t('tab.grafo.unfocus'))}</button>
            <button type="button" class="graph-btn graph-btn--icon" id="btn-zoom-in"
                    title="${escHtml(t('tab.grafo.zoom_in'))}" aria-label="${escHtml(t('tab.grafo.zoom_in'))}">+</button>
            <button type="button" class="graph-btn graph-btn--icon" id="btn-zoom-out"
                    title="${escHtml(t('tab.grafo.zoom_out'))}" aria-label="${escHtml(t('tab.grafo.zoom_out'))}">−</button>
            <button type="button" class="graph-btn graph-btn--icon" id="btn-zoom-reset"
                    title="${escHtml(t('tab.grafo.zoom_reset'))}" aria-label="${escHtml(t('tab.grafo.zoom_reset'))}">⊙</button>
            <button type="button" class="graph-btn" id="btn-live" aria-pressed="false"
                    title="${escHtml(t('live.open_title'))}">${icon('bolt', { size: 16 })}${escHtml(t('live.open'))}</button>
            <button type="button" class="graph-btn graph-btn--icon" id="btn-refresh"
                    title="${escHtml(t('tab.grafo.reload'))}" aria-label="${escHtml(t('tab.grafo.reload'))}">${icon('refresh', { size: 17 })}</button>
            <button type="button" class="graph-btn" id="btn-rebuild"
                    title="${escHtml(t('tab.grafo.rebuild_title'))}">${icon('sync', { size: 16 })}${escHtml(t('tab.grafo.rebuild'))}</button>
          </div>
        </header>
        <div id="graph-container" class="graph-canvas">
          <svg id="graph-svg" class="graph-svg" role="img"
               aria-label="${escHtml(t('tab.grafo.canvas_label'))}"></svg>
          <div id="graph-blank" class="graph-blank" hidden>
            <div class="graph-blank-glyph" aria-hidden="true">${icon('hub', { size: 32 })}</div>
            <div id="graph-blank-msg">${escHtml(t('tab.grafo.empty'))}</div>
          </div>
          <div id="node-tooltip" class="graph-tip" role="status" hidden>
            <div id="tt-label" class="graph-tip-label"></div>
            <div id="tt-type"  class="graph-tip-meta"></div>
            <div id="tt-rels"  class="graph-tip-meta"></div>
          </div>
        </div>
      </div>
      <aside id="entity-panel" class="graph-inspector"
             aria-label="${escHtml(t('tab.grafo.inspector_label'))}" hidden></aside>
    </section>`;

  el.removeEventListener('click', handleRingClick);
  el.removeEventListener('click', handleDesktopClick);
  el.addEventListener('click', handleDesktopClick);
  live = LiveBrain.mount(el.querySelector('#graph-container'), { getGraph: liveGraphView });

  const mn = el.querySelector('#graph-min');
  mn.addEventListener('input', e => {
    minMentions = parseInt(e.target.value, 10) || 1;
    el.querySelector('#graph-min-val').textContent = num(minMentions);
    redrawWithFilter();
  });
  // `change` e non `input`: con un datalist il campo emette `input` a ogni
  // battuta, e riposizionare il grafo mentre si digita renderebbe la ricerca
  // inutilizzabile. `change` scatta alla scelta o all'uscita dal campo.
  el.querySelector('#graph-goto').addEventListener('change', e => {
    const name = e.target.value.trim();
    if (!name) return;
    setFocus(name);
    openEntityPanel(name, false);
    e.target.value = '';
  });

  await loadGraphDesktop(false);
}

// What the Live Brain View needs from the full graph: the drawn nodes (with their
// d3 positions), the snapshot, and the CURRENT zoom transform, read each frame.
function liveGraphView() {
  const svgEl = root?.querySelector('#graph-svg');
  if (!svgEl || !d3 || !lastNodes || !snapshotData) return null;
  const tr = d3.zoomTransform(svgEl);
  return { drawn: lastNodes, all: snapshotData.nodes || [], links: snapshotData.links || [],
    transform: { x: tr.x, y: tr.y, k: tr.k }, radius: radiusOf };
}

// entra nella ego-view centrata su un'entità
function setFocus(name) {
  focusEntity = name;
  const b = root && root.querySelector('#btn-unfocus');
  if (b) b.hidden = false;
  redrawWithFilter();
}
function clearFocus() {
  focusEntity = null;
  const b = root && root.querySelector('#btn-unfocus');
  if (b) b.hidden = true;
  redrawWithFilter();
}

// ridisegna lo snapshot corrente rispettando i filtri attivi, senza rete
function redrawWithFilter() {
  const svgEl = root.querySelector('#graph-svg');
  if (!svgEl || !snapshotData) return;
  const svg = d3.select(svgEl);
  svg.selectAll('*').remove();
  const { nodes, links } = applyFilters(snapshotData.nodes || [], snapshotData.links || []);
  updateStats(nodes.length, links.length);
  const saved = loadPositions(currentGraphKey);
  if (nodes.length) {
    showBlank(false);
    drawGraph(svg, nodes, links, saved);
  } else {
    // Vuoto per i filtri ≠ vuoto perché il grafo non esiste: sono due situazioni
    // diverse e chi guarda deve poterle distinguere — nella prima basta togliere
    // un filtro, nella seconda serve un ingest.
    showBlank(true, t('tab.grafo.empty_filtered'));
  }
  drawLegend(snapshotData.nodes || []);
}

// somma dei filtri focus (ego) + tipo + menzioni minime. Un nodo sopravvive solo
// se passa ogni filtro attivo; un link solo se sopravvivono entrambi gli estremi.
function applyFilters(nodes, links) {
  let keep = new Set(nodes.map(nd => nd.id));
  if (focusEntity) keep = egoSet(focusEntity, links, FOCUS_HOPS);
  if (activeTypeFilter) {
    const tset = new Set(nodes.filter(nd => keep.has(nd.id) && (nd.type || 'Entity') === activeTypeFilter).map(nd => nd.id));
    // tira dentro i vicini diretti, così un tipo filtrato mostra ancora il suo contesto
    links.forEach(l => { const s = lid(l.source), tg = lid(l.target);
      if (tset.has(s)) tset.add(tg); if (tset.has(tg)) tset.add(s); });
    keep = new Set([...keep].filter(id => tset.has(id)));
  }
  if (minMentions > 1) {
    keep = new Set(nodes.filter(nd => keep.has(nd.id) &&
      ((nd.count || 0) >= minMentions || nd.id === focusEntity)).map(nd => nd.id));
  }
  const fnodes = nodes.filter(nd => keep.has(nd.id));
  const flinks = links.filter(l => keep.has(lid(l.source)) && keep.has(lid(l.target)));
  return { nodes: fnodes, links: flinks };
}

// riempie l'autocompletamento di «Vai a entità…» dallo snapshot corrente
function populateGotoList(nodes) {
  const dl = root.querySelector('#graph-nodes');
  if (!dl) return;
  // 400 su 1.671: un datalist con tutto dentro è una lista che nessuno scorre,
  // e i nodi ordinati per menzioni sono quelli che si cercano davvero.
  dl.innerHTML = [...nodes].sort((a, b) => (b.count || 0) - (a.count || 0)).slice(0, 400)
    .map(nd => `<option value="${escHtml(nd.label)}">`).join('');
}

function handleDesktopClick(e) {
  const m = e.target.closest('[data-mode]');
  if (m) { if (m.dataset.mode === 'ring') initRing(root); return; }
  if (e.target.closest('#btn-zoom-in'))    { graphZoom(1.3); return; }
  if (e.target.closest('#btn-zoom-out'))   { graphZoom(0.77); return; }
  if (e.target.closest('#btn-zoom-reset')) { fitView(true); return; }
  if (e.target.closest('#btn-live')) {
    live?.toggle();
    root.querySelector('#btn-live')?.setAttribute('aria-pressed', String(!!live?.isOpen));
    return;
  }
  if (e.target.closest('#btn-refresh'))    { loadGraphDesktop(true); return; }
  if (e.target.closest('#btn-rebuild'))    { recomputeGraph(); return; }
  if (e.target.closest('#btn-unfocus'))    { clearFocus(); return; }
  if (e.target.closest('#btn-color')) {
    colorMode = colorMode === 'type' ? 'community' : 'type';
    const b = root.querySelector('#btn-color');
    if (b) {
      b.textContent = t(colorMode === 'community' ? 'tab.grafo.color_community' : 'tab.grafo.color_type');
      b.setAttribute('aria-pressed', String(colorMode === 'community'));
    }
    redrawWithFilter();
    return;
  }
  if (e.target.closest('[data-action="close-panel"]')) { closeInspector(); return; }
  // la legenda è anche il filtro per tipo: è il solo percorso da tastiera che il
  // canvas non può offrire (vedi la nota sull'accessibilità in fondo al file)
  const all = e.target.closest('[data-action="type-all"]');
  if (all) { activeTypeFilter = null; redrawWithFilter(); return; }
  const pill = e.target.closest('[data-action="type"]');
  if (pill) {
    const ty = pill.dataset.type;
    activeTypeFilter = activeTypeFilter === ty ? null : ty;
    redrawWithFilter();
    return;
  }
  if (e.target.closest('[data-action="goto-memory"]')) { showTab('memorie'); return; }
  if (e.target.closest('[data-action="goto-doc"]'))    { showTab('wiki'); return; }
  const navBtn = e.target.closest('[data-action="nav-entity"]');
  if (navBtn) { setFocus(navBtn.dataset.name); openEntityPanel(navBtn.dataset.name, false); return; }
}

async function recomputeGraph() {
  if (currentGraphKey) localStorage.removeItem(currentGraphKey);
  try {
    await api(`/v1/graph/rebuild?user_id=${encodeURIComponent(state.user)}`, { method: 'POST' });
  } catch { /* la rigenerazione è un di più: se fallisce si ricarica comunque */ }
  await loadGraphDesktop(true);
}

function showBlank(on, msg) {
  const blank = root.querySelector('#graph-blank');
  if (!blank) return;
  blank.hidden = !on;
  if (on && msg) blank.querySelector('#graph-blank-msg').textContent = msg;
}

async function loadGraphDesktop(forceLayout) {
  const svgEl = root.querySelector('#graph-svg');
  if (!svgEl) return;
  await loadD3();
  const svg = d3.select(svgEl);
  svg.selectAll('*').remove();
  showBlank(false);

  try {
    const url = `/v1/graph/snapshot?user_id=${encodeURIComponent(state.user)}${forceLayout ? '&refresh=true' : ''}`;
    const data = await api(url);
    snapshotData = data;
    populateGotoList(data.nodes || []);
    const { nodes, links } = applyFilters(data.nodes || [], data.links || []);

    drawLegend(data.nodes || []);
    if (!nodes.length) {
      showBlank(true, t('tab.grafo.empty'));
      updateStats(0, 0);
      return;
    }

    currentGraphKey = posKey(state.user, data.hash || 'nohash');
    const saved = forceLayout ? {} : loadPositions(currentGraphKey);

    updateStats(nodes.length, links.length, data.generated_at);
    drawGraph(svg, nodes, links, saved);
  } catch (e) {
    showBlank(true, t('tab.grafo.error', { msg: e.message }));
  }
}

function updateStats(nodes, links, generatedAt) {
  const el = root.querySelector('#graph-count');
  if (!el) return;
  el.textContent = t('tab.grafo.count', { nodes: num(nodes), links: num(links) });
  // `generated_at` esiste davvero nello snapshot: metterlo nel `title` è un dato
  // vero a costo zero, e dice se si sta guardando un grafo di ieri.
  if (generatedAt) el.title = fmtDate(generatedAt);
}

function drawGraph(svg, nodes, links, saved) {
  const el = root.querySelector('#graph-container');
  const W = el.clientWidth, H = el.clientHeight;
  saved = saved || {};
  const haveAll = nodes.length > 0 && nodes.every(nd => saved[nd.id]);
  const fresh = Object.keys(saved).length === 0;
  // Blocca sulla posizione salvata i nodi già noti, così SOLO quelli davvero
  // nuovi vengono simulati: un cambiamento del grafo (una nota, un'entità in
  // più) non rimescola tutto il disegno, incastra il nuovo arrivato.
  nodes.forEach(nd => {
    if (saved[nd.id]) { nd.x = nd.fx = saved[nd.id][0]; nd.y = nd.fy = saved[nd.id][1]; }
  });

  // il raggio codifica le menzioni totali (count) — stabile e significativo, non
  // il grado dentro il sottoinsieme filtrato del momento
  const radius = dd => Math.max(6, Math.min(6 + Math.sqrt(dd.count || 1) * 3.4, 30));

  const zoom = d3.zoom().scaleExtent([0.1, 4]).on('zoom', ev => {
    g.attr('transform', ev.transform);
    g.classed('graph-zoomed', ev.transform.k >= GL.LABEL_ZOOM);
  });
  graphZoomBehavior = zoom;
  svg.call(zoom);

  const g = svg.append('g');
  const defs = svg.append('defs');
  const filter = defs.append('filter').attr('id', 'glow');
  filter.append('feGaussianBlur').attr('stdDeviation', '3').attr('result', 'blur');
  const feMerge = filter.append('feMerge');
  feMerge.append('feMergeNode').attr('in', 'blur');
  feMerge.append('feMergeNode').attr('in', 'SourceGraphic');

  const fp = GL.forceParams(nodes.length);
  const sim = d3.forceSimulation(nodes)
    .force('link', d3.forceLink(links).id(dd => dd.id).distance(dd => fp.distance - Math.min((dd.weight || 1) * 8, 45)).strength(0.6))
    .force('charge', d3.forceManyBody().strength(fp.charge))
    .force('center', d3.forceCenter(W / 2, H / 2))
    .force('collision', d3.forceCollide(dd => radius(dd) + fp.collide))
    .force('x', d3.forceX(W / 2).strength(0.05))
    .force('y', d3.forceY(H / 2).strength(0.05))
    .alphaDecay(0.035);

  // L'opacità del link codifica la freschezza: weight (decaduto) / weight_raw.
  const linkFresh = dd => {
    const raw = dd.weight_raw || dd.weight || 1;
    return Math.max(0.12, Math.min(0.6, 0.12 + 0.5 * ((dd.weight || 1) / raw)));
  };
  const link = g.append('g').selectAll('line')
    .data(links).join('line')
    .attr('class', 'graph-link')
    .attr('stroke-opacity', linkFresh);

  // Le etichette dei link esistono ma restano nascoste finché non si passa sopra
  // un nodo: 2.555 etichette insieme sono un muro grigio, non informazione.
  const linkLabel = g.append('g').selectAll('text')
    .data(links).join('text')
    .attr('class', 'graph-link-label')
    .text(dd => dd.label || '')
    .attr('text-anchor', 'middle')
    .style('display', 'none');

  // Label visibility: which nodes' labels are always shown
  const always = GL.labelIds(nodes, links);

  // adiacenza per l'evidenziazione dei vicini al passaggio del mouse
  const neighbors = {};
  links.forEach(l => { const s = lid(l.source), tg = lid(l.target);
    (neighbors[s] = neighbors[s] || new Set()).add(tg);
    (neighbors[tg] = neighbors[tg] || new Set()).add(s); });

  const node = g.append('g').selectAll('g')
    .data(nodes).join('g')
    .attr('class', 'graph-node')
    // Il colore non si calcola più qui: si dichiara di che TIPO è il nodo, e la
    // tinta arriva dal foglio di stile. In modalità comunità l'attributo del
    // tipo resta (serve al tooltip) ma `data-com` vince, perché in
    // components.css le sue regole vengono dopo.
    .attr('data-type', dd => dd.type || 'Entity')
    .attr('data-com', dd => colorMode === 'community' ? communitySlot(dd.community) : null)
    .call(d3.drag()
      .on('start', (ev, dd) => { if (!ev.active) sim.alphaTarget(0.3).restart(); dd.fx = dd.x; dd.fy = dd.y; })
      .on('drag',  (ev, dd) => { dd.fx = ev.x; dd.fy = ev.y; })
      .on('end',   (ev, dd) => { if (!ev.active) sim.alphaTarget(0); dd.fx = null; dd.fy = null; savePositions(nodes); }));

  node.append('circle')
    .attr('r', radius)
    .attr('filter', 'url(#glow)');

  node.append('text')
    .attr('dy', dd => radius(dd) + 12)
    .attr('text-anchor', 'middle')
    .attr('class', dd => !always.has(dd.id) ? 'graph-label-minor' : '')
    .text(dd => dd.label.length > 16 ? dd.label.substring(0, 14) + '…' : dd.label);

  const tooltip = root.querySelector('#node-tooltip');
  const canvas = root.querySelector('#graph-container');

  function placeTip(ev) {
    if (!tooltip || !canvas) return;
    // Il tooltip è in posizione assoluta DENTRO il canvas, quindi va posizionato
    // in coordinate del canvas. Prima usava clientX/clientY, cioè coordinate di
    // viewport: con la sidebar da 258px e la topbar, appariva spostato di quella
    // quantità rispetto al puntatore. Si vedeva ed era un difetto vero.
    const r = canvas.getBoundingClientRect();
    tooltip.style.left = (ev.clientX - r.left + 12) + 'px';
    tooltip.style.top  = (ev.clientY - r.top - 10) + 'px';
  }

  node
    .on('mouseover', (ev, dd) => {
      // faro: spegne tutto tranne dd e i suoi vicini diretti
      const nb = neighbors[dd.id] || new Set();
      node.style('opacity', o => (o.id === dd.id || nb.has(o.id)) ? 1 : 0.12)
        .classed('graph-label-on', o => o.id === dd.id || nb.has(o.id));
      link.style('opacity', l => (lid(l.source) === dd.id || lid(l.target) === dd.id) ? 0.9 : 0.04);
      linkLabel.style('display', l => (lid(l.source) === dd.id || lid(l.target) === dd.id) ? '' : 'none');
      if (!tooltip) return;
      root.querySelector('#tt-label').textContent = dd.label;
      root.querySelector('#tt-type').textContent =
        `${typeLabel(dd.type)} · ${t('tab.grafo.mentions', { count: dd.count || 0, value: num(dd.count || 0) })}`;
      root.querySelector('#tt-rels').textContent =
        t('tab.grafo.connections', { count: nb.size, value: num(nb.size) });
      tooltip.hidden = false;
      placeTip(ev);
    })
    .on('mousemove', placeTip)
    .on('mouseout', () => {
      node.style('opacity', 1).classed('graph-label-on', false);
      link.style('opacity', null).attr('stroke-opacity', linkFresh);
      linkLabel.style('display', 'none');
      if (tooltip) tooltip.hidden = true;
    })
    .on('click', (ev, dd) => { ev.stopPropagation(); setFocus(dd.id); openEntityPanel(dd.label, false); });

  function ticked() {
    link
      .attr('x1', dd => dd.source.x).attr('y1', dd => dd.source.y)
      .attr('x2', dd => dd.target.x).attr('y2', dd => dd.target.y);
    linkLabel
      .attr('x', dd => (dd.source.x + dd.target.x) / 2)
      .attr('y', dd => (dd.source.y + dd.target.y) / 2);
    node.attr('transform', dd => `translate(${dd.x},${dd.y})`);
  }

  // Store for fitView
  lastNodes = nodes;
  radiusOf = radius;

  if (haveAll) {
    // tutte le posizioni sono salvate: niente da simulare, si disegna e basta
    sim.alpha(0).stop();
    ticked();
    return;
  }

  if (reducedMotion()) {
    // `prefers-reduced-motion` e una simulazione a forze: NON è un'animazione
    // CSS, quindi il blocco in tokens.css non la tocca. Ma è esattamente ciò
    // che quella preferenza chiede di non vedere — il grafo che si agita da solo
    // per qualche secondo all'apertura.
    //
    // La scelta è farla girare a porte chiuse invece di spegnerla: la
    // simulazione È l'algoritmo di layout, non un effetto. Fermarla darebbe un
    // grafo tutto ammucchiato al centro, cioè un'interfaccia rotta al posto di
    // un'interfaccia ferma. Con `tick()` sincrono si arriva allo stesso disegno
    // e si dipinge una volta sola.
    //
    // 300 iterazioni: con alphaDecay 0.035 l'alpha scende da 1 a ~0.001 in ~260
    // tick, che è dove la simulazione si sarebbe fermata da sé.
    for (let i = 0; i < 300; i++) sim.tick();
    sim.stop();
    ticked();
    savePositions(nodes);
    if (fresh) fitView(false);
    return;
  }

  if (fresh) {
    // Run synchronously for 120 ticks so the user does not stare at off-centre layout
    for (let i = 0; i < 120; i++) sim.tick();
    ticked();
    fitView(false);
  }

  sim.on('tick', ticked);
  sim.on('end', () => { savePositions(nodes); if (fresh) fitView(true); });
}

// ── legenda: pill con pallino, e insieme il filtro per tipo ──────────────────
function drawLegend(nodes) {
  const leg = root.querySelector('#graph-legend');
  if (!leg) return;

  if (colorMode === 'community') {
    // Le comunità non hanno un nome: il backend le numera e basta. Si mostrano
    // le più grandi, che sono le uniche riconoscibili a colpo d'occhio sul
    // canvas; le altre 469 non entrerebbero comunque in una testata.
    const sizes = {};
    nodes.forEach(nd => { const c = communitySlot(nd.community); sizes[c] = (sizes[c] || 0) + 1; });
    const top = Object.entries(sizes).sort((a, b) => b[1] - a[1]).slice(0, 8);
    // In modalità comunità la legenda non elenca più i tipi, quindi un filtro
    // per tipo lasciato attivo diventerebbe irraggiungibile: si vedrebbe un
    // grafo mutilato senza alcun comando per rimetterlo a posto. Il pulsante di
    // sblocco compare solo quando serve davvero.
    leg.innerHTML = (activeTypeFilter ? `
      <button type="button" class="graph-pill" data-action="type-all"
              title="${escHtml(t('tab.grafo.legend_all_title'))}">✕ ${escHtml(t('tab.grafo.legend_all'))}</button>` : '') +
      top.map(([c, sz]) => `
      <span class="graph-pill" data-com="${escHtml(c)}">
        <span class="graph-dot" aria-hidden="true"></span>
        ${escHtml(t('tab.grafo.community_group', { id: num(+c), count: num(sz) }))}
      </span>`).join('');
    return;
  }

  const counts = {};
  nodes.forEach(nd => { const ty = nd.type || 'Entity'; counts[ty] = (counts[ty] || 0) + 1; });
  const types = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  leg.innerHTML = `
    <button type="button" class="graph-pill" data-action="type-all"
            aria-pressed="${activeTypeFilter ? 'false' : 'true'}" title="${escHtml(t('tab.grafo.legend_all_title'))}">
      ${escHtml(t('tab.grafo.legend_all'))}
    </button>` + types.map(([ty, c]) => `
    <button type="button" class="graph-pill" data-action="type" data-type="${escHtml(ty)}"
            aria-pressed="${activeTypeFilter === ty}">
      <span class="graph-dot" aria-hidden="true"></span>
      ${escHtml(typeLabel(ty))}
      <span class="graph-pill-n">${escHtml(num(c))}</span>
    </button>`).join('');
}

function graphZoom(factor) {
  if (!d3 || !graphZoomBehavior) return;
  const svg = d3.select(root.querySelector('#graph-svg'));
  // Lo zoom a scatti è l'unica animazione della sezione, e va spenta come le
  // altre: durata 0 dà lo stesso risultato, subito.
  svg.transition().duration(reducedMotion() ? 0 : 300).call(graphZoomBehavior.scaleBy, factor);
}

// Zoom-to-fit with a margin: automatic on a freshly computed layout, on request
// (⊙) otherwise — a layout restored from localStorage keeps the user's view.
function fitView(animate) {
  if (!d3 || !graphZoomBehavior || !lastNodes || !radiusOf) return;
  const container = root.querySelector('#graph-container');
  if (!container) return;
  const W = container.clientWidth, H = container.clientHeight;
  const b = GL.bounds(lastNodes.map(nd => ({ x: nd.x, y: nd.y, r: radiusOf(nd) })), 24);
  const f = GL.fitTransform(b, W, H);
  const svg = d3.select(root.querySelector('#graph-svg'));
  const duration = animate && !reducedMotion() ? 500 : 0;
  svg.transition().duration(duration)
    .call(graphZoomBehavior.transform, d3.zoomIdentity.translate(f.x, f.y).scale(f.k));
}

// ── inspector ────────────────────────────────────────────────────────────────
function closeInspector() {
  const panel = root && root.querySelector('#entity-panel');
  if (panel) panel.hidden = true;
  const section = root && root.querySelector('.graph');
  if (section) section.classList.remove('graph--open');
}

function insHead(name, backOnMobile) {
  // Su mobile l'inspector copre l'elenco, quindi il comando è «indietro»; su
  // desktop sta accanto al canvas e il comando è «chiudi». Stessa azione, due
  // parole diverse, perché descrivono due gesti diversi.
  const label = backOnMobile ? t('tab.grafo.back') : t('tab.grafo.close');
  return `
    <div class="graph-ins-head">
      <h2 class="graph-ins-name">${escHtml(name)}</h2>
      <button type="button" class="graph-ins-close" data-action="close-panel"
              title="${escHtml(label)}" aria-label="${escHtml(label)}">${icon(backOnMobile ? 'arrow_back' : 'close', { size: 18 })}</button>
    </div>`;
}

async function openEntityPanel(name, onMobile) {
  const panel = root.querySelector('#entity-panel');
  if (!panel) return;
  panel.hidden = false;
  const section = root.querySelector('.graph');
  if (section) section.classList.add('graph--open');
  panel.innerHTML = insHead(name, onMobile) + spinner();

  try {
    const dd = await api(`/v1/graph/entity/${encodeURIComponent(name)}?user_id=${encodeURIComponent(state.user)}`);
    if (!dd.entity) { panel.innerHTML = insHead(name, onMobile) + empty(t('tab.grafo.not_found')); return; }

    const ty = dd.entity.type || 'Entity';
    let html = insHead(dd.entity.name || name, onMobile) + `
      <div class="graph-ins-meta" data-type="${escHtml(ty)}">
        <span class="graph-ins-type">${escHtml(typeLabel(ty))}</span>
        <span class="graph-ins-count">${escHtml(t('tab.grafo.mentions',
          { count: dd.entity.mentions || 0, value: num(dd.entity.mentions || 0) }))}</span>
      </div>`;

    const neighbours = dd.neighbors || [];
    if (neighbours.length) {
      html += `<div class="graph-block-label">${escHtml(t('tab.grafo.relations'))}</div>` +
        neighbours.map(nb => `
          <button type="button" class="graph-rel" data-action="nav-entity"
                  data-type="${escHtml(nb.type || 'Entity')}" data-name="${escHtml(nb.name)}"
                  title="${escHtml(typeLabel(nb.type))}">
            <span class="graph-rel-kind">${escHtml(nb.relation || '')}</span>
            <span class="graph-rel-name">${escHtml(nb.name)}</span>
            <span class="graph-rel-w" title="${escHtml(t('tab.grafo.weight', { value: num(nb.weight || 0) }))}">${escHtml(num(nb.weight || 0))}</span>
          </button>`).join('');
    }

    // `memories` è il nome attuale del campo; `matches` è quello che l'endpoint
    // restituiva prima e che ancora compare quando l'entità non ha memorie ma ha
    // omonimi. Si accettano entrambi perché costa una riga e la risposta reale
    // varia a seconda del ramo che l'API prende.
    const mems = dd.memories || dd.matches || [];
    if (mems.length) {
      html += `<div class="graph-block-label">${escHtml(t('tab.grafo.memories'))}</div>` +
        mems.map(m => `
          <button type="button" class="graph-mem" data-action="goto-memory"
                  data-id="${escHtml(m.id || '')}" title="${escHtml(t('tab.grafo.open_memory'))}">
            ${escHtml((m.text || m.name || '').slice(0, 180))}
          </button>`).join('');
    }

    if (!neighbours.length && !mems.length) html += empty(t('tab.grafo.no_detail'));
    panel.innerHTML = html;
    renderRelatedInto(panel, dd.entity.name || name);
  } catch (e) {
    panel.innerHTML = insHead(name, onMobile) + empty(t('tab.grafo.error', { msg: String(e.message || e) }));
  }
}

// ── /v1/graph/related → «documenti collegati» ed «entità correlate» ──────────
async function renderRelatedInto(container, name) {
  const holder = document.createElement('div');
  holder.dataset.relatedFor = name;
  container.appendChild(holder);
  try {
    // `user_id` NON è opzionale: senza, la rotta risponde 422 e questo blocco
    // non è mai comparso in produzione (vedi la nota in testa al file).
    const r = await api(`/v1/graph/related/${encodeURIComponent(name)}` +
      `?limit=15&user_id=${encodeURIComponent(state.user)}`);
    const ents = r.related_entities || [];
    const docs = r.related_documents || [];
    if (!ents.length && !docs.length) return;
    let h = '';
    if (docs.length) {
      h += `<div class="graph-block-label">${escHtml(t('tab.grafo.documents'))}</div>` +
        docs.map(dc => `
          <button type="button" class="graph-doc" data-action="goto-doc"
                  data-type="Document" data-doc-id="${escHtml(dc.doc_id || '')}"
                  title="${escHtml(dc.hpath || t('tab.grafo.open_doc'))}">
            <span class="graph-doc-glyph" aria-hidden="true">${icon('description', { size: 16 })}</span>
            <span class="graph-doc-name">${escHtml(dc.name)}</span>
            <span class="graph-doc-w" title="${escHtml(t('tab.grafo.weight', { value: num(dc.weight || 0) }))}">${escHtml(num(dc.weight || 0))}</span>
          </button>`).join('');
    }
    if (ents.length) {
      h += `<div class="graph-block-label">${escHtml(t('tab.grafo.related'))}</div>` +
        ents.map(en => `
          <button type="button" class="graph-rel" data-action="nav-entity"
                  data-type="${escHtml(en.type || 'Entity')}" data-name="${escHtml(en.name)}">
            <span class="graph-rel-kind">${escHtml(en.relation || '')}</span>
            <span class="graph-rel-name">${escHtml(en.name)}</span>
            <span class="graph-rel-w" title="${escHtml(t('tab.grafo.weight', { value: num(en.weight || 0) }))}">${escHtml(num(en.weight || 0))}</span>
          </button>`).join('');
    }
    holder.innerHTML = h;
  } catch { /* i correlati sono un di più: se mancano, il pannello resta valido */ }
}

/* ACCESSIBILITÀ DA TASTIERA — cosa è raggiungibile e cosa no
 * ----------------------------------------------------------
 * Raggiungibile: il campo «Vai a entità…» (con l'autocompletamento, che è il
 * modo per arrivare a QUALUNQUE nodo senza mouse), le pill della legenda — che
 * sono bottoni proprio per questo, e hanno preso il posto del `<select>` dei
 * tipi — lo slider delle menzioni, i comandi di zoom, e ogni riga
 * dell'inspector, che è un `<button>` e non un `<div>` cliccabile. Il contorno
 * di focus arriva da `base.css` (`:focus-visible`, 2px `--cyan`).
 *
 * NON raggiungibile, e va detto invece di fingere: **i nodi sul canvas**. Non
 * sono focusabili e non lo sono diventati. Metterli in sequenza di tabulazione
 * significherebbe 1.671 fermate prima di uscire dalla sezione — una trappola,
 * non un miglioramento. Il percorso equivalente esiste ed è il campo «Vai a
 * entità…»: scegliere un nome apre lo stesso inspector e centra la stessa
 * ego-view del clic sul nodo.
 *
 * Resta senza equivalente da tastiera **il trascinamento di un nodo**, cioè
 * spostare a mano un nodo e salvarne la posizione. È l'unica funzione della
 * sezione che richiede il mouse. Non è stata inventata una scorciatoia perché
 * non c'era modo di provarla.
 */
