// SPDX-License-Identifier: MPL-2.0
/**
 * The assets block of a project page (SPEC 922.6): a project may link Finance assets (link kind `finance_asset`). Each link is resolved through the
 * CALLER's own identity by the finance service (`assets/resolve`): an asset of theirs shows its name and category (never a value); anything else,
 * a stranger's asset or one that is gone, reads «unavailable», so the page reveals nothing but the fact of a link. Nothing is drawn when the
 * project has no such link, or when the server has no assets (the call fails: the block hides itself).
 */
import { escHtml } from './esc.js';
import { viewPath } from './contract.js';

const MAX = 20;

/** The asset ids a project links, in order, without duplicates. */
export function assetRefs(project) {
  const seen = new Set();
  for (const l of (project && project.links) || []) if (l && l.kind === 'finance_asset' && l.ref) seen.add(String(l.ref));
  return [...seen].slice(0, MAX);
}

/** Pure markup. `resolved` = the `assets` map of `assets/resolve`; `t(key)` the page's translator. */
export function renderProjectAssets(refs, resolved, t) {
  if (!refs.length) return '';
  const row = id => {
    const a = (resolved || {})[id];
    return a && a.available
      ? `<div class="wk-row wk-row--static"><span>${escHtml(a.name)}</span><span class="wk-muted">${escHtml(t(`finance.as.cat.${a.category}`))}</span></div>`
      : `<div class="wk-row wk-row--static"><span class="wk-muted">${escHtml(t('finance.as.proj.hidden'))}</span></div>`;
  };
  return `<div class="wk-list" data-passets-list aria-label="${escHtml(t('finance.as.proj.title'))}">${String(refs.map(row).join(''))}</div>`;
}

/** Fills `el` (the card body) once: `assist(path, opts)` is the chat client's. A failure or an empty answer leaves the card hidden. */
export async function mountProjectAssets(el, project, { assist, t }) {
  const refs = assetRefs(project);
  if (!el || !refs.length) { if (el && el.closest) { const c = el.closest('[data-passets-card]'); if (c) c.hidden = true; } return; }
  try {
    const r = await assist(viewPath('assets/resolve', { ids: refs.join(',') }), { space: false });
    el.innerHTML = renderProjectAssets(refs, r && r.assets, t);
  } catch {
    const c = el.closest && el.closest('[data-passets-card]');
    if (c) c.hidden = true;
  }
}
