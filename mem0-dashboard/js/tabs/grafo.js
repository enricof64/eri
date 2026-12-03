// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Graph section — the semantic knowledge graph.
 *
 * README.md §"Grafo" (canvas + 300px inspector, pill legend, mono count),
 * UI refactor plan §2.1, §2.3 (classes instead of inline), §3.3-3.4
 * (restyling and i18n in the same `innerHTML`), §7.
 *
 * The spec explicitly says the canvas «resta quello già implementato,
 * da ristilare con i token, non da riscrivere»: the D3 force simulation, the
 * ego-view, position saving and filters are the same as before. What
 * changes is where the colors live and what language the words are in.
 *
 * THE COLOR DEBT, which was the real reason for this section
 * ----------------------------------------------------------
 * There were 30 hardcoded hex values, the worst file in the project and three quarters of the
 * remaining debt. Now there are zero: the type → hue mapping and the community
 * wheel live in `css/components.css` («Grafo» block), which explains at
 * length *why* that one and not another. Only the two attributes that
 * drive it remain here, `data-type` and `data-com`, which are data and not colors.
 *
 * Note from the delivery, worth repeating: `fill` and `stroke` as SVG attributes
 * are not "inline style" in the sense of §2.3 — they are presentation attributes
 * — but a color written there cannot be redefined by any theme. Same rule, so
 * no `.attr('fill', …)` computed in JS: the circles take their color from a
 * class and from `--tone`.
 *
 * THREE THINGS FOUND BY LOOKING AT THE REAL DATA, not the code
 * ------------------------------------------------------------
 * Real snapshot (`/v1/graph/snapshot?user_id=alice`): 1,671 nodes, 2,555 links.
 *
 * 1. LIVE AND SILENT FAULT. `renderRelatedInto` called
 *    `/v1/graph/related/<name>?limit=15` without `user_id`. The endpoint answers
 *    **422** (`{"detail":"parametro 'user_id' mancante"}`), the `catch {}` swallowed it,
 *    and the two blocks «DOCUMENTI COLLEGATI» and «ENTITÀ CORRELATE»
 *    never appeared — on no entity, for no user. Verified with
 *    curl both ways: without `user_id` 422, with `user_id` a full response. The
 *    parameter is there now.
 * 2. `Project` was NOT in the color map. It is the third type by count
 *    (231 nodes out of 1,671) and all of it ended up in the grey of the default branch, together
 *    with the truly unknown types. Now it has its own color, `--accent`, which is the one
 *    the spec assigns it.
 * 3. `Event` and `Organization` had the SAME hex (`#fb923c`): 8 keys
 *    for 7 hues. The "distinct" palette was not.
 *
 * WHAT IS NOT THERE, and it is not an oversight
 * ---------------------------------------------
 * · No count of «linked memories» beyond those the API returns:
 *   `/v1/graph/entity/<name>` gives at most 5 memories (server-side limit), and
 *   showing their number as if it were the total would be an invented figure.
 * · Communities have no name: the backend just numbers them (477 groups).
 *   The legend shows «Gruppo N · dimensione», which is all that exists.
 */
import { api } from '../api.js';
import { escHtml, spinner, empty, icon } from '../ui.js';
import { topEntity, typeCounts, neighbours, ringPoints } from './graph-ring.js';
import * as GL from './graph-layout.js';
import { state, showTab } from '../app.js';
import * as G3 from './graph3d.js';
import * as M3 from './graph3d-model.js';           // SPEC 808: the 3D view (2D stays the default and the fallback)
import * as LiveBrain from './live-brain.js';   // SPEC §221: the Live Brain View overlay
import { t, n as num, d as fmtDate } from '../i18n.js';

// ── view state ────────────────────────────────────────────────────────────────
let activeTypeFilter = null;   // null = all types
let focusEntity = null;        // radice della ego-view (null = grafo intero)
const FOCUS_HOPS = 2;          // neighborhood radius when there is a focus
let minMentions = 1;           // importance threshold (node.count)
let colorMode = 'type';        // 'type' | 'community'

