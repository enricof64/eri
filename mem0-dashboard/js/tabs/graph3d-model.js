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
/** Interactive up to this many visible nodes; above it the panel forces a density filter (SPEC 808.5, to be measured). */
export const NODE_BUDGET = { desktop: 5000, phone: 600 };
export const SETTINGS_KEY = 'graph3d:settings:v1';

export const DEFAULTS = Object.freeze({
  enabled: false,           // 2D stays the default until the 3D view is accepted
  spread: 'normal',
  height: 0,                // 0 = free 3D; 1..100 = gap between the layers of the kinds
  sizeBy: 'degree',
  sizeScale: 1,
  labels: 'importance',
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
    minMentions: Math.round(clamp(num(r.minMentions, 1), 1, 15)),
    topN: Math.round(clamp(num(r.topN, 0), 0, 5000)),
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

export const budgetFor = env => (env && env.phone ? NODE_BUDGET.phone : NODE_BUDGET.desktop);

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
 * Ids whose label is drawn, by mode. `importance`: the top share by degree (ties: mentions, then label), and more as the
 * camera comes close (`zoom` 0..1 widens the share). `always` is capped: a thousand overlapping words are not labels.
 */
export function labelIds(nodes, degree, mode, { zoom = 0, cap = 300 } = {}) {
  if (mode === 'never' || mode === 'hover') return new Set();
  const list = [...(nodes || [])].sort((a, b) => ((degree.get(b.id) || 0) - (degree.get(a.id) || 0))
    || ((b.count || 0) - (a.count || 0)) || String(a.label ?? a.id).localeCompare(String(b.label ?? b.id)));
  if (mode === 'always') return new Set(list.slice(0, cap).map(n => n.id));
  const share = clamp(0.08 + 0.5 * clamp(zoom, 0, 1), 0.08, 0.6);
  return new Set(list.slice(0, Math.min(cap, Math.max(12, Math.ceil(list.length * share)))).map(n => n.id));
}

/** Kinds present in a snapshot with their counts, for the tick boxes (a kind with 0 nodes is disabled). */
export function kindCounts(nodes) {
  const c = Object.fromEntries(KINDS.map(k => [k, 0]));
  for (const n of nodes || []) c[kindOf(n)]++;
  return c;
}
