// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Local forks of a project (SPEC §86): the model and the HTML shared by the
 * ERI Code picker (js/chat/code-ui.js) and the Lavoro project page
 * (js/tabs/progetti.js). No imports: `t` and `escHtml` are passed in, so the
 * module is tested on its own (tests/forks.test.mjs).
 *
 * A fork row (from `GET /v1/code/forks` or `…/projects/{pid}/forks`):
 *   {path, name, kind: worktree|clone, branch, head, last_commit (epoch s),
 *    ahead, behind, dirty, unpushed, state: active|merged|abandoned,
 *    merged_by, pr: {number, url, state}, cleanable, blocked: [...], session}
 */

export const STATES = ['merged', 'active', 'abandoned'];
const TONE = { merged: 'ok', active: 'info', abandoned: 'warn' };

export const stateOf = row => (STATES.includes(row && row.state) ? row.state : 'active');
export const stateKey = row => `tab.chat.code.forks.state.${stateOf(row)}`;
export const stateTone = row => TONE[stateOf(row)];

/** Merged first, then active, then abandoned; newest commit first inside. */
export function sortForks(rows) {
  const rank = { merged: 0, active: 1, abandoned: 2 };
  return [...(rows || [])].sort((a, b) => (rank[stateOf(a)] - rank[stateOf(b)])
    || ((b.last_commit || 0) - (a.last_commit || 0)) || String(a.path).localeCompare(String(b.path)));
}

/** Counts per state, and what «Pulisci i fork uniti» would remove. */
export function counts(rows) {
  const c = { merged: 0, active: 0, abandoned: 0, cleanable: 0, merged_dirty: 0 };
  for (const r of rows || []) {
    c[stateOf(r)] += 1;
    if (r.cleanable) c.cleanable += 1;
    if (stateOf(r) === 'merged' && r.dirty) c.merged_dirty += 1;
  }
  return c;
}

/** "3 days ago"-style age of the last commit, as {key, vars} for `t`. */
export function age(epochS, nowMs = Date.now()) {
  if (!epochS) return null;
  const s = Math.max(0, Math.round(nowMs / 1000 - epochS));
  if (s < 3600) return { key: 'tab.chat.code.forks.age_min', vars: { count: Math.max(1, Math.round(s / 60)) } };
  if (s < 86400) return { key: 'tab.chat.code.forks.age_h', vars: { count: Math.round(s / 3600) } };
  return { key: 'tab.chat.code.forks.age_d', vars: { count: Math.round(s / 86400) } };
}

/** The detail line of a fork, as [{key, vars}|{text}]: branch, age, ahead/behind, clean/dirty, PR. */
export function metaParts(row, nowMs = Date.now()) {
  const out = [];
  out.push({ text: row.branch || (row.head ? `@${row.head}` : '?'), mono: true });
  const a = age(row.last_commit, nowMs);
  if (a) out.push(a);
  if (typeof row.ahead === 'number' || typeof row.behind === 'number') {
    out.push({ text: `↑${row.ahead || 0} ↓${row.behind || 0}`, mono: true });
  }
  if (row.dirty === true) out.push({ key: 'tab.chat.code.forks.dirty', vars: { n: row.changes || 0 }, tone: 'warn' });
  else if (row.dirty === false) out.push({ key: 'tab.chat.code.forks.clean' });
  if (row.unpushed && stateOf(row) !== 'merged') out.push({ key: 'tab.chat.code.forks.unpushed', vars: { count: row.unpushed } });
  if (row.pr && row.pr.number) out.push({ key: `tab.chat.code.forks.pr.${['open', 'merged', 'closed'].includes(row.pr.state) ? row.pr.state : 'open'}`, vars: { n: row.pr.number }, url: row.pr.url });
  return out;
}

/** Why a fork cannot be cleaned, as translation keys (in a stable order). */
export function blockedKeys(row) {
  const order = ['not_merged', 'dirty', 'session', 'locked', 'stash', 'has_worktrees', 'unpushed_branches', 'outside_root', 'main', 'no_commit', 'error'];
  const b = new Set((row && row.blocked) || []);
  return order.filter(x => b.has(x)).map(x => `tab.chat.code.forks.blocked.${x}`);
}