// Twelve hues on the wheel, against 477 communities: the hue repeats ~40 times and
// only distinguishes locally — which is the only service that can be rendered at that
// ratio. The number lives here and in `css/components.css`, where the
// twelve `[data-com="…"]` rules are: changing just one would leave the groups at the
// tail without color.
const COMMUNITY_SLOTS = 12;
const communitySlot = c => ((Math.trunc(c || 0) % COMMUNITY_SLOTS) + COMMUNITY_SLOTS) % COMMUNITY_SLOTS;

/* The type labels arrive from the backend already in English (`Person`,
 * `Organization`, …). The key is built from the value and the value itself
 * serves as fallback: a new type invented by the LLM extractor appears with its
 * English name instead of a raw key on screen. */
const typeLabel = ty => t(`tab.grafo.type.${ty || 'Entity'}`, null, ty || 'Entity');

/* Whoever asked not to see animations. Read at every draw and not once
 * only: the preference changes while the operating system is running, and the graph
 * redraws at every filter. */
const reducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

// Links have source/target as strings before the simulation and as
// references to the node after D3 has mutated them.
function lid(x) { return (x && typeof x === 'object') ? x.id : x; }

// Breadth-first ego network: root + everything within `hops` steps.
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
let snapshotData = null;   // cached snapshot, shared between the two views
let graphZoomBehavior = null;
let d3 = null;             // libreria D3 caricata pigramente
let lastNodes = null;      // nodes from last drawGraph call, for fitView
let radiusOf = null;       // radius function from drawGraph, for fitView
let sim2d = null;          // the running 2D simulation: stopped while the 3D view is on (a stale 'end' used to fit a hidden SVG)
let live = null;           // Live Brain View layer over the full graph (null elsewhere)

// ── D3 loader ─────────────────────────────────────────────────────────────────
async function loadD3() {
  if (d3) return d3;
  // d3@7.8.5, non-ESM: loaded as a <script> and exposed on window.d3, so
  // this stays a tag injector and not an import. The src has been local since
  // 29/07: it was cdnjs, i.e. a network dependency just to open the graph and a
  // request to Cloudflare on every open (vendor/README.md). The CSP in
  // nginx.conf would now reject an external src anyway.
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

// ── module entry points ───────────────────────────────────────────────────────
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
  G3.unmount();            // leaving the full graph for the ring: no render loop, no WebGL context left behind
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
            <span class="graph-viewseg" role="group" aria-label="${escHtml(t('tab.grafo.g3.view_label'))}" title="${escHtml(t('tab.grafo.g3.toggle_title'))}">
              <button type="button" class="graph-btn" id="btn-2d" data-gview="2d" aria-pressed="true">${escHtml(t('tab.grafo.g3.view_2d'))}</button>
              <button type="button" class="graph-btn" id="btn-3d" data-gview="3d" aria-pressed="false"
                      title="${escHtml(t('tab.grafo.g3.toggle_title'))}">${escHtml(t('tab.grafo.g3.toggle'))}</button>
            </span>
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
        <p id="graph-3d-note" class="graph-3d-note" role="status" hidden></p>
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
  live = LiveBrain.mount(el.querySelector('#graph-container'), { getGraph: liveGraphView, glow: (items, reduced) => G3.glow(items, reduced) });

  const mn = el.querySelector('#graph-min');
  mn.addEventListener('input', e => {
    minMentions = parseInt(e.target.value, 10) || 1;
    el.querySelector('#graph-min-val').textContent = num(minMentions);
    redrawWithFilter();
  });
  // `change` and not `input`: with a datalist the field emits `input` on every
  // keystroke, and repositioning the graph while typing would make the search
  // unusable. `change` fires on selection or on leaving the field.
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
  if (G3.isMounted()) return G3.liveView();           // the 3D scene: same layer, its own projector (SPEC 221.9)
  const svgEl = root?.querySelector('#graph-svg');
  if (!svgEl || !d3 || !lastNodes || !snapshotData) return null;
  const tr = d3.zoomTransform(svgEl);
  return { drawn: lastNodes, all: snapshotData.nodes || [], links: snapshotData.links || [],
    transform: { x: tr.x, y: tr.y, k: tr.k }, radius: radiusOf };
}

