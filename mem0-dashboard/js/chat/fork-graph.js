// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The fork graph of a project (SPEC §87): drawing and search. No imports, no
 * library: the server lays the graph out (lanes and, per row, the segments
 * that cross it), this module turns rows into one SVG and a list of rows.
 * Tested on its own (tests/fork-graph.test.mjs).
 *
 * A row: {sha, short, lane, segs: [[x1, y1, x2, y2, colour]], parents, author,
 *         time, subject, colour, wip, changes, labels: [{kind, name, fork,
 *         state, colour, pr, dirty, stacked_on}]}
 * x is a lane, y is 0 (top of the row), 1 (the node) or 2 (bottom).
 */

export const ROW_H = 30;
export const LANE_W = 16;
export const PALETTE = 8;           // colour classes fg-c0 … fg-c7 (css/components.css)
const R = 4.5;

const X = lane => lane * LANE_W + LANE_W / 2;
const Y = (row, y) => row * ROW_H + (y * ROW_H) / 2;
export const colourClass = c => `fg-c${Math.abs(Number(c) || 0) % PALETTE}`;

/** The SVG path of one segment: straight down, or a smooth S between lanes. */
export function segPath(row, seg) {
  const [x1, y1, x2, y2] = seg;
  const ax = X(x1), ay = Y(row, y1), bx = X(x2), by = Y(row, y2);
  if (ax === bx) return `M${ax} ${ay}V${by}`;
  const my = (ay + by) / 2;
  return `M${ax} ${ay}C${ax} ${my} ${bx} ${my} ${bx} ${by}`;
}

/** Width in px of the lanes column. */
export const lanesWidth = lanes => Math.max(1, Number(lanes) || 1) * LANE_W + 4;

/**
 * The whole graph as one SVG (markup: every value is a number or a fixed
 * class). `hits`: a Set of row indexes that match the search (others dimmed),
 * or null; `sel`: the selected row.
 */
export function svgHtml(rows, lanes, { hits = null, sel = -1 } = {}) {
  const w = lanesWidth(lanes);
  const h = Math.max(ROW_H, rows.length * ROW_H);
  const lines = [];
  const nodes = [];
  rows.forEach((r, i) => {
    const dim = hits && !hits.has(i) ? ' fg-dim' : '';
    for (const s of r.segs || []) {
      lines.push(`<path class="fg-line ${String(colourClass(s[4]) + dim)}" d="${String(segPath(i, s))}"/>`);
    }
    const cx = X(r.lane), cy = Y(i, 1);
    const cls = `fg-node ${colourClass(r.colour)}${r.wip ? ' fg-wip' : ''}${(r.labels || []).length ? ' fg-head' : ''}${i === sel ? ' fg-sel' : ''}${dim}`;
    const rad = r.wip ? R + 0.5 : (r.labels || []).length ? R + 1 : R;
    nodes.push(`<circle class="${String(cls)}" cx="${Number(cx)}" cy="${Number(cy)}" r="${Number(rad)}"/>`);
  });
  const linesHtml = lines.join('');
  const nodesHtml = nodes.join('');
  return `<svg class="fg-svg" width="${Number(w)}" height="${Number(h)}" viewBox="0 0 ${Number(w)} ${Number(h)}" aria-hidden="true">${linesHtml}${nodesHtml}</svg>`;
}

/** Rows matching a search: subject, author, commit id prefix, branch or folder name. */
export function search(rows, query) {
  const q = String(query || '').trim().toLowerCase();
  if (!q) return null;
  const hits = new Set();
  rows.forEach((r, i) => {
    const hay = [r.subject, r.author, r.sha, ...(r.labels || []).flatMap(l => [l.name, l.fork])]
      .filter(Boolean).join(' ').toLowerCase();
    if (hay.includes(q)) hits.add(i);
  });
  return hits;
}

/** The branches in the legend: the default one first, then the forks, each once. */
export function legend(rows) {
  const seen = new Map();
  for (const r of rows || []) {
    for (const l of r.labels || []) if (!seen.has(l.name)) seen.set(l.name, l);
  }
  return [...seen.values()].sort((a, b) => (a.kind === 'default' ? -1 : b.kind === 'default' ? 1 : 0));
}

/** The forks built on another fork: [{branch, on}] (the «fork on fork» lines). */
export function stacks(forks) {
  return (forks || []).filter(f => f.stacked_on).map(f => ({ branch: f.branch, on: f.stacked_on }));
}

/** `active,merged` for the query, from the filter's checkboxes. */
export const includeParam = set => ['active', 'merged', 'abandoned'].filter(s => set.has(s)).join(',');

/** The fork a row heads (its first fork label), or null. */
export function forkOf(row, forks) {
  const l = (row && row.labels || []).find(x => x.kind === 'fork');
  if (!l) return null;
  return (forks || []).find(f => f.branch === l.name) || { branch: l.name, path: l.fork, state: l.state };
}

/** A commit id the server accepts (the WIP rows have none). */
export const isCommit = row => !!row && !row.wip && /^[0-9a-f]{7,40}$/i.test(row.sha || '');

/** +12 −3 of a file, or ''. */
export function fileDelta(f) {
  if (f.added == null && f.removed == null) return '';
  return `+${f.added || 0} −${f.removed || 0}`;
}
