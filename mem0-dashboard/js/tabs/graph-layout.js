// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Graph layout helpers: pure functions for D3 force-directed graphs.
 * No imports, no DOM. Used by js/tabs/grafo.js.
 *
 * Computes force parameters, bounding boxes, fit-to-view transforms,
 * and label visibility rules based on graph topology and viewport size.
 */

/** Clamp a value to [lo, hi]. */
function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

/**
 * Force parameters by visible node count. A small graph stays compact (the old
 * fixed -280/100 suited ~30 nodes); a big one gets more repulsion and longer
 * links so clusters do not pile up — the fit then zooms out to show it all.
 * Overlap is handled by collide: each node's radius plus room for its label.
 * @param {number} n - number of visible nodes
 * @returns {{charge: number, distance: number, collide: number}}
 */
export function forceParams(n) {
  const r = Math.sqrt(Math.max(Number(n) || 0, 1));
  return {
    charge: -Math.round(clamp(180 + 20 * r, 200, 450)),
    distance: Math.round(clamp(60 + 6 * r, 70, 130)),
    collide: 22,
  };
}

/**
 * Bounding box of nodes with finite x,y coordinates, each node expanded by radius + pad.
 * @param {Array} nodes - array of {x, y, r: radius}
 * @param {number} pad - extra padding around each node (default 0)
 * @returns {{x0, y0, x1, y1} | null} bounding box, or null if no finite nodes
 */
export function bounds(nodes, pad = 0) {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const nd of nodes || []) {
    if (typeof nd.x !== 'number' || typeof nd.y !== 'number' || !isFinite(nd.x) || !isFinite(nd.y)) continue;
    const r = (nd.r || 0) + pad;
    x0 = Math.min(x0, nd.x - r);
    y0 = Math.min(y0, nd.y - r);
    x1 = Math.max(x1, nd.x + r);
    y1 = Math.max(y1, nd.y + r);
  }
  return isFinite(x0) ? { x0, y0, x1, y1 } : null;
}

/**
 * Transform to fit box b into viewport (W×H) with margins, respecting zoom clamps.
 * Centers the box and maintains aspect ratio.
 * @param {object} b - bounding box {x0, y0, x1, y1}, or null
 * @param {number} W - viewport width
 * @param {number} H - viewport height
 * @param {object} opts - { margin = 40, minK = 0.1, maxK = 1.6 }
 * @returns {{k: number, x: number, y: number}}
 */
export function fitTransform(b, W, H, { margin = 40, minK = 0.1, maxK = 1.6 } = {}) {
  if (!b || W <= 0 || H <= 0) return { k: 1, x: 0, y: 0 };

  const bw = Math.max(1, b.x1 - b.x0);
  const bh = Math.max(1, b.y1 - b.y0);
  const m = 2 * margin;
  const k = clamp(Math.min((W - m) / bw, (H - m) / bh), minK, maxK);
  const x = W / 2 - k * (b.x0 + b.x1) / 2;
  const y = H / 2 - k * (b.y0 + b.y1) / 2;
  return { k, x, y };
}

/**
 * Node IDs whose labels are always shown (not hidden at low zoom).
 * @param {Array} nodes - array of {id, ...}
 * @param {Array} links - array of {source, target, ...}; source/target may be ids (string) or objects {id}
 * @param {object} opts - { allBelow = 30, share = 0.12, min = 12 }
 * @returns {Set<string>} set of node ids to always show labels for
 */
export function labelIds(nodes, links, { allBelow = 30, share = 0.12, min = 12 } = {}) {
  const nids = new Set((nodes || []).map(nd => nd.id));
  if (nids.size <= allBelow) return nids;

  // Build degree map: count neighbours per node
  const degree = new Map(Array.from(nids, id => [id, 0]));
  for (const link of links || []) {
    const s = link.source && typeof link.source === 'object' ? link.source.id : link.source;
    const t = link.target && typeof link.target === 'object' ? link.target.id : link.target;
    if (degree.has(s)) degree.set(s, degree.get(s) + 1);
    if (degree.has(t)) degree.set(t, degree.get(t) + 1);
  }

  // Top max(min, ceil(n*share)) by degree; ties: more mentions, then label
  const n = nids.size;
  const keep = Math.max(min, Math.ceil(n * share));
  const byId = new Map((nodes || []).map(nd => [nd.id, nd]));
  const sorted = [...degree.entries()]
    .sort((a, b) => b[1] - a[1]
      || (byId.get(b[0]).count || 0) - (byId.get(a[0]).count || 0)
      || String(byId.get(a[0]).label ?? a[0]).localeCompare(String(byId.get(b[0]).label ?? b[0])))
    .slice(0, keep)
    .map(([id]) => id);
  return new Set(sorted);
}

/** Zoom scale at which all labels become visible (CSS: graph-zoomed class). */
export const LABEL_ZOOM = 1.4;