// enters the ego-view centered on an entity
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

// redraws the current snapshot honoring the active filters, without network
function redrawWithFilter() {
  const svgEl = root.querySelector('#graph-svg');
  if (!svgEl || !hasSnapshot()) return;
  if (G3.isMounted()) { G3.refresh(); return; }       // the 3D view applies its own filters to the same snapshot
  const svg = d3.select(svgEl);
  svg.selectAll('*').remove();
  const { nodes, links } = applyFilters(snapshotData.nodes || [], snapshotData.links || []);
  updateStats(nodes.length, links.length);
  const saved = loadPositions(currentGraphKey);
  if (nodes.length) {
    showBlank(false);
    drawGraph(svg, nodes, links, saved);
  } else {
    // Empty because of filters ≠ empty because the graph doesn't exist: they are two
    // different situations and whoever looks must be able to tell them apart — in the first it is enough to remove
    // a filter, in the second an ingest is needed.
    showBlank(true, t('tab.grafo.empty_filtered'));
  }
  drawLegend(snapshotData.nodes || []);
}

// sum of the focus (ego) + type + minimum mentions filters. A node survives only
// if it passes every active filter; a link only if both endpoints survive.
function applyFilters(nodes, links) {
  let keep = new Set(nodes.map(nd => nd.id));
  if (focusEntity) keep = egoSet(focusEntity, links, FOCUS_HOPS);
  if (activeTypeFilter) {
    const tset = new Set(nodes.filter(nd => keep.has(nd.id) && (nd.type || 'Entity') === activeTypeFilter).map(nd => nd.id));
    // pulls in the direct neighbors, so a filtered type still shows its context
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

// fills the «Vai a entità…» autocomplete from the current snapshot
function populateGotoList(nodes) {
  const dl = root.querySelector('#graph-nodes');
  if (!dl) return;
  // 400 out of 1,671: a datalist with everything in it is a list nobody scrolls,
  // and the nodes sorted by mentions are the ones people actually look for.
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
  const gv = e.target.closest('[data-gview]');
  if (gv) {                                           // the person's choice, saved on this device (SPEC 808.10)
    const want3d = gv.dataset.gview === '3d';
    if (want3d) g3Blocked = '';                       // an explicit click tries 3D again after a failed session
    G3.setSettings({ enabled: want3d });
    sync3d(true);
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
  // the legend is also the type filter: it is the only keyboard path the
  // canvas cannot offer (see the accessibility note at the end of the file)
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
  const keep = e.target.closest('[data-action="keepout"]');
  if (keep) { keepOut(keep.dataset.source, keep.dataset.ref); return; }
  const navBtn = e.target.closest('[data-action="nav-entity"]');
  if (navBtn) { setFocus(navBtn.dataset.name); openEntityPanel(navBtn.dataset.name, false); return; }
}

async function keepOut(source, ref) {
  const msg = root.querySelector('#keepout-msg');
  try {
    await api('/v1/graph/exclusions', { method: 'PUT', body: { source, ref, reason: 'dashboard' } });
    if (msg) msg.textContent = t('tab.grafo.g3.keepout_done');
  } catch (e) {
    if (msg) msg.textContent = t('tab.grafo.g3.keepout_failed', { msg: String(e.message || e) });
  }
}

async function recomputeGraph() {
  if (currentGraphKey) localStorage.removeItem(currentGraphKey);
  try {
    await api(`/v1/graph/rebuild?user_id=${encodeURIComponent(state.user)}`, { method: 'POST' });
  } catch { /* regeneration is an extra: if it fails we reload anyway */ }
  await loadGraphDesktop(true);
}

const hasSnapshot = () => !!snapshotData;

// SPEC 808.10: «Graph view: 2D / 3D» is the person's saved choice (default 2D until they pick 3D). The 2D view is the fallback
// whenever 3D cannot run — no WebGL, reduced motion, a phone over its budget, the library failing to load, a lost GPU context —
// and the note says why. A failure in THIS session never overwrites the choice: the next visit tries 3D again.
let g3Blocked = '';
const whyKey = reason => `tab.grafo.g3.why_${reason.replace(/-/g, '_')}`;

/** True when the 3D view is on screen. */
async function sync3d(redraw) {
  const container = root?.querySelector('#graph-container');
  const btn = root?.querySelector('#btn-3d');
  const btn2 = root?.querySelector('#btn-2d');
  if (!container || !snapshotData) return false;
  const nodeCount = (snapshotData.nodes || []).length;
  const sup = G3.support(nodeCount);
  const dec = G3.decide(nodeCount, g3Blocked);
  // hard device limits disable the 3D button (the title says why); a session failure leaves it clickable to retry
  const hard = sup.renderer !== '3d';
  if (btn) {
    btn.disabled = hard;
    btn.title = hard ? t(whyKey(sup.reason)) : t('tab.grafo.g3.toggle_title');
  }
  note(dec.note ? `${t(whyKey(dec.reason))}. ${t('tab.grafo.g3.fallback_flat')}` : '');
  const section = root.querySelector('.graph');
  const setOn = v => {
    container.classList.toggle('g3-on', v);
    section?.classList.toggle('graph--3d', v);
    btn?.setAttribute('aria-pressed', String(v));
    btn2?.setAttribute('aria-pressed', String(!v));
  };
  if (dec.view !== '3d') {
    const was = G3.isMounted();
    G3.unmount();
    setOn(false);
    if (was && redraw) { redrawWithFilter(); fitView(false); }   // the redrawn SVG starts at the identity transform
    return false;
  }
  try {
    sim2d?.stop(); sim2d = null;                  // no 2D simulation behind the 3D view
    await G3.mount(container, {
      getSnapshot: () => snapshotData,
      getFocus: () => focusEntity,
      getUser: () => state.user,
      onNote: text => note(text),
      onSelect: name => { openEntityPanel(name, false); },
      onFail: reason => fallBackTo2D(reason),
      loadReference: async () => (await api(`/v1/graph/reference?user_id=${encodeURIComponent(state.user)}`)).items || [],
    });
    setOn(true);
    return true;
  } catch (e) {
    G3.unmount();
    g3Blocked = 'load-error';                     // the 2D view stays and the saved choice is kept: a library that fails to load must not blank the tab
    setOn(false);
    note(`${t(whyKey(g3Blocked))}. ${t('tab.grafo.g3.fallback_flat')}`);
    if (redraw) { redrawWithFilter(); fitView(false); }
    return false;
  }
}

function note(text) {
  const el = root?.querySelector('#graph-3d-note');
  if (!el) return;
  el.textContent = text || '';
  el.hidden = !text;
}

// The 3D view died while on screen (lost WebGL context): drop it, keep the flat view and the saved choice, say so.
function fallBackTo2D(reason) {
  if (!G3.isMounted()) return;
  g3Blocked = reason || 'context-lost';
  G3.unmount();
  const container = root?.querySelector('#graph-container');
  container?.classList.remove('g3-on');
  root?.querySelector('.graph')?.classList.remove('graph--3d');
  root?.querySelector('#btn-3d')?.setAttribute('aria-pressed', 'false');
  root?.querySelector('#btn-2d')?.setAttribute('aria-pressed', 'true');
  note(`${t(whyKey(g3Blocked))}. ${t('tab.grafo.g3.fallback_flat')}`);
  redrawWithFilter();
  fitView(false);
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
    if (await sync3d(false)) return;               // 3D is on and drew the same snapshot: no 2D simulation behind it
    drawGraph(svg, nodes, links, saved);
  } catch (e) {
    showBlank(true, t('tab.grafo.error', { msg: e.message }));
  }
}

function updateStats(nodes, links, generatedAt) {
  const el = root.querySelector('#graph-count');
  if (!el) return;
  el.textContent = t('tab.grafo.count', { nodes: num(nodes), links: num(links) });
  // `generated_at` really exists in the snapshot: putting it in the `title` is a true
  // fact at zero cost, and it says whether we are looking at yesterday's graph.
  if (generatedAt) el.title = fmtDate(generatedAt);
}

function drawGraph(svg, nodes, links, saved) {
  const el = root.querySelector('#graph-container');
  const W = el.clientWidth, H = el.clientHeight;
  saved = saved || {};
  const haveAll = nodes.length > 0 && nodes.every(nd => saved[nd.id]);
  const fresh = Object.keys(saved).length === 0;
  // Pins already-known nodes to their saved position, so ONLY the truly
  // new ones are simulated: a change to the graph (one more note, one more entity)
  // doesn't reshuffle the whole drawing, it slots the newcomer in.
  nodes.forEach(nd => {
    if (saved[nd.id]) { nd.x = nd.fx = saved[nd.id][0]; nd.y = nd.fy = saved[nd.id][1]; }
  });

  // the radius encodes total mentions (count) — stable and meaningful, not
  // the degree within the currently filtered subset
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
  sim2d = sim;

  // Link opacity encodes freshness: weight (decayed) / weight_raw.
  const linkFresh = dd => {
    const raw = dd.weight_raw || dd.weight || 1;
    return Math.max(0.12, Math.min(0.6, 0.12 + 0.5 * ((dd.weight || 1) / raw)));
  };
  const link = g.append('g').selectAll('line')
    .data(links).join('line')
    .attr('class', 'graph-link')
    .attr('stroke-opacity', linkFresh);

  // Link labels exist but stay hidden until the pointer is over
  // a node: 2,555 labels at once are a grey wall, not information.
  const linkLabel = g.append('g').selectAll('text')
    .data(links).join('text')
    .attr('class', 'graph-link-label')
    .text(dd => dd.label || '')
    .attr('text-anchor', 'middle')
    .style('display', 'none');

  // Label visibility: which nodes' labels are always shown
  const always = GL.labelIds(nodes, links);

  // adjacency for highlighting neighbors on mouse hover
  const neighbors = {};
  links.forEach(l => { const s = lid(l.source), tg = lid(l.target);
    (neighbors[s] = neighbors[s] || new Set()).add(tg);
    (neighbors[tg] = neighbors[tg] || new Set()).add(s); });

  const node = g.append('g').selectAll('g')
    .data(nodes).join('g')
    .attr('class', 'graph-node')
    // Color is no longer computed here: we declare what TYPE the node is, and the
    // hue comes from the stylesheet. In community mode the type attribute
    // stays (the tooltip needs it) but `data-com` wins, because in
    // components.css its rules come later.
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
    // The tooltip is absolutely positioned INSIDE the canvas, so it must be positioned
    // in canvas coordinates. It used to use clientX/clientY, i.e. viewport coordinates:
    // with the 258px sidebar and the topbar, it appeared shifted by that
    // amount relative to the pointer. It was visible and it was a real defect.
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
    // all positions are saved: nothing to simulate, just draw
    sim.alpha(0).stop();
    ticked();
    return;
  }

  if (reducedMotion()) {
    // `prefers-reduced-motion` and a force simulation: it is NOT a CSS
    // animation, so the block in tokens.css doesn't touch it. But it is exactly what
    // that preference asks not to see — the graph jiggling on its own
    // for a few seconds on open.
    //
    // The choice is to run it behind closed doors instead of turning it off: the
    // simulation IS the layout algorithm, not an effect. Stopping it would give a
    // graph all piled up in the center, i.e. a broken interface instead of
    // a still one. With a synchronous `tick()` we reach the same drawing
    // and paint only once.
    //
    // 300 iterations: with alphaDecay 0.035 alpha drops from 1 to ~0.001 in ~260
    // ticks, which is where the simulation would have stopped by itself.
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
  sim.on('end', () => { if (sim2d !== sim) return; savePositions(nodes); if (fresh) fitView(true); });
}

// ── legend: pills with a dot, and at the same time the type filter ─────────────
function drawLegend(nodes) {
  const leg = root.querySelector('#graph-legend');
  if (!leg) return;

  if (colorMode === 'community') {
    // Communities have no name: the backend just numbers them. The largest are
    // shown, which are the only ones recognizable at a glance on the
    // canvas; the other 469 wouldn't fit in a header anyway.
    const sizes = {};
    nodes.forEach(nd => { const c = communitySlot(nd.community); sizes[c] = (sizes[c] || 0) + 1; });
    const top = Object.entries(sizes).sort((a, b) => b[1] - a[1]).slice(0, 8);
    // In community mode the legend no longer lists types, so a type
    // filter left active would become unreachable: you would see a
    // mutilated graph with no control to put it right. The unlock
    // button appears only when truly needed.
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
  // The stepped zoom is the only animation in the section, and must be turned off like the
  // others: duration 0 gives the same result, immediately.
  svg.transition().duration(reducedMotion() ? 0 : 300).call(graphZoomBehavior.scaleBy, factor);
}

// Zoom-to-fit with a margin: automatic on a freshly computed layout, on request
// (⊙) otherwise — a layout restored from localStorage keeps the user's view.
function fitView(animate) {
  if (!d3 || !graphZoomBehavior || !lastNodes || !radiusOf) return;
  const container = root.querySelector('#graph-container');
  const svgEl = root.querySelector('#graph-svg');
  if (!container || !svgEl) return;
  // A hidden SVG (3D on) has no extent: d3's zoom transition interpolates against it and writes translate(NaN,NaN).
  if (!svgEl.clientWidth || !svgEl.clientHeight) return;
  const W = container.clientWidth, H = container.clientHeight;
  const b = GL.bounds(lastNodes.map(nd => ({ x: nd.x, y: nd.y, r: radiusOf(nd) })), 24);
  const f = GL.fitTransform(b, W, H);
  if (![f.x, f.y, f.k].every(Number.isFinite)) return;
  const svg = d3.select(svgEl);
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
  // On mobile the inspector covers the list, so the command is «indietro»; on
  // desktop it sits next to the canvas and the command is «chiudi». Same action, two
  // different words, because they describe two different gestures.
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

    // `memories` is the current name of the field; `matches` is what the endpoint
    // used to return and still appears when the entity has no memories but has
    // homonyms. Both are accepted because it costs one line and the real response
    // varies depending on the branch the API takes.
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
    // SPEC 808: a wiki page that is really reference material (a manual) can be kept out of the graph in one click.
    // The server decides who may (administrators); it leaves the graph at the next rebuild and stays searchable.
    const self = findNode(dd.entity.name || name);
    if (self && self.doc_id) {
      html += `<div class="graph-block-label">${escHtml(t('tab.grafo.g3.keepout_label'))}</div>
        <button type="button" class="graph-btn" data-action="keepout" data-source="siyuan_page" data-ref="${escHtml(self.doc_id)}">${escHtml(t('tab.grafo.g3.keepout_page'))}</button>` +
        (self.box ? `<button type="button" class="graph-btn" data-action="keepout" data-source="siyuan_notebook" data-ref="${escHtml(self.box)}">${escHtml(t('tab.grafo.g3.keepout_notebook'))}</button>` : '') +
        '<p class="graph-ins-count" id="keepout-msg" role="status"></p>';
    }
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
    // `user_id` is NOT optional: without it the route answers 422 and this block
    // never appeared in production (see the note at the top of the file).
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
  } catch { /* related items are an extra: if missing, the panel stays valid */ }
}

/* KEYBOARD ACCESSIBILITY — what is reachable and what is not
 * ----------------------------------------------------------
 * Reachable: the «Vai a entità…» field (with the autocomplete, which is the
 * way to get to ANY node without a mouse), the legend pills — which
 * are buttons precisely for this, and took the place of the types
 * `<select>` — the mentions slider, the zoom controls, and every row
 * of the inspector, which is a `<button>` and not a clickable `<div>`. The focus
 * outline comes from `base.css` (`:focus-visible`, 2px `--cyan`).
 *
 * NOT reachable, and it must be said instead of pretending: **the nodes on the canvas**. They
 * are not focusable and have not become so. Putting them in the tab sequence
 * would mean 1,671 stops before leaving the section — a trap,
 * not an improvement. The equivalent path exists and is the «Vai a
 * entità…» field: choosing a name opens the same inspector and centers the same
 * ego-view as clicking the node.
 *
 * Still without a keyboard equivalent is **dragging a node**, i.e.
 * moving a node by hand and saving its position. It is the only function of the
 * section that requires the mouse. No shortcut was invented because
 * there was no way to test it.
 */
