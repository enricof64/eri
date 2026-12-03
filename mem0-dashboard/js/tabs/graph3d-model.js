// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Graph v2 (SPEC 808): the pure part of the 3D view. No DOM, no imports, no WebGL, so it runs under node.
 *
 * What lives here: the persisted settings (validated on every load), which renderer a device may use, the density
 * filters (applied BEFORE the layout so the physics runs on the visible set), the local/ego graph, node size,
 * which labels are shown, the vertical layer of each kind, and the spacing presets.
 * `js/tabs/graph3d.js` draws it with the vendored 3d-force-graph; the 2D D3 view stays the fallback.
 */

export const KINDS = ['memory', 'page', 'entity', 'person', 'project', 'document'];
/** Vertical order of the layers when «Height» is on, bottom to top. */
export const LAYER_ORDER = ['document', 'page', 'memory', 'entity', 'person', 'project'];
export const SPREAD = { compact: 0.65, normal: 1, airy: 1.7 };
export const SIZE_BY = ['degree', 'mentions', 'uniform'];
export const LABEL_MODES = ['never', 'hover', 'importance', 'always'];
/** Interactive up to this many visible nodes; above it a density filter is forced (SPEC 808.5). The frame-rate guard lowers it further on a slow GPU. */
export const NODE_BUDGET = { desktop: 3000, phone: 600 };
export const MIN_BUDGET = 300;
/** Hard ceiling for a node cap the person types or picks (SPEC 808.9). «All» is a flag (`allNodes`), not a number. */
export const MAX_NODES = 50000;
/** The steps offered by the «Max nodes» control, besides «Auto» (the desktop budget) and «All». */
export const NODE_LIMIT_STEPS = [1000, 2000, 3000, 5000, 8000, 12000];
/** Below this average frame rate (over a sampling window) the guard lowers the node cap. */
export const FPS_FLOOR = 20;
/** Labels drawn by «Most connected» when the camera is far; zooming in widens it up to IMPORTANCE_MAX. */
export const IMPORTANCE_BASE = 30;
export const IMPORTANCE_MAX = 80;
export const SETTINGS_KEY = 'graph3d:settings:v1';

export const DEFAULTS = Object.freeze({
  enabled: false,           // 2D stays the default until the 3D view is accepted
  spread: 'normal',
  height: 0,                // 0 = free 3D; 1..100 = gap between the layers of the kinds
  sizeBy: 'degree',
  sizeScale: 1,
  labels: 'importance',
  maxNodes: 0,              // 0 = automatic (NODE_BUDGET); a number = the person's own cap, up to MAX_NODES (it may RAISE the budget)
  allNodes: false,          // true = no cap at all: every node of the snapshot (the frame-rate guard still protects)
  guardCut: 0,              // 0 = none; the frame-rate guard writes its lower cap here, per device; «try more» clears it
  perfGuard: true,
  minMentions: 1,
  topN: 0,                  // 0 = no limit
  hideLeaves: false,
  hideIsolated: false,
  depth: 1,                 // local graph radius, 1-3
  kinds: { memory: false, page: true, entity: true, person: true, project: true, document: true },
});

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const num = (v, d) => (Number.isFinite(Number(v)) ? Number(v) : d);
const pick = (v, allowed, d) => (allowed.includes(v) ? v : d);

/** Any stored value (old, partial, hand-edited) → a valid settings object. Never throws. */
export function normalizeSettings(raw) {
  const r = raw && typeof raw === 'object' ? raw : {};
  const kinds = {};
  for (const k of KINDS) kinds[k] = typeof r.kinds?.[k] === 'boolean' ? r.kinds[k] : DEFAULTS.kinds[k];
  return {
    enabled: r.enabled === true,
    spread: pick(r.spread, Object.keys(SPREAD), DEFAULTS.spread),
    height: Math.round(clamp(num(r.height, 0), 0, 100)),
    sizeBy: pick(r.sizeBy, SIZE_BY, DEFAULTS.sizeBy),
    sizeScale: clamp(num(r.sizeScale, 1), 0.3, 3),
    labels: pick(r.labels, LABEL_MODES, DEFAULTS.labels),
    maxNodes: r.maxNodes ? Math.round(clamp(num(r.maxNodes, 0), MIN_BUDGET, MAX_NODES)) : 0,
    allNodes: r.allNodes === true,
    guardCut: r.guardCut ? Math.round(clamp(num(r.guardCut, 0), MIN_BUDGET, MAX_NODES)) : 0,
    perfGuard: r.perfGuard !== false,
    minMentions: Math.round(clamp(num(r.minMentions, 1), 1, 15)),
    topN: Math.round(clamp(num(r.topN, 0), 0, MAX_NODES)),
    hideLeaves: r.hideLeaves === true,
    hideIsolated: r.hideIsolated === true,
    depth: Math.round(clamp(num(r.depth, 1), 1, 3)),
    kinds,
  };
}

