// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), command palette model. Pure: `rank(items, query)` orders the commands, the DOM part
 * lives in `shell.js`. An item is `{ id, label, hint?, keywords?, group? }`.
 */

const norm = s => String(s || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');

/** Score of one item for a query: 0 = no match. Whole-word prefix beats prefix beats substring beats in-order letters. */
export function score(item, query) {
  const q = norm(query).trim();
  if (!q) return 1;
  const label = norm(item.label);
  const hay = label + ' ' + norm(item.keywords || '');
  if (label === q) return 100;
  if (label.startsWith(q)) return 80;
  if (hay.split(/\s+/).some(w => w.startsWith(q))) return 60;
  if (hay.includes(q)) return 40;
  let i = 0;
  for (const c of label) if (c === q[i]) i++;
  return i === q.length ? 10 : 0;
}

/** The matching items, best first (ties keep the given order). */
export function rank(items, query) {
  return (items || [])
    .map((item, i) => ({ item, i, s: score(item, query) }))
    .filter(x => x.s > 0)
    .sort((a, b) => b.s - a.s || a.i - b.i)
    .map(x => x.item);
}

/** Moves the highlighted row with wrap-around: `move(2, 5, 1)` → 3, `move(4, 5, 1)` → 0. */
export function move(index, count, delta) {
  if (!count) return 0;
  return (((index + delta) % count) + count) % count;
}