export const cleanBody = (project, paths) => (project ? { project, paths: paths || [] } : { paths: paths || [] });

/** {removed, skipped, errors} counts of a cleanup answer. */
export function result(res) {
  return { removed: ((res && res.removed) || []).length, skipped: ((res && res.skipped) || []).length,
    errors: ((res && res.errors) || []).length };
}

const httpsOnly = u => (/^https:\/\//.test(String(u || '')) ? String(u) : '');

/**
 * The list of forks as HTML. `opts`: {t, escHtml, canClean, nowMs, attr}
 * where `attr` names the data attribute of the actions (`data-code-act` in
 * the picker, `data-act` on the project page) and `project` is the folder.
 */
export function listHtml(data, opts) {
  const { t, escHtml, canClean = true, nowMs = Date.now(), attr = 'data-act', project = '' } = opts;
  const actHtml = attr === 'data-code-act' ? 'data-code-act' : 'data-act';
  const rows = sortForks(data && data.forks);
  if (!rows.length) return `<p class="fork-empty">${escHtml(t('tab.chat.code.forks.none'))}</p>`;
  const part = p => {
    const txt = p.text != null ? p.text : t(p.key, p.vars);
    const url = httpsOnly(p.url);
    const innerHtml = `<span class="fork-meta-part${p.mono ? ' fork-mono' : ''}${p.tone ? ` fork-${escHtml(p.tone)}` : ''}">${escHtml(txt)}</span>`;
    return url ? `<a href="${escHtml(url)}" target="_blank" rel="noopener noreferrer">${innerHtml}</a>` : innerHtml;
  };
  const c = counts(rows);
  const itemsHtml = rows.map(r => {
    const why = blockedKeys(r).filter(k => !k.endsWith('.not_merged')).map(k => t(k));
    const cleanHtml = canClean && r.cleanable
      ? `<button type="button" class="btn fork-clean" ${actHtml}="fork-clean" data-project="${escHtml(project)}" data-fork="${escHtml(r.path)}">${escHtml(t('tab.chat.code.forks.clean_fork'))}</button>`
      : '';
    const metaHtml = metaParts(r, nowMs).map(part).join('<span aria-hidden="true"> · </span>');
    return `<li class="fork-row fork-row--${escHtml(stateOf(r))}">
      <div class="fork-main"><span class="fork-name fork-mono">${escHtml(r.name || r.path)}</span>
        <span class="fork-state fork-${escHtml(stateTone(r))}">${escHtml(t(stateKey(r)))}</span>
        ${r.kind === 'clone' ? `<span class="fork-kind">${escHtml(t('tab.chat.code.forks.kind_clone'))}</span>` : ''}</div>
      <div class="fork-meta">${metaHtml}</div>
      ${why.length && stateOf(r) === 'merged' ? `<div class="fork-why">${escHtml(why.join(' · '))}</div>` : ''}
      ${cleanHtml}</li>`;
  }).join('');
  const allHtml = canClean && c.cleanable
    ? `<div class="fork-actions"><button type="button" class="btn btn--primary" ${actHtml}="fork-clean-all" data-project="${escHtml(project)}">${escHtml(t('tab.chat.code.forks.clean_all', { count: c.cleanable }))}</button></div>`
    : '';
  const autoHtml = data && data.autoclean && data.autoclean.enabled
    ? `<p class="fork-note">${escHtml(t('tab.chat.code.forks.autoclean_on'))}</p>` : '';
  return `<p class="fork-summary">${escHtml(t('tab.chat.code.forks.summary', c))}</p><ul class="fork-list">${itemsHtml}</ul>${allHtml}${autoHtml}`;
}

/** The confirm text before a cleanup. */
export function confirmText(t, n) {
  return t('tab.chat.code.forks.confirm', { count: n });
}