/** localStorage may be absent, full or blocked (private window): the view must still work. */
export function loadSettings(storage) {
  try { return normalizeSettings(JSON.parse(storage?.getItem(SETTINGS_KEY) || 'null')); }
  catch { return normalizeSettings(null); }
}
export function saveSettings(storage, s) {
  try { storage?.setItem(SETTINGS_KEY, JSON.stringify(normalizeSettings(s))); return true; }
  catch { return false; }
}

/**
 * Which renderer this device gets. `env`: {webgl, reducedMotion, phone, nodeCount}.
 * WebGL absent, reduced motion, or a phone above its node budget → the 2D view keeps working (same data, same filters).
 */
export function chooseRenderer(env) {
  if (!env || !env.webgl) return { renderer: '2d', reason: 'no-webgl' };
  if (env.reducedMotion) return { renderer: '2d', reason: 'reduced-motion' };
  if (env.phone && (env.nodeCount || 0) > NODE_BUDGET.phone) return { renderer: '2d', reason: 'phone-budget' };
  return { renderer: '3d', reason: '' };
}

/**
 * How many nodes the 3D view may draw. The person's choice wins over the automatic budget, in BOTH directions (SPEC 808.9):
 * `allNodes` lifts the cap to the whole snapshot (`total`), a numeric `maxNodes` sets it (it may be above the desktop budget),
 * otherwise the budget applies. The frame-rate guard's `guardCut` is a ceiling on top of any of these, so a slow GPU is still
 * protected. A phone keeps its own, lower budget and can only lower it.
 */
export const budgetFor = (env, settings, total = Infinity) => {
  const s = settings || {};
  if (env && env.phone) {
    const cap = s.maxNodes ? s.maxNodes : 0;
    return cap ? Math.max(MIN_BUDGET, Math.min(NODE_BUDGET.phone, cap)) : NODE_BUDGET.phone;
  }
  let limit = s.allNodes ? Math.max(MIN_BUDGET, Number.isFinite(total) ? total : MAX_NODES) : (s.maxNodes || NODE_BUDGET.desktop);
  if (s.guardCut) limit = Math.min(limit, s.guardCut);
  return Math.max(MIN_BUDGET, Math.min(MAX_NODES, limit));
};

/** Settings after the frame-rate guard cut the cap to `cut` nodes (the person's own choice is left untouched). */
export const withGuardCut = (settings, cut) => normalizeSettings({ ...settings, guardCut: cut });
/** «Try more»: lift the guard's cap and go back to the person's own choice. */
export const withoutGuardCut = settings => normalizeSettings({ ...settings, guardCut: 0 });

/** The value of the «Max nodes» select for these settings: 'auto' | 'all' | '<n>'. */
export function limitChoice(settings) {
  const s = settings || {};
  if (s.allNodes) return 'all';
  return s.maxNodes ? String(s.maxNodes) : 'auto';
}
/** Inverse: the settings patch for a select value. Unknown value → automatic. */
export function limitPatch(choice) {
  if (choice === 'all') return { allNodes: true, maxNodes: 0, guardCut: 0 };
  const n = Number(choice);
  if (Number.isFinite(n) && n >= MIN_BUDGET) return { allNodes: false, maxNodes: Math.min(Math.round(n), MAX_NODES), guardCut: 0 };
  return { allNodes: false, maxNodes: 0, guardCut: 0 };
}

