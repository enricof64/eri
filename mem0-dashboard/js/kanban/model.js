// SPDX-License-Identifier: AGPL-3.0-only
// ERI Board — the pure part (SPEC §778.2). No DOM, no network. The same functions exist in Python
// (packages/brain_core/scopes/board.py) and Kotlin (core:kanban); shared/board-golden/board.jsonl is
// read by all of them, so they cannot drift.

export const DIGITS = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz';
export const MAX_RANK_LEN = 32;

export class BoardError extends Error {}

function mid(a, b) {
  if (b !== null) {
    let n = 0;
    while ((n < a.length ? a[n] : '0') === (n < b.length ? b[n] : '')) n++;
    if (n > 0) return b.slice(0, n) + mid(a.slice(n), b.slice(n));
  }
  const da = a ? DIGITS.indexOf(a[0]) : 0;
  const db = b !== null ? DIGITS.indexOf(b[0]) : DIGITS.length;
  if (db - da > 1) return DIGITS[Math.floor((da + db + 1) / 2)];
  if (b !== null && b.length > 1) return b.slice(0, 1);
  return DIGITS[da] + mid(a.slice(1), null);
}

/** A rank strictly between `lo` and `hi` (null / '' = open end). */
export function rankBetween(lo, hi) {
  const a = lo || '';
  const b = hi || null;
  if (b !== null && a >= b) throw new BoardError('rank neighbours out of order');
  if (a.endsWith('0') || (b !== null && b.endsWith('0'))) throw new BoardError('a rank never ends with the zero digit');
  return mid(a, b);
}

/** `n` evenly spaced, increasing, fixed-width ranks (digits 1..61: never ends with the zero digit). */
export function spread(n) {
  const base = DIGITS.length - 1;
  let width = 1;
  while (base ** width <= n) width++;
  const out = [];
  for (let i = 0; i < n; i++) {
    let x = i; const chars = [];
    for (let k = 0; k < width; k++) { chars.push(DIGITS[1 + (x % base)]); x = Math.floor(x / base); }
    out.push(chars.reverse().join(''));
  }
  return out;
}

const byStr = (f, desc) => (x, y) => { const p = String(f(x)); const q = String(f(y)); return p === q ? 0 : (p < q ? -1 : 1) * (desc ? -1 : 1); };

/** Ranked cards by rank, then unranked newest-updated first; ties by id. */
export function displayOrder(cards) {
  let cs = [...cards].sort(byStr(c => c.id));
  cs = cs.sort(byStr(c => c.updated || '', true));
  const ranked = c => (c.rank === null || c.rank === undefined ? 1 : 0);
  return cs.sort((x, y) => ranked(x) - ranked(y) || byStr(c => c.rank || '')(x, y));
}

/** Where `moving` lands in `column`; returns {rank, rewrites} (rewrites: other cards' new ranks). */
export function planMove(column, moving, before = null, after = null) {
  const others = displayOrder(column).filter(c => c.id !== moving);
  const ids = others.map(c => c.id);
  for (const r of [before, after]) if (r !== null && r !== undefined && !ids.includes(r)) throw new BoardError('neighbour not in the target column');
  if (before != null && after != null && ids.indexOf(after) >= ids.indexOf(before)) throw new BoardError('after must come before `before`');
  let rewrites = {};
  const ranks = Object.fromEntries(others.map(c => [c.id, c.rank ?? null]));
  if (Object.values(ranks).some(r => r === null)) {
    const fresh = spread(ids.length + 1);
    ids.forEach((id, i) => { ranks[id] = fresh[i]; rewrites[id] = fresh[i]; });
  }
  let i;
  if (before != null) i = ids.indexOf(before);
  else if (after != null) i = ids.indexOf(after) + 1;
  else i = ids.length;
  const lo = i > 0 ? ranks[ids[i - 1]] : null;
  const hi = i < ids.length ? ranks[ids[i]] : null;
  // two moves racing on the same neighbours can leave equal ranks: rebalance instead of refusing for ever
  let rank = (lo === null || hi === null || lo < hi) ? rankBetween(lo, hi) : null;
  if (rank === null || rank.length > MAX_RANK_LEN) {
    const fresh = spread(ids.length + 1);
    const order = [...ids.slice(0, i), moving, ...ids.slice(i)];
    const full = Object.fromEntries(order.map((id, k) => [id, fresh[k]]));
    rank = full[moving]; delete full[moving]; rewrites = full;
  }
  return { rank, rewrites };
}

/** Apply a Delta to `{id: card}`. Idempotent; returns {cards, resync}. */
export function reduceDelta(cards, delta) {
  const out = { ...cards };
  for (const c of delta.cards || []) {
    const cur = out[c.id];
    if (!cur || String(c.updated || '') >= String(cur.updated || '')) out[c.id] = c;
  }
  for (const id of delta.removed || []) delete out[id];
  let resync = false;
  if (delta.order !== null && delta.order !== undefined) {
    const keep = new Set(delta.order);
    for (const id of Object.keys(out)) if (!keep.has(id)) delete out[id];
    resync = [...keep].some(id => !(id in out));
  }
  return { cards: out, resync };
}

/** Workflow statuses -> columns (a cancelled one is flagged `archived`). */
export function columns(statuses) {
  return statuses.map(s => ({ key: s.id, label: s.name, category: s.category, archived: s.category === 'cancelled', wip: null }));
}

// ── what the screens need on top of the contract ─────────────────────────────

/** `{columnKey: [card…]}` in display order, for the visible columns plus the archived strip. */
export function grouped(board) {
  const by = {};
  for (const c of board.columns || []) by[c.key] = [];
  for (const c of Object.values(board.cardsById || {})) (by[c.column] || (by[c.column] = [])).push(c);
  for (const k of Object.keys(by)) by[k] = displayOrder(by[k]);
  return by;
}

/** The neighbours for dropping a card at `index` of column `key` (index counts the column WITHOUT the moving card). */
export function neighboursAt(cards, moving, index) {
  const others = cards.filter(c => c.id !== moving);
  const i = Math.max(0, Math.min(index, others.length));
  return { before: i < others.length ? others[i].id : null, after: null };
}

/** An optimistic local move: the card in its new column and rank (rewrites applied). */
export function applyLocalMove(cardsById, id, status, plan, now = new Date().toISOString()) {
  const out = { ...cardsById };
  for (const [oid, rk] of Object.entries(plan.rewrites || {})) if (out[oid]) out[oid] = { ...out[oid], rank: rk };
  if (out[id]) out[id] = { ...out[id], column: status, rank: plan.rank, updated: now };
  return out;
}

/** «ERI · lavora» etc: the chip text key and tone of a card's executor, or null. */
export function executorChip(card) {
  const e = card && card.executor;
  if (!e) return null;
  return { key: e.state === 'assigned' ? 'kanban.executor.assigned' : 'kanban.executor.linked', label: e.label || 'ERI' };
}

/** A card's open blockers (the ⛔ marker). */
export const openBlockers = card => (card.blocked_by || []).filter(b => b.open).map(b => b.ref);

/** Done/total for the progress bar under the title. */
export function progress(board) {
  const p = board.progress || { done: 0, total: 0 };
  return { done: p.done, total: p.total, pct: p.total ? Math.round((100 * p.done) / p.total) : 0 };
}

/** Phone: which single column a narrow screen shows first (the first non-empty visible one). */
export function firstColumn(board, by) {
  const cols = (board.columns || []).filter(c => !c.archived);
  return (cols.find(c => (by[c.key] || []).length) || cols[0] || {}).key || '';
}
