// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Graph v2 (SPEC 808): the 3D view of the knowledge graph, drawn with the vendored 3d-force-graph (three.js, MIT).
 *
 * It reuses the snapshot grafo.js already fetched (`GET /v1/graph/snapshot`), the same filters in the same order
 * (`graph3d-model.js`) and the same type colours (the `--tone` tokens of the «Grafo» block in components.css: no colour
 * is written here). The 2D D3 view stays the fallback and the default: no WebGL, reduced motion, or a phone above its node
 * budget never reach this file's renderer (`chooseRenderer`). Labels are real DOM text over the canvas and a table view of the
 * same nodes exists for screen readers. The camera never auto-rotates. Nothing is loaded from the network.
 *
 * Also here: the node limit the person chooses (SPEC 808.9), the saved layout (808.11), and the host side of the Live Brain layer
 * (`liveView`, `glow`; SPEC 221.9). Verified in headless Chromium (SwiftShader and the host's Intel iGPU, SPEC 808.12): 5,108 nodes
 * draw, drag/zoom work, a toggle off/on leaves no error. NOT verified: the frame rate on a phone or any other real device (the guard
 * below lowers the node cap when frames are slow).
 */
import { t, n as num } from '../i18n.js';
import { escHtml } from '../ui.js';
import * as M from './graph3d-model.js';

const SRC = 'vendor/3d-force-graph/3d-force-graph.min.js';
const LAYOUT_TICKS = 500;
let loading = null;

function loadLib() {
  if (window.ForceGraph3D) return Promise.resolve(window.ForceGraph3D);
  if (!loading) {
    loading = new Promise((resolve, reject) => {
      const s = document.createElement('script');
      s.src = SRC;
      s.onload = () => (window.ForceGraph3D ? resolve(window.ForceGraph3D) : reject(new Error('ForceGraph3D missing')));
      s.onerror = () => { loading = null; reject(new Error('3d-force-graph failed to load')); };
      document.head.appendChild(s);
    });
  }
  return loading;
}

export function webglAvailable() {
  try {
    const c = document.createElement('canvas');
    return !!(c.getContext('webgl2') || c.getContext('webgl'));
  } catch { return false; }
}

const reducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
const isPhone = () => matchMedia('(max-width: 899.98px)').matches;

/** What this device may use, for the toggle in grafo.js. */
export const deviceEnv = nodeCount => ({ webgl: webglAvailable(), reducedMotion: reducedMotion(), phone: isPhone(), nodeCount });
export function support(nodeCount) { return M.chooseRenderer(deviceEnv(nodeCount)); }
/** Hard limits and the person's saved choice, in one decision (SPEC 808.10). `blocked`: why this session already failed, or ''. */
export function decide(nodeCount, blocked = '') { return M.viewDecision(getSettings(), deviceEnv(nodeCount), blocked); }

export const getSettings = () => M.loadSettings(window.localStorage);
export function setSettings(patch) {
  const s = M.normalizeSettings({ ...getSettings(), ...patch });
  M.saveSettings(window.localStorage, s);
  return s;
}

// ── colours from the design tokens, no hex in JS ────────────────────────────────────
let colorCtx = null;
function resolveColor(css, fallback) {
  try {
    colorCtx = colorCtx || document.createElement('canvas').getContext('2d', { willReadFrequently: true });
    colorCtx.canvas.width = colorCtx.canvas.height = 1;
    colorCtx.clearRect(0, 0, 1, 1);
    colorCtx.fillStyle = css || fallback;
    colorCtx.fillRect(0, 0, 1, 1);
    const d = colorCtx.getImageData(0, 0, 1, 1).data;
    return '#' + [d[0], d[1], d[2]].map(v => v.toString(16).padStart(2, '0')).join('');
  } catch { return fallback; }
}
function toneFor(host, type) {
  const probe = document.createElement('div');
  probe.className = 'graph g3-probe';
  const i = document.createElement('i');
  i.dataset.type = type || 'Entity';
  probe.appendChild(i);
  host.appendChild(probe);
  const v = getComputedStyle(i).getPropertyValue('--tone').trim() || getComputedStyle(host).color;
  host.removeChild(probe);
  return resolveColor(v, 'gray');
}

// ── the view ──────────────────────────────────────────────────────────────────────
let st = null;   // the mounted instance
let mountSeq = 0;  // a second mount() while the first awaits the library must win, and the first must not build anything

export function isMounted() { return !!st; }

/**
 * ctx: { getSnapshot(), getFocus(), onSelect(name), loadReference() -> Promise<[node]> }
 * Returns once the library is loaded and the first graph is set.
 */
export async function mount(container, ctx) {
  unmount();
  const seq = ++mountSeq;
  const FG = await loadLib();
  if (seq !== mountSeq) return;               // superseded (double sync) or unmounted while loading: build nothing
  const settings = getSettings();
  const wrap = document.createElement('div');
  wrap.className = 'g3';
  wrap.innerHTML = panelHtml();
  const stage = wrap.querySelector('.g3-stage');
  const overlay = wrap.querySelector('.g3-labels');
  const table = wrap.querySelector('.g3-table');
  container.appendChild(wrap);

  st = { container, wrap, ctx, settings, fg: null, overlay, table, raf: 0, frozen: false, tones: new Map(),
    reference: null, labelEls: new Map(), lastCam: '', degree: new Map(), shown: [], tableView: false,
    ready: false, fitOnStop: false, frames: 0, frameMs: 0, lastT: 0, guardAt: 0, cuts: 0, notice: '',
    ticks: 0, lit: new Map(), glowColor: '', settled: false, staticStart: false, savedPos: null, saveTimer: 0 };
  let fg;
  try { fg = FG()(stage); } catch (e) { wrap.remove(); st = null; throw e; }   // no WebGL context: the caller falls back to 2D
  fg
    .showNavInfo(false)
    .nodeId('id')
    .nodeLabel(n => `${escHtml(n.label)} · ${escHtml(n.type || n.kind)}`)
    .nodeColor(n => colorOf(n))
    .nodeOpacity(1)
    .linkColor(() => st.linkColor)
    .linkOpacity(0.32)
    .linkWidth(0)                              // hairlines: thousands of cylinders would cost the frame rate
    .onNodeClick(n => selectNode(n))
    .onEngineTick(() => { st.ready = true; st.ticks++; })
    .onEngineStop(() => { onSettled(); if (st.fitOnStop) { st.fitOnStop = false; fitNow(); } })
    .onNodeDragEnd(() => { schedulePositionSave(); })
    .cooldownTime(reducedMotion() ? 1500 : 25000)   // wall clock cap; the tick count below is what normally ends the layout
    .warmupTicks(40)
    .width(stage.clientWidth || 600).height(stage.clientHeight || 400);
  st.fg = fg;
  st.linkColor = resolveColor(getComputedStyle(wrap).getPropertyValue('--text-2'), 'gray');
  fg.renderer().setClearColor(0, 0);          // transparent: the page token behind it is the background
  fg.scene().background = null;
  fg.controls().autoRotate = false;          // the camera never auto-rotates (reduced motion or not)
  st.glowColor = resolveColor(getComputedStyle(wrap).getPropertyValue('--aqua'), 'gray');
  st.onHide = () => savePositionsNow();
  addEventListener('pagehide', st.onHide);

  // a lost WebGL context (driver reset, too many contexts) leaves a dead canvas: tell the caller, which goes back to 2D
  fg.renderer().domElement.addEventListener('webglcontextlost', e => { e.preventDefault(); ctx.onFail?.('context-lost'); });
  wrap.addEventListener('input', onInput);
  wrap.addEventListener('change', onInput);
  wrap.addEventListener('click', onClick);
  st.ro = new ResizeObserver(() => { if (st && st.fg) st.fg.width(stage.clientWidth).height(stage.clientHeight); });
  st.ro.observe(stage);
  syncPanel();
  applyData(true);
  loop();
}

export function unmount() {
  mountSeq++;                                 // cancels a mount() still waiting for the library
  if (!st) return;
  cancelAnimationFrame(st.raf);
  removeEventListener('pagehide', st.onHide);
  clearTimeout(st.saveTimer);
  savePositionsNow();
  try { st.ro.disconnect(); st.fg.pauseAnimation(); if (st.fg._destructor) st.fg._destructor(); } catch { /* best effort */ }
  st.wrap.remove();
  st = null;
}

/** Called by grafo.js when the snapshot, the focus or the global filters changed. */
export function refresh() { if (st) applyData(false); }

function colorOf(n) {
  const key = n.reference ? '__ref' : (n.type || 'Entity');
  if (!st.tones.has(key)) {
    st.tones.set(key, n.reference
      ? resolveColor(getComputedStyle(st.wrap).getPropertyValue('--text-dim'), 'gray')
      : toneFor(st.wrap, key));
  }
  return st.tones.get(key);
}

function selectNode(n) {
  if (!n) return;
  st.ctx.onSelect?.(n.label);
  const d = 90 + 3 * Math.cbrt(Math.max(1, st.shown.length));
  const r = 1 + d / Math.hypot(n.x || 1, n.y || 1, n.z || 1);
  try { st.fg.cameraPosition({ x: (n.x || 0) * r, y: (n.y || 0) * r, z: (n.z || 0) * r }, n, reducedMotion() ? 0 : 900); } catch { /* ignore */ }
}

function currentGraph() {
  const snap = st.ctx.getSnapshot() || {};
  const nodes = [...(snap.nodes || []), ...(st.reference || [])];
  const links = snap.links || [];
  const env = { phone: isPhone() };
  return { snap, ...M.filterGraph(nodes, links, st.settings, st.ctx.getFocus?.() || null, M.budgetFor(env, st.settings, nodes.length)) };
}

function applyData(fit) {
  const { snap, nodes, links, shown, total, overBudget } = currentGraph();
  st.degree = M.degreeMap(nodes, links);
  st.shown = nodes;
  const counts = M.kindCounts([...(snap.nodes || []), ...(st.reference || [])]);
  const n = nodes.length;
  const sp = M.spreadParams(st.settings.spread, n);
  // Where the nodes start: where they are right now (a filter was toggled), else the saved layout of THIS snapshot (SPEC 808.11).
  const here = new Map();
  for (const x of st.fg.graphData().nodes) if ([x.x, x.y, x.z].every(Number.isFinite)) here.set(x.id, [x.x, x.y, x.z]);
  const sig = M.layoutSig(st.settings);
  const focus = st.ctx.getFocus?.() || null;
  const relayout = st.lastLayout !== undefined && st.lastLayout !== `${sig}|${focus || ''}`;   // spacing, layers or the local graph changed
  st.lastLayout = `${sig}|${focus || ''}`;
  st.savedPos = st.savedPos || M.loadPositions(window.localStorage, posKeyNow());
  const plan = focus ? M.restorePlan(null) : M.restorePlan(st.savedPos, snap.hash, sig, nodes);
  const seed = id => (relayout ? null : here.get(id)) || plan.pos.get(id);
  const seeded = nodes.filter(x => seed(x.id)).length;
  // every node has a place from a settled layout: the engine is not run, the view opens instantly and identical
  const still = n > 0 && !relayout && seeded / n >= 0.98 && (here.size === 0 ? plan.mode === 'static' : true);
  const gd = {
    nodes: nodes.map(x => {
      const p = seed(x.id);
      return { ...x, val: M.nodeVal(x, st.degree.get(x.id), st.settings.sizeBy, st.settings.sizeScale), ...(p ? { x: p[0], y: p[1], z: p[2], vx: 0, vy: 0, vz: 0 } : {}) };
    }),
    links: links.map(l => ({ source: l.source?.id ?? l.source, target: l.target?.id ?? l.target, weight: l.weight, label: l.label })),
  };
  st.lit.clear();                              // the node objects are rebuilt: nothing to restore on the old ones
  st.fg.warmupTicks(seeded ? (still ? 0 : 8) : 40)
    .cooldownTicks(still ? 0 : LAYOUT_TICKS)
    .nodeResolution(n > 1500 ? 4 : n > 400 ? 6 : 10)
    .nodeVal('val').nodeRelSize(6)
    .graphData(gd);
  st.staticStart = still;
  st.settled = still;
  if (!still) st.ticks = 0;
  st.fg.d3Force('link')?.distance(() => sp.distance);
  st.fg.d3Force('charge')?.strength(sp.charge);
  st.fg.d3Force('layer', layerForce(st.settings.height));
  st.fg.d3Force('gravity', gravityForce(0.035));
  // First data: graphData() starts the engine itself. Reheating before the library's first digest has built its layout flips
  // engineRunning on with `layout` still undefined and the animation loop dies on `layout.tick()` (the blank-canvas bug).
  if (!fit && st.ready && !still) st.fg.d3ReheatSimulation();
  st.labelIds = M.labelIds(nodes, st.degree, st.settings.labels, { zoom: 0 });
  st.guardAt = performance.now() + 3500; st.frames = 0; st.frameMs = 0;      // let shaders compile before judging the frame rate
  syncPanel(counts, { shown, total, totalAll: (snap.nodes || []).length + (st.reference || []).length, overBudget: overBudget || !!st.settings.guardCut });
  renderTable(nodes);
  // frame the whole graph once the layout has settled (the nodes fly out for the first seconds), and once early
  if (fit) { st.fitOnStop = true; setTimeout(fitNow, still ? 150 : 1200); }
}

// ── the saved layout (SPEC 808.11): positions per node, per snapshot, in localStorage like the flat view ──────────
function posKeyNow() { return M.posKey(st.ctx.getUser?.() || '', (st.ctx.getSnapshot() || {}).hash); }

// A layout is worth keeping only if the engine really ran: on a slow GPU the wall-clock cap can stop it after a few dozen ticks,
// and a half-run layout saved to disk would come back identical, and bad, on every visit.
function onSettled() {
  if (st.staticStart) { st.staticStart = false; st.fg.cooldownTicks(LAYOUT_TICKS); st.settled = true; }   // a later drag/reheat runs the engine again
  else st.settled = st.ticks >= M.MIN_SAVE_TICKS;
  schedulePositionSave();
}
function schedulePositionSave() {
  clearTimeout(st.saveTimer);
  st.saveTimer = setTimeout(savePositionsNow, 400);
}
function savePositionsNow() {
  if (!st || !st.fg || !st.settled || st.ctx.getFocus?.()) return;     // a half-run layout (or a local graph's) is not worth reopening on
  clearTimeout(st.saveTimer);
  const snap = st.ctx.getSnapshot() || {};
  const key = posKeyNow();
  const payload = M.packPositions(st.fg.graphData().nodes, snap.hash, M.layoutSig(st.settings), { degree: st.degree, prev: st.savedPos });
  if (payload.n && M.savePositions(window.localStorage, key, payload)) st.savedPos = payload;
}

// ── the Live Brain layer on the 3D scene (SPEC 221.9) ──────────────────────────────────────────────────────────────
/** What live-brain.js needs: the drawn nodes with their world positions and a projector to screen pixels. */
export function liveView() {
  if (!st || !st.fg) return null;
  const gdata = st.fg.graphData();
  const snap = st.ctx.getSnapshot() || {};
  const cam = st.fg.camera();
  const stage = st.wrap.querySelector('.g3-stage');
  const H = stage.clientHeight || 1, W = stage.clientWidth || 1;
  const dir = cam.position.clone();
  cam.getWorldDirection(dir);
  const project = p => {
    if (![p.x, p.y, p.z].every(Number.isFinite)) return null;
    const dx = p.x - cam.position.x, dy = p.y - cam.position.y, dz = p.z - cam.position.z;
    if (dx * dir.x + dy * dir.y + dz * dir.z <= 0) return null;                // behind the camera
    const sc = st.fg.graph2ScreenCoords(p.x, p.y, p.z);
    if (!sc || sc.x < -60 || sc.y < -60 || sc.x > W + 60 || sc.y > H + 60) return null;
    return { x: sc.x, y: sc.y, r: M.screenRadius(Math.cbrt(Math.max(p.val || 1, 0.3)) * 6, Math.hypot(dx, dy, dz), cam.fov, H) };
  };
  return { drawn: gdata.nodes, all: snap.nodes || [], links: snap.links || [], project };
}

/**
 * Lights the real meshes of the nodes the layer says are lit: a scaled, self-lit copy of the node's own material while it is lit,
 * the shared material back (and the clone freed) when it fades. `items`: [{key, level, score}] from the model's scene; [] clears.
 * The model's fade drives it, so the 3D pulse and the 2D glow are the same event, not a second implementation.
 */
export function glow(items, reduced = false) {
  if (!st || !st.fg) return;
  const byId = new Map();
  for (const nd of st.fg.graphData().nodes) byId.set(String(nd.id), nd);
  const now = new Set();
  for (const it of items || []) {
    const nd = byId.get(String(it.key));
    const obj = nd && nd.__threeObj;
    if (!obj || !obj.material) continue;
    const g = M.glowStyle(it.level, it.score, reduced);
    let e = st.lit.get(nd.id);
    if (!e) {
      e = { obj, shared: obj.material, own: obj.material.clone() };
      e.own.emissive.copy(e.own.color);
      obj.material = e.own;
      st.lit.set(nd.id, e);
    }
    e.own.emissiveIntensity = 0.4 + 1.6 * g.emissive;
    obj.scale.setScalar(g.scale);
    now.add(nd.id);
  }
  for (const [id, e] of st.lit) {
    if (now.has(id)) continue;
    e.obj.material = e.shared; e.obj.scale.setScalar(1); e.own.dispose();
    st.lit.delete(id);
  }
}

function fitNow(ms = reducedMotion() ? 0 : 600) {
  try {
    if (!st) return;
    const keep = M.fitIds(st.fg.graphData().nodes.map(n => ({ id: n.id, x: n.x, y: n.y, z: n.z })));
    st.fg.zoomToFit(ms, 30, n => keep.has(n.id));
  } catch { /* ignore */ }
}

// Frame-rate guard: the cap is per device. Sampled over 90 frames while the scene is on screen; slow → a lower cap, said in the panel.
function guardFrame(now) {
  const dt = now - st.lastT;
  st.lastT = now;
  if (!st.settings.perfGuard || dt <= 0 || dt > 500 || now < st.guardAt || document.hidden) return;
  st.frames++; st.frameMs += dt;
  if (st.frames < 90) return;
  const cut = M.guardedBudget(st.frameMs / st.frames, st.shown.length);
  st.frames = 0; st.frameMs = 0;
  if (cut === null || st.cuts >= 4) return;
  st.cuts++;
  st.settings = M.withGuardCut(st.settings, cut);
  M.saveSettings(window.localStorage, st.settings);
  st.notice = t('tab.grafo.g3.perf_reduced', { n: num(cut) });
  st.ctx.onNote?.(st.notice);               // visible outside the collapsed panel too
  applyData(false);
}

// A weak pull of every node towards the origin: d3's repulsion alone throws isolated nodes far away and the graph becomes a
// small knot in a big empty box. Plain d3 force (function + initialize), run by the library's own engine.
function gravityForce(strength) {
  let nodes = [];
  const f = alpha => {
    for (const nd of nodes) {
      nd.vx = (nd.vx || 0) - (nd.x || 0) * strength * alpha;
      nd.vy = (nd.vy || 0) - (nd.y || 0) * strength * alpha;
      nd.vz = (nd.vz || 0) - (nd.z || 0) * strength * alpha;
    }
  };
  f.initialize = ns => { nodes = ns; };
  return f;
}

// «Height»: one pull per kind towards its layer. It is a plain d3 force (function + initialize), so the library's own
// engine runs it; with the control at 0 there is no force at all (free 3D).
function layerForce(gap) {
  if (!gap) return null;
  let nodes = [];
  const strength = 0.08;
  const f = alpha => {
    for (const nd of nodes) {
      const y = M.layerY(M.kindOf(nd), gap);
      if (y !== null) nd.vy = (nd.vy || 0) + (y - (nd.y || 0)) * strength * alpha;
    }
  };
  f.initialize = ns => { nodes = ns; };
  return f;
}

// ── labels: real text over the canvas, culled, refreshed only when the view changed ─────────────
function loop() {
  if (!st) return;
  // the tab was left (its markup replaced): stop the loops and free the WebGL context, an idle tab must not burn the battery
  if (!st.wrap.isConnected) { unmount(); return; }
  st.raf = requestAnimationFrame(loop);
  guardFrame(performance.now());
  if (st.settings.labels === 'never' || st.settings.labels === 'hover' || st.tableView) { clearLabels(); return; }
  const cam = st.fg.cameraPosition();
  const key = `${cam.x | 0},${cam.y | 0},${cam.z | 0},${st.shown.length},${st.settings.labels}`;
  const moving = st.fg.graphData().nodes.some(nd => Math.abs(nd.vx || 0) + Math.abs(nd.vy || 0) + Math.abs(nd.vz || 0) > 0.02);
  if (key === st.lastCam && !moving) return;
  st.lastCam = key;
  const len = Math.hypot(cam.x, cam.y, cam.z);
  st.baseLen = st.baseLen || len;
  const zoom = Math.max(0, Math.min(1, 1 - len / (st.baseLen || 1)));
  const ids = M.labelIds(st.shown, st.degree, st.settings.labels, { zoom });
  const W = st.overlay.clientWidth, H = st.overlay.clientHeight;
  const byId = new Map();
  for (const nd of st.fg.graphData().nodes) byId.set(nd.id, nd);
  const cands = [];
  for (const id of ids) {                       // priority order: the most connected claim their place first
    const nd = byId.get(id);
    if (!nd || nd.x === undefined) continue;
    const p = st.fg.graph2ScreenCoords(nd.x, nd.y, nd.z);
    if (!p) continue;
    cands.push({ id, x: p.x + 7, y: p.y, w: String(nd.label || '').length * 6.4 + 6, h: 15, nd });
  }
  const placed = new Set(M.placeLabels(cands, W, H));
  const used = new Set();
  for (const c of cands) {
    if (!placed.has(c.id)) continue;
    let el = st.labelEls.get(c.id);
    if (!el) {
      el = document.createElement('span');
      el.className = 'g3-label';
      el.textContent = c.nd.label;
      el.dataset.type = c.nd.type || 'Entity';
      st.overlay.appendChild(el);
      st.labelEls.set(c.id, el);
    }
    el.style.transform = `translate(${Math.round(c.x)}px, ${Math.round(c.y - 8)}px)`;
    used.add(c.id);
  }
  for (const [id, el] of st.labelEls) if (!used.has(id)) { el.remove(); st.labelEls.delete(id); }
}
function clearLabels() { for (const el of st.labelEls.values()) el.remove(); st.labelEls.clear(); st.lastCam = ''; }

// ── panel ──────────────────────────────────────────────────────────────────────
// Labels come from the catalog through {{key}} placeholders, escaped in one place.
const fill = html => html.replace(/\{\{(\w+)\}\}/g, (_, k) => escHtml(t(`tab.grafo.g3.${k}`)));

function segHtml(name, items) {
  return `<div class="g3-seg" role="group" data-name="${escHtml(name)}">` + items.map(([v, key]) =>
    `<button type="button" class="graph-btn" data-seg="${escHtml(name)}" data-v="${escHtml(v)}" aria-pressed="false">{{${escHtml(key)}}}</button>`).join('') + '</div>';
}

function panelHtml() {
  const row = (labelHtml, bodyHtml) => `<div class="g3-row"><span class="g3-lab">${labelHtml}</span>${bodyHtml}</div>`;
  const kindsHtml = M.KINDS.map(k => `<label class="g3-inline"><input type="checkbox" data-kind="${escHtml(k)}"> <span>{{kind_${escHtml(k)}}}</span> <small data-kc="${escHtml(k)}"></small></label>`).join('');
  const spreadHtml = segHtml('spread', [['compact', 'spread_compact'], ['normal', 'spread_normal'], ['airy', 'spread_airy']]);
  const r1Html = row('{{spread}}', spreadHtml);
  const r2Html = row('{{height}}', '<input type="range" id="g3-height" min="0" max="100" aria-label="{{height}}"><span class="g3-val" id="g3-height-v"></span>');
  const r3Html = row('{{size}}', `<select id="g3-sizeby" aria-label="{{size}}"><option value="degree">{{size_degree}}</option><option value="mentions">{{size_mentions}}</option><option value="uniform">{{size_uniform}}</option></select><input type="range" id="g3-sizescale" min="0.3" max="3" step="0.1" aria-label="{{size_scale}}">`);
  const r4Html = row('{{labels}}', '<select id="g3-labels" aria-label="{{labels}}"><option value="never">{{labels_never}}</option><option value="hover">{{labels_hover}}</option><option value="importance">{{labels_importance}}</option><option value="always">{{labels_always}}</option></select>');
  const r5Html = row('{{density}}', `<label class="g3-inline">&ge;<input type="range" id="g3-min" min="1" max="15" aria-label="{{min_mentions}}"><span id="g3-min-v"></span></label><label class="g3-inline">{{top_n}}<input type="number" id="g3-topn" min="0" max="50000" step="50" aria-label="{{top_n}}"></label><label class="g3-inline"><input type="checkbox" id="g3-leaves"> {{hide_leaves}}</label><label class="g3-inline"><input type="checkbox" id="g3-isolated"> {{hide_isolated}}</label>`);
  const r5bHtml = row('{{limit}}', '<select id="g3-limit" aria-label="{{limit}}"></select><small>{{limit_hint}}</small>');
  const r6Html = row('{{kinds}}', `<span class="g3-kinds">${kindsHtml}</span>`);
  const r7Html = row('{{focus}}', '<select id="g3-depth" aria-label="{{depth}}"><option value="1">1</option><option value="2">2</option><option value="3">3</option></select><small>{{focus_hint}}</small>');
  const r8Html = row('{{reference}}', '<label class="g3-inline"><input type="checkbox" id="g3-ref"> {{show_reference}}</label><small>{{reference_hint}}</small>');
  return fill(`
    <div class="g3-stage"></div>
    <div class="g3-labels" aria-hidden="true"></div>
    <div class="g3-table" hidden></div>
    <details class="g3-panel">
      <summary>{{title}} <span class="g3-shown" aria-live="polite"></span></summary>
      <p class="g3-warn" hidden>{{over_budget}}</p>
      <p class="g3-note" hidden></p>
      <div class="g3-row" data-uncap hidden><button type="button" class="graph-btn" data-g3="uncap">{{uncap}}</button></div>
      ${r1Html}
      ${r2Html}
      ${r3Html}
      ${r4Html}
      ${r5Html}
      ${r5bHtml}
      ${r6Html}
      ${r7Html}
      ${r8Html}
      <div class="g3-row g3-actions">
        <button type="button" class="graph-btn" data-g3="freeze" aria-pressed="false">{{freeze}}</button>
        <button type="button" class="graph-btn" data-g3="reset">{{reset}}</button>
        <button type="button" class="graph-btn" data-g3="table" aria-pressed="false">{{table}}</button>
      </div>
    </details>`);
}

function syncPanel(counts, info) {
  const w = st.wrap, s = st.settings;
  w.querySelectorAll('[data-seg]').forEach(b => b.setAttribute('aria-pressed', String(s[b.dataset.seg] === b.dataset.v)));
  w.querySelector('#g3-height').value = s.height;
  w.querySelector('#g3-height-v').textContent = s.height ? num(s.height) : t('tab.grafo.g3.off');
  w.querySelector('#g3-sizeby').value = s.sizeBy;
  w.querySelector('#g3-sizescale').value = s.sizeScale;
  w.querySelector('#g3-labels').value = s.labels;
  w.querySelector('#g3-min').value = s.minMentions;
  w.querySelector('#g3-min-v').textContent = num(s.minMentions);
  w.querySelector('#g3-topn').value = s.topN;
  w.querySelector('#g3-leaves').checked = s.hideLeaves;
  w.querySelector('#g3-isolated').checked = s.hideIsolated;
  w.querySelector('#g3-depth').value = s.depth;
  w.querySelector('#g3-depth').disabled = !st.ctx.getFocus?.();
  w.querySelector('#g3-ref').checked = !!st.reference;
  w.querySelectorAll('[data-kind]').forEach(c => {
    c.checked = s.kinds[c.dataset.kind] !== false;
    if (counts) c.disabled = !counts[c.dataset.kind];
  });
  if (counts) w.querySelectorAll('[data-kc]').forEach(el => { el.textContent = num(counts[el.dataset.kc] || 0); });
  if (info) {
    w.querySelector('.g3-shown').textContent = t('tab.grafo.g3.shown', { shown: num(info.shown), total: num(info.total) });
    w.querySelector('.g3-warn').hidden = !info.overBudget;
  }
  const note = w.querySelector('.g3-note');
  note.textContent = st.notice || '';
  note.hidden = !st.notice;
  w.querySelector('[data-uncap]').hidden = !s.guardCut;
  fillLimit(w.querySelector('#g3-limit'), info);
  w.querySelector('#g3-limit').value = M.limitChoice(s);
}

// «Max nodes»: Auto (the desktop budget), fixed steps up to the size of the snapshot, and «All».
function fillLimit(sel, info) {
  const totalNodes = info && info.totalAll ? info.totalAll : st.limitTotal || 0;
  if (info && info.totalAll) st.limitTotal = info.totalAll;
  const steps = M.NODE_LIMIT_STEPS.filter(v => !totalNodes || v < totalNodes);
  const cur = M.limitChoice(st.settings);
  const opts = [['auto', t('tab.grafo.g3.limit_auto', { n: num(M.NODE_BUDGET.desktop) })], ...steps.map(v => [String(v), num(v)]),
    ['all', totalNodes ? t('tab.grafo.g3.limit_all_n', { n: num(totalNodes) }) : t('tab.grafo.g3.limit_all')]];
  if (cur !== 'auto' && cur !== 'all' && !steps.includes(Number(cur))) opts.splice(1, 0, [cur, num(Number(cur))]);
  const sig = JSON.stringify(opts);
  if (sel.dataset.sig !== sig) {
    sel.dataset.sig = sig;
    sel.textContent = '';
    for (const [v, label] of opts) { const o = document.createElement('option'); o.value = v; o.textContent = label; sel.appendChild(o); }
  }
}

function onInput(e) {
  const el = e.target;
  const s = st.settings;
  let changed = true;
  if (el.id === 'g3-height') s.height = +el.value;
  else if (el.id === 'g3-sizeby') s.sizeBy = el.value;
  else if (el.id === 'g3-sizescale') s.sizeScale = +el.value;
  else if (el.id === 'g3-labels') { s.labels = el.value; clearLabels(); }
  else if (el.id === 'g3-min') s.minMentions = +el.value;
  else if (el.id === 'g3-topn') s.topN = +el.value || 0;
  else if (el.id === 'g3-limit') { Object.assign(s, M.limitPatch(el.value)); st.cuts = 0; st.notice = ''; }
  else if (el.id === 'g3-leaves') s.hideLeaves = el.checked;
  else if (el.id === 'g3-isolated') s.hideIsolated = el.checked;
  else if (el.id === 'g3-depth') s.depth = +el.value;
  else if (el.dataset && el.dataset.kind) s.kinds = { ...s.kinds, [el.dataset.kind]: el.checked };
  else if (el.id === 'g3-ref') { toggleReference(el.checked); changed = false; }
  else changed = false;
  if (!changed) return;
  st.settings = M.normalizeSettings(s);
  M.saveSettings(window.localStorage, st.settings);
  applyData(false);
}

// «Show reference material» is for this session only: it is never saved, here or on the server.
async function toggleReference(on) {
  if (!on) { st.reference = null; applyData(false); return; }
  try {
    const items = await st.ctx.loadReference();
    st.reference = (items || []).map(x => ({ id: `ref:${x.doc_id}`, label: x.label, type: 'Document', kind: 'document',
      count: 0, reference: true, doc_id: x.doc_id, hpath: x.hpath }));
  } catch { st.reference = null; }
  applyData(false);
}

function onClick(e) {
  const seg = e.target.closest('[data-seg]');
  if (seg) {
    st.settings = M.normalizeSettings({ ...st.settings, [seg.dataset.seg]: seg.dataset.v });
    M.saveSettings(window.localStorage, st.settings);
    applyData(false);
    return;
  }
  const a = e.target.closest('[data-g3]')?.dataset.g3;
  if (a === 'freeze') {
    st.frozen = !st.frozen;
    st.frozen ? st.fg.pauseAnimation() : st.fg.resumeAnimation();
    e.target.closest('[data-g3]').setAttribute('aria-pressed', String(st.frozen));
  } else if (a === 'uncap') {
    st.settings = M.withoutGuardCut(st.settings);
    M.saveSettings(window.localStorage, st.settings);
    st.cuts = 0; st.notice = ''; st.ctx.onNote?.('');
    applyData(false);
  } else if (a === 'reset') {
    fitNow(reducedMotion() ? 0 : 500);
  } else if (a === 'table') {
    st.tableView = !st.tableView;
    st.wrap.querySelector('.g3-table').hidden = !st.tableView;
    st.wrap.querySelector('.g3-stage').hidden = st.tableView;
    e.target.closest('[data-g3]').setAttribute('aria-pressed', String(st.tableView));
    if (st.tableView) clearLabels();
  }
  const row = e.target.closest('[data-name]');
  if (row && row.closest('.g3-table')) st.ctx.onSelect?.(row.dataset.name);
}

// The accessible twin of the canvas: the same visible nodes as a table, strongest first (a screen reader cannot use WebGL).
function renderTable(nodes) {
  const rows = [...nodes].sort((a, b) => (st.degree.get(b.id) || 0) - (st.degree.get(a.id) || 0)).slice(0, 500);
  const rowsHtml = rows.map(n => `<tr><th scope="row"><button type="button" class="graph-rel" data-name="${escHtml(n.label)}">${escHtml(n.label)}</button></th>
      <td>${escHtml(t(`tab.grafo.g3.kind_${M.kindOf(n)}`))}</td><td>${escHtml(num(st.degree.get(n.id) || 0))}</td><td>${escHtml(num(n.count || 0))}</td></tr>`).join('');
  st.table.innerHTML = fill(`<table><caption>{{table_caption}}</caption><thead><tr>
    <th scope="col">{{col_name}}</th><th scope="col">{{col_kind}}</th><th scope="col">{{col_links}}</th><th scope="col">{{col_mentions}}</th></tr></thead><tbody>`)
    + rowsHtml + '</tbody></table>';
}