/**
 * Frame-rate guard. `avgMs`: mean frame time over a sampling window while the scene is being drawn; `shown`: nodes on screen.
 * Slower than FPS_FLOOR with more than MIN_BUDGET nodes → a cap 40% lower (never below MIN_BUDGET); otherwise null (leave it).
 */
export function guardedBudget(avgMs, shown, floorFps = FPS_FLOOR) {
  if (!(avgMs > 0) || !(shown > MIN_BUDGET)) return null;
  if (1000 / avgMs >= floorFps) return null;
  return Math.max(MIN_BUDGET, Math.floor(shown * 0.6));
}

const lid = x => (x && typeof x === 'object' ? x.id : x);

/** `kind` from the snapshot (SPEC 808.4); older snapshots only have `type`. */
export function kindOf(node) {
  if (node && KINDS.includes(node.kind)) return node.kind;
  const t = String(node?.type || '').toLowerCase();
  if (t === 'person') return 'person';
  if (t === 'project') return 'project';
  if (t === 'document') return 'document';
  return 'entity';
}

export function degreeMap(nodes, links) {
  const deg = new Map((nodes || []).map(n => [n.id, 0]));
  for (const l of links || []) {
    const s = lid(l.source), t = lid(l.target);
    if (deg.has(s)) deg.set(s, deg.get(s) + 1);
    if (deg.has(t)) deg.set(t, deg.get(t) + 1);
  }
  return deg;
}

/** Node ids within `depth` hops of `rootId` (the local graph). Unknown root → empty set. */
export function egoNodes(rootId, links, depth) {
  const adj = new Map();
  for (const l of links || []) {
    const s = lid(l.source), t = lid(l.target);
    if (!adj.has(s)) adj.set(s, []);
    if (!adj.has(t)) adj.set(t, []);
    adj.get(s).push(t); adj.get(t).push(s);
  }
  if (!adj.has(rootId)) return new Set();
  const seen = new Set([rootId]);
  let frontier = [rootId];
  for (let d = 0; d < clamp(depth, 1, 3) && frontier.length; d++) {
    const next = [];
    for (const id of frontier) for (const nb of adj.get(id) || []) if (!seen.has(nb)) { seen.add(nb); next.push(nb); }
    frontier = next;
  }
  return seen;
}

/**
 * Density and kind filters, BEFORE the layout. Order: kinds → local graph → minimum mentions → leaves/isolated →
 * top-N by degree. A link survives only when both ends do. `focusId` is never dropped by a density filter.
 * Returns {nodes, links, shown, total, overBudget}.
 */
export function filterGraph(nodes, links, settings, focusId = null, budget = NODE_BUDGET.desktop) {
  const s = normalizeSettings(settings);
  let keep = new Set((nodes || []).filter(n => s.kinds[kindOf(n)] !== false).map(n => n.id));
  if (focusId) {
    const ego = egoNodes(focusId, links, s.depth);
    keep = new Set([...keep].filter(id => ego.has(id)));
  }
  const byId = new Map((nodes || []).map(n => [n.id, n]));
  if (s.minMentions > 1) {
    keep = new Set([...keep].filter(id => id === focusId || (byId.get(id).count || 0) >= s.minMentions));
  }
  const edges = (links || []).filter(l => keep.has(lid(l.source)) && keep.has(lid(l.target)));
  let deg = degreeMap([...keep].map(id => byId.get(id)), edges);
  if (s.hideIsolated) keep = new Set([...keep].filter(id => id === focusId || deg.get(id) > 0));
  if (s.hideLeaves) keep = new Set([...keep].filter(id => id === focusId || deg.get(id) > 1));
  let limit = s.topN > 0 ? s.topN : 0;
  const total = keep.size;
  const overBudget = total > budget;
  if (overBudget && (!limit || limit > budget)) limit = budget;     // above the budget a density filter is forced
  if (limit && keep.size > limit) {
    const e2 = edges.filter(l => keep.has(lid(l.source)) && keep.has(lid(l.target)));
    deg = degreeMap([...keep].map(id => byId.get(id)), e2);
    const ranked = [...keep].sort((a, b) => (deg.get(b) - deg.get(a)) || ((byId.get(b).count || 0) - (byId.get(a).count || 0))
      || String(byId.get(a).label ?? a).localeCompare(String(byId.get(b).label ?? b)));
    keep = new Set(ranked.slice(0, limit));
    if (focusId && byId.has(focusId)) keep.add(focusId);
  }
  const outNodes = (nodes || []).filter(n => keep.has(n.id));
  const outLinks = (links || []).filter(l => keep.has(lid(l.source)) && keep.has(lid(l.target)));
  return { nodes: outNodes, links: outLinks, shown: outNodes.length, total, overBudget };
}

