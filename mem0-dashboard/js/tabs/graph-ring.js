// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Grafo — the ego ring of the redesign (DESIGN.md §4 «Grafo»: «a centred
 * entity with neighbours on a ring»). Pure rules, tested in
 * tests/graph-ring.test.mjs. No imports, no DOM.
 *
 * The snapshot is `{nodes: [{id, label, type, count}], links: [{source,
 * target, weight}]}`; before D3 runs, source/target are node ids, after it
 * they are node objects — both are read.
 */

const lid = x => (x && typeof x === 'object') ? x.id : x;

/** The entity to start from: the most mentioned one (ties: by label). */
export function topEntity(nodes) {
  let best = null;
  for (const nd of nodes || []) {
    if (!best || (nd.count || 0) > (best.count || 0)
        || ((nd.count || 0) === (best.count || 0) && String(nd.label) < String(best.label))) best = nd;
  }
  return best;
}

/** Nodes per type, most frequent first: `[[type, count]]`. */
export function typeCounts(nodes) {
  const m = new Map();
  for (const nd of nodes || []) {
    const ty = nd.type || 'Entity';
    m.set(ty, (m.get(ty) || 0) + 1);
  }
  return [...m.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

/**
 * The direct neighbours of `rootId`, strongest link first (then the more
 * mentioned), each once: `[{node, weight}]`. `type` keeps only that type.
 * Returns `{shown, total}`: `shown` holds at most `max`, `total` says how
 * many there are — the ring never pretends to be the whole neighbourhood.
 */
export function neighbours(snapshot, rootId, { max = 12, type = null } = {}) {
  const byId = new Map((snapshot?.nodes || []).map(nd => [nd.id, nd]));
  const w = new Map();
  for (const l of snapshot?.links || []) {
    const s = lid(l.source), tg = lid(l.target);
    const other = s === rootId ? tg : (tg === rootId ? s : null);
    if (other == null || other === rootId) continue;
    w.set(other, Math.max(w.get(other) || 0, Number(l.weight) || 0));
  }
  let list = [...w.entries()].map(([id, weight]) => ({ node: byId.get(id), weight }))
    .filter(x => x.node && (!type || (x.node.type || 'Entity') === type));
  list.sort((a, b) => b.weight - a.weight || (b.node.count || 0) - (a.node.count || 0)
    || String(a.node.label).localeCompare(String(b.node.label)));
  return { shown: list.slice(0, max), total: list.length };
}

/**
 * `n` points on a circle, as percentages of a square box (centre 50/50),
 * starting at the top and going clockwise: `[{x, y}]`. `r` is the radius in
 * percent of the box side.
 */
export function ringPoints(n, r = 38) {
  const out = [];
  for (let i = 0; i < n; i++) {
    const a = -Math.PI / 2 + (2 * Math.PI * i) / Math.max(n, 1);
    out.push({ x: +(50 + r * Math.cos(a)).toFixed(2), y: +(50 + r * Math.sin(a)).toFixed(2) });
  }
  return out;
}
