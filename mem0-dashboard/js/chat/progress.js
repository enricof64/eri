// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Live progress list (SPEC §312.5b): the generic «a list with the status of each item» card
 * a tool declares with `display: {type: "progress_list", title, items: [{id, label, sublabel?,
 * status, detail?, progress?}], summary?}`. Pure: no DOM, tested in node
 * (mem0-dashboard/tests/progress.test.mjs). The HTML is built in `progress-ui.js`.
 *
 * Closed status vocabulary; an unknown status is `queued`. Active states loop while they last,
 * settled states animate once (when the row ENTERS the state) and stop.
 */

export const STATUSES = ['queued', 'searching', 'found', 'not_found', 'downloading', 'importing',
  'done', 'failed', 'skipped', 'needs_action'];
export const ACTIVE = ['searching', 'downloading', 'importing'];
/** Attention rows come first, in this order. */
export const ATTENTION = ['failed', 'needs_action', 'not_found'];
export const COLLAPSE_AFTER = 8;
export const ANIMATIONS = ['playful', 'calm', 'off'];

/** A sanitized list, or null when it is not a progress list. */
export function cleanList(d) {
  if (!d || typeof d !== 'object' || d.type !== 'progress_list' || !Array.isArray(d.items)) return null;
  const seen = new Set();
  const items = [];
  d.items.slice(0, 200).forEach((it, i) => {
    if (!it || typeof it !== 'object') return;
    const id = String(it.id ?? i).slice(0, 64) || String(i);
    if (seen.has(id)) return;
    seen.add(id);
    const pr = Number(it.progress);
    items.push({
      id, label: String(it.label || '').slice(0, 120),
      sublabel: it.sublabel ? String(it.sublabel).slice(0, 120) : '',
      detail: it.detail ? String(it.detail).slice(0, 300) : '',
      status: STATUSES.includes(it.status) ? it.status : 'queued',
      progress: Number.isFinite(pr) && it.progress !== null && it.progress !== '' ? Math.max(0, Math.min(1, pr)) : null,
    });
  });
  return { title: String(d.title || '').slice(0, 120), summary: String(d.summary || '').slice(0, 300), items };
}

/** The chips, zero counts hidden, in the contract's order: `[{key, n}]`. */
export function counters(items) {
  const c = {};
  for (const it of items) c[it.status] = (c[it.status] || 0) + 1;
  const prog = (c.searching || 0) + (c.downloading || 0) + (c.importing || 0) + (c.found || 0);
  const all = [['done', c.done || 0], ['progress', prog], ['queued', c.queued || 0], ['not_found', c.not_found || 0],
    ['needs_action', c.needs_action || 0], ['failed', c.failed || 0], ['skipped', c.skipped || 0]];
  return all.filter(([, n]) => n > 0).map(([key, n]) => ({ key, n }));
}

/** No item is queued or active any more. */
export function finished(items) {
  return items.length > 0 && items.every(it => !['queued', ...ACTIVE, 'found'].includes(it.status));
}

/** «9 of 15 done» numbers for the footer: `{done, total, review, finished}`. */
export function footer(items) {
  const done = items.filter(i => i.status === 'done').length;
  const review = items.filter(i => ATTENTION.includes(i.status)).length;
  return { done, total: items.length, review, finished: finished(items) };
}

/** Attention rows first (failed, needs_action, not_found), then the tool's own order. */
export function ordered(items) {
  const rank = s => { const i = ATTENTION.indexOf(s); return i < 0 ? ATTENTION.length : i; };
  return items.map((it, i) => [it, i]).sort((a, b) => (rank(a[0].status) - rank(b[0].status)) || (a[1] - b[1])).map(x => x[0]);
}

/** The rows to draw: all when expanded or short; else the first COLLAPSE_AFTER. */
export function visible(items, expanded) {
  const list = ordered(items);
  return expanded || list.length <= COLLAPSE_AFTER ? list : list.slice(0, COLLAPSE_AFTER);
}

/** ids whose status changed since `prev` (`Map id -> status`): their settled animation plays ONCE. */
export function changed(prev, items) {
  const out = new Set();
  if (!(prev instanceof Map) || !prev.size) return out;        // first render (reload, history): static
  for (const it of items) if (prev.get(it.id) !== it.status) out.add(it.id);
  return out;
}

export function snapshot(items) { return new Map(items.map(it => [it.id, it.status])); }

/** The animation mode in force: `prefers-reduced-motion` wins and forces `off`. */
export function motion(pref, reducedMotion) {
  if (reducedMotion) return 'off';
  return ANIMATIONS.includes(pref) ? pref : 'playful';
}

/** Text of a row's state: the percentage while downloading, else the status word's key. */
export function stateText(it) {
  if (it.status === 'downloading' && it.progress !== null) return { pct: Math.round(it.progress * 100) };
  return { key: it.status };
}

/** The sentence the polite live region announces: changes when the counters change, not per tick. */
export function liveKey(items) {
  const c = counters(items);
  return c.map(x => `${x.key}:${x.n}`).join('|');
}