/** Link distance and charge strength together, by preset and by size (a bigger graph needs more room). */
export function spreadParams(preset, n) {
  const f = SPREAD[preset] || 1;
  const r = Math.sqrt(Math.max(Number(n) || 0, 1));
  return { distance: Math.round(clamp(40 + 4 * r, 45, 90) * f), charge: -Math.round(clamp(40 + 4 * r, 45, 100) * f) };
}

/** Target vertical position of a kind's layer for the «Height» control; null when the control is 0 (free 3D). */
export function layerY(kind, gap) {
  if (!gap) return null;
  const i = LAYER_ORDER.indexOf(kind);
  const mid = (LAYER_ORDER.length - 1) / 2;
  return ((i < 0 ? mid : i) - mid) * gap;
}

/** Volume-ish size of a node (3d-force-graph `nodeVal`). */
export function nodeVal(node, degree, sizeBy, scale) {
  const base = sizeBy === 'uniform' ? 1
    : sizeBy === 'mentions' ? 1 + Math.sqrt(Math.max(node.count || 0, 0))
    : 1 + Math.sqrt(Math.max(degree || 0, 0));
  return Math.max(0.3, base * clamp(scale, 0.3, 3));
}

/**
 * Ids whose label is drawn, by mode. `importance`: the IMPORTANCE_BASE most connected nodes (ties: mentions, then label), widening
 * to IMPORTANCE_MAX as the camera comes close (`zoom` 0..1). A label for every node is a wall of text, not information, so
 * `always` is capped too. Returned in priority order (a Set keeps insertion order) so the caller can place the first ones first.
 */
export function labelIds(nodes, degree, mode, { zoom = 0, cap = 150 } = {}) {
  if (mode === 'never' || mode === 'hover') return new Set();
  const list = [...(nodes || [])].sort((a, b) => ((degree.get(b.id) || 0) - (degree.get(a.id) || 0))
    || ((b.count || 0) - (a.count || 0)) || String(a.label ?? a.id).localeCompare(String(b.label ?? b.id)));
  if (mode === 'always') return new Set(list.slice(0, cap).map(n => n.id));
  const n = Math.round(IMPORTANCE_BASE + (IMPORTANCE_MAX - IMPORTANCE_BASE) * clamp(zoom, 0, 1));
  return new Set(list.slice(0, Math.min(cap, n)).map(x => x.id));
}

/**
 * Greedy label placement: `cands` in priority order, each {id, x, y, w, h} (screen px, x/y = anchor, the box extends right and
 * is centred vertically). A candidate that overlaps one already accepted, or leaves the `W`x`H` stage, is dropped.
 * Returns the accepted ids in order. O(n*m) with n <= ~150: trivial per frame.
 */
export function placeLabels(cands, W, H, pad = 2) {
  const out = [];
  const boxes = [];
  for (const c of cands || []) {
    if (![c.x, c.y, c.w, c.h].every(Number.isFinite)) continue;
    const x0 = c.x, x1 = c.x + c.w, y0 = c.y - c.h / 2, y1 = c.y + c.h / 2;
    if (x0 < 0 || y0 < 0 || x1 > W || y1 > H) continue;
    if (boxes.some(b => x0 < b[2] + pad && x1 + pad > b[0] && y0 < b[3] + pad && y1 + pad > b[1])) continue;
    boxes.push([x0, y0, x1, y1]);
    out.push(c.id);
  }
  return out;
}

