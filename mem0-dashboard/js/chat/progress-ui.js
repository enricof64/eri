// SPDX-License-Identifier: AGPL-3.0-only
/**
 * HTML of the live progress list (SPEC §312.5b). Markup only: the model is progress.js. Every icon
 * is a small inline SVG animated by CSS (css/chat-progress.css) — no library, no script.
 * `deps` = { t, escHtml } (passed by the page: this module stays free of DOM imports).
 */
import * as P from './progress.js';

const ICONS = {
  queued: '<svg viewBox="0 0 18 18"><circle cx="9" cy="9" r="6.5"/><path d="M9 5.5V9l2.3 1.4"/></svg>',
  searching: '<svg viewBox="0 0 18 18"><g class="lens"><circle cx="8" cy="8" r="4.6"/><path d="M11.4 11.4L15 15"/></g></svg>',
  found: '<svg viewBox="0 0 18 18"><path d="M4 9.5l3.2 3.2L14 5.6"/></svg>',
  not_found: '<svg viewBox="0 0 18 18"><path d="M6.6 6.8a2.5 2.5 0 1 1 3.6 2.2c-.8.5-1.2.9-1.2 1.8"/><path d="M9 13.6v.1"/></svg>',
  downloading: '<svg viewBox="0 0 18 18"><path d="M9 3.5v8"/><path d="M5.6 8.4L9 11.8l3.4-3.4"/><path d="M4 14.5h10"/></svg>',
  importing: '<svg viewBox="0 0 18 18"><rect class="pg" x="3" y="4" width="3.4" height="10" rx="1"/><rect class="pg" x="7.3" y="4" width="3.4" height="10" rx="1"/><rect class="pg" x="11.6" y="4" width="3.4" height="10" rx="1"/></svg>',
  done: '<svg viewBox="0 0 18 18"><path d="M3.6 9.4l3.5 3.5 7.3-7.6"/></svg>',
  failed: '<svg viewBox="0 0 18 18"><path d="M5 5l8 8M13 5l-8 8"/></svg>',
  skipped: '<svg viewBox="0 0 18 18"><path d="M4.5 9h9"/></svg>',
  needs_action: '<svg viewBox="0 0 18 18"><path d="M9 4.2v6"/><path d="M9 13.4v.1"/></svg>',
};

export function statusIconHtml(status) { return ICONS[status] || ICONS.queued; }

const CHIP_CLASS = { done: 'done', progress: 'act', queued: '', not_found: 'warn', needs_action: 'warn', failed: 'bad', skipped: '' };

/**
 * `list` = a cleaned list (progress.cleanList), `o` = { key, expanded, prev (Map), mode, techOpen,
 * raw }. Returns the card's HTML. The only dynamic text goes through `escHtml`.
 */
export function progressListHtml(list, o, deps) {
  const { t, escHtml } = deps;
  const items = list.items;
  const rows = P.visible(items, o.expanded);
  const fresh = P.changed(o.prev, items);
  const chipsHtml = P.counters(items).map(c => `<span class="chat-pl-chip chat-pl-chip--${escHtml(CHIP_CLASS[c.key])}"><i></i>${escHtml(t(`tab.chat.progress.counter.${c.key}`, { count: c.n, n: c.n }))}</span>`).join('');
  const rowHtml = rows.map(it => {
    const st = P.stateText(it);
    const stateLabel = st.pct !== undefined ? `${st.pct}%` : t(`tab.chat.progress.status.${st.key}`);
    const attnHtml = it.status === 'failed' ? ' chat-pl-row--fail' : (it.status === 'needs_action' || it.status === 'not_found') ? ' chat-pl-row--attn' : '';
    const newHtml = fresh.has(it.id) ? ' is-new' : '';
    const iconHtml = ICONS[it.status];
    const barHtml = it.status === 'downloading' && it.progress !== null
      ? `<div class="chat-pl-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${escHtml(Math.round(it.progress * 100))}" aria-label="${escHtml(it.label)}"><div style="width:${escHtml(Math.round(it.progress * 100))}%"></div></div>` : '';
    const sub = it.detail || it.sublabel;
    return `<li class="chat-pl-row chat-pl-s-${escHtml(it.status)}${attnHtml}${newHtml}">
      <span class="chat-pl-ic" aria-hidden="true">${iconHtml}</span>
      <div class="chat-pl-lab"><b>${escHtml(it.label)}</b>${sub ? `<small>${escHtml(sub)}</small>` : ''}</div>
      <span class="chat-pl-state">${escHtml(stateLabel)}</span>${barHtml}</li>`;
  }).join('');
  const moreHtml = items.length > P.COLLAPSE_AFTER
    ? `<div class="chat-pl-more"><button type="button" data-pl-toggle="${escHtml(o.key)}" aria-expanded="${o.expanded ? 'true' : 'false'}">${escHtml(o.expanded
      ? t('tab.chat.progress.less') : t('tab.chat.progress.more', { n: items.length - P.COLLAPSE_AFTER }))}</button></div>` : '';
  const f = P.footer(items);
  const foot = t(f.finished ? 'tab.chat.progress.footer_done' : 'tab.chat.progress.footer_running', { done: f.done, total: f.total })
    + (f.finished && f.review ? ` · ${t('tab.chat.progress.review', { n: f.review })}` : '');
  const techHtml = o.raw ? `<details class="chat-pl-tech" data-step-key="${escHtml(o.key)}:tech"${o.techOpen ? ' open' : ''}><summary>${escHtml(t('tab.chat.progress.tech'))}</summary><pre>${escHtml(o.raw)}</pre></details>` : '';
  return `<section class="chat-pl" data-anim="${escHtml(o.mode)}" aria-label="${escHtml(list.title || t('tab.chat.progress.label'))}">
    <header class="chat-pl-head"><strong>${escHtml(list.title || t('tab.chat.progress.label'))}</strong>${list.summary ? `<small>${escHtml(list.summary)}</small>` : ''}</header>
    <div class="chat-pl-chips">${chipsHtml}</div>
    <span class="visually-hidden" role="status" aria-live="polite" data-pl-live>${escHtml(foot)}</span>
    <ul class="chat-pl-rows">${rowHtml}</ul>${moreHtml}
    <footer class="chat-pl-foot"><span>${escHtml(foot)}</span>${techHtml}</footer></section>`;
}