/**
 * Which nodes the «fit the view» camera frames. A few far outliers (isolated leaves pushed out by the repulsion) would make the
 * whole graph a speck in the middle of the screen, so the camera frames the nodes within `q` of the distance distribution from
 * the median centre and lets the stragglers sit off-screen until the person zooms out. Returns a Set of ids; empty input → empty.
 */
export function fitIds(points, q = 0.92) {
  const ok = (points || []).filter(p => [p.x, p.y, p.z].every(Number.isFinite));
  if (!ok.length) return new Set();
  const med = k => { const v = ok.map(p => p[k]).sort((a, b) => a - b); return v[Math.floor(v.length / 2)]; };
  const c = { x: med('x'), y: med('y'), z: med('z') };
  const d = ok.map(p => ({ id: p.id, d: Math.hypot(p.x - c.x, p.y - c.y, p.z - c.z) })).sort((a, b) => a.d - b.d);
  return new Set(d.slice(0, Math.max(1, Math.ceil(d.length * clamp(q, 0.5, 1)))).map(x => x.id));
}

/** Kinds present in a snapshot with their counts, for the tick boxes (a kind with 0 nodes is disabled). */
export function kindCounts(nodes) {
  const c = Object.fromEntries(KINDS.map(k => [k, 0]));
  for (const n of nodes || []) c[kindOf(n)]++;
  return c;
}

// ── the person's choice: 2D or 3D (SPEC 808.10) ───────────────────────────────────────

/**
 * What the Graph tab shows, given what the person chose and what this device can do. `settings.enabled` IS the preference
 * «Graph view: 2D / 3D» (the key `graph3d:settings:v1` is unchanged, so a device that saved «3D on» before keeps it).
 * `blocked`: a reason this SESSION already failed (library did not load, WebGL context lost): it sends the person to 2D with a
 * visible note but does NOT overwrite the preference, so the next visit tries 3D again.
 * Returns {view: '2d'|'3d', wanted: '2d'|'3d', reason: ''|'no-webgl'|'reduced-motion'|'phone-budget'|'context-lost'|'load-error', note: bool}.
 */
export function viewDecision(settings, env, blocked = '') {
  const wanted = settings && settings.enabled ? '3d' : '2d';
  if (wanted === '2d') return { view: '2d', wanted, reason: '', note: false };
  if (blocked) return { view: '2d', wanted, reason: blocked, note: true };
  const r = chooseRenderer(env);
  if (r.renderer === '2d') return { view: '2d', wanted, reason: r.reason, note: true };
  return { view: '3d', wanted, reason: '', note: false };
}

// ── positions of the 3D layout, kept per snapshot (SPEC 808.11) ───────────────────────

export const POS_PREFIX = 'graph3dpos:v1:';
/** Positions older or larger than this are not worth keeping: the layout is recomputed. ~45 bytes a node → ~360 KB at the cap. */
export const POS_MAX = 8000;
/** Fewer engine ticks than this means the layout was cut short (a slow GPU): it is shown, not saved. */
export const MIN_SAVE_TICKS = 250;
export const posKey = (user, hash) => `${POS_PREFIX}${user}:${hash || 'nohash'}`;
/** What changes where nodes go: the spacing preset and the layer gap (filters only change WHICH nodes are drawn). */
export const layoutSig = s => `${(s && s.spread) || 'normal'}|${(s && s.height) || 0}`;
const r1 = v => Math.round(v * 10) / 10;

/**
 * The payload to store: `nodes` carry x/y/z from the engine. Non-finite positions are dropped. Over `max`, the best
 * connected nodes (by `degree`, a Map) are kept. `prev` (an older payload of the SAME snapshot and layout) keeps the positions
 * of nodes that are filtered out right now, so toggling a filter back does not lose their place; the nodes on screen win.
 */
export function packPositions(nodes, hash, sig, { degree = null, prev = null, max = POS_MAX } = {}) {
  const p = {};
  const live = new Set();
  for (const n of nodes || []) {
    if (![n.x, n.y, n.z].every(Number.isFinite)) continue;
    p[n.id] = [r1(n.x), r1(n.y), r1(n.z)];
    live.add(n.id);
  }
  if (prev && prev.v === 1 && prev.hash === hash && prev.sig === sig && prev.p) {
    for (const [id, v] of Object.entries(prev.p)) if (!(id in p) && Object.keys(p).length < max) p[id] = v;
  }
  let ids = Object.keys(p);
  if (ids.length > max) {
    ids.sort((a, b) => (live.has(b) - live.has(a)) || ((degree?.get(b) || 0) - (degree?.get(a) || 0)));
    const keep = {};
    for (const id of ids.slice(0, max)) keep[id] = p[id];
    return { v: 1, hash, sig, n: max, p: keep };
  }
  return { v: 1, hash, sig, n: ids.length, p };
}

/**
 * What to do with a stored payload for the nodes about to be drawn. Wrong version, another snapshot (`hash`) or another
 * layout (`sig`) → `none` (the snapshot changing is what invalidates). Otherwise `pos`: id → [x,y,z]. `mode`: `static` when
 * every node has a place (the engine is not run: the view opens instantly and identical), `seed` when most do (the engine
 * runs from there, only the newcomers move far), `none` below that.
 */
export function restorePlan(payload, hash, sig, nodes, { staticAt = 0.98, seedAt = 0.5 } = {}) {
  const none = { mode: 'none', pos: new Map(), coverage: 0 };
  if (!payload || payload.v !== 1 || payload.hash !== hash || payload.sig !== sig || !payload.p || !nodes || !nodes.length) return none;
  const pos = new Map();
  for (const n of nodes) {
    const v = payload.p[n.id];
    if (Array.isArray(v) && v.length === 3 && v.every(Number.isFinite)) pos.set(n.id, v);
  }
  const coverage = pos.size / nodes.length;
  const mode = coverage >= staticAt ? 'static' : coverage >= seedAt ? 'seed' : 'none';
  return mode === 'none' ? none : { mode, pos, coverage };
}

/** Parse + validate a stored string; any garbage → null. */
export function parsePositions(text) {
  try {
    const o = JSON.parse(text || 'null');
    return o && o.v === 1 && o.p && typeof o.p === 'object' ? o : null;
  } catch { return null; }
}

/** Keys of OTHER snapshots of the same person (and any other person's, after a long time): a changed snapshot invalidates them. */
export function staleKeys(allKeys, keep) {
  return (allKeys || []).filter(k => k.startsWith(POS_PREFIX) && k !== keep);
}

export function loadPositions(storage, key) {
  try { return parsePositions(storage?.getItem(key)); } catch { return null; }
}
/** Writes the payload and drops every other snapshot's. Returns false when storage is absent/full (the view works without it). */
export function savePositions(storage, key, payload) {
  try {
    if (!storage) return false;
    const keys = [];
    for (let i = 0; i < storage.length; i++) keys.push(storage.key(i));
    for (const k of staleKeys(keys, key)) storage.removeItem(k);
    storage.setItem(key, JSON.stringify(payload));
    return true;
  } catch { return false; }
}

// ── the live pulse in the 3D scene (SPEC 221.9) ───────────────────────────────────────

/** Radius in px of a world-space sphere of radius `r` at distance `dist` from a perspective camera of vertical `fovDeg`. */
export function screenRadius(r, dist, fovDeg, viewH) {
  if (!(dist > 0) || !(viewH > 0)) return Math.max(1, r);
  const f = (viewH / 2) / Math.tan((clamp(fovDeg || 50, 10, 120) * Math.PI / 180) / 2);
  return Math.max(1, r * f / dist);
}

/** Scale and emissive intensity of a lit node's mesh: level 0..1 (the model's fade), score 0..1. 0 → exactly the resting look. */
export function glowStyle(level, score = 0.5, reduced = false) {
  const l = clamp(Number(level) || 0, 0, 1);
  if (l <= 0) return { scale: 1, emissive: 0 };
  const sc = clamp(Number(score) || 0, 0, 1);
  return { scale: 1 + (reduced ? 0.35 : 1.1) * l * (0.6 + 0.4 * sc), emissive: l };
}
