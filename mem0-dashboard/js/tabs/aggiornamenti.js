// SPDX-License-Identifier: AGPL-3.0-only
/**
 * System → Updates — which of the server's containers are behind.
 *
 * Administrators only: the entry exists only for them (SECTIONS in sistema.js) and
 * mem0-api answers 403 to anyone else, so hiding the entry is not
 * the protection, it is a courtesy. Read-only: no «update» button, only the
 * name of the compose project to copy.
 *
 * Data: GET /v1/system/updates, i.e. the snapshot that
 * scripts/container_updates.py writes on the host every 6 hours after Diun.
 * Diun no longer sends a notification per image (2026-10-12): this page is
 * where you look.
 */
import { api } from '../api.js';
import { escHtml } from '../ui.js';
import { t, n } from '../i18n.js';
import { STATUSES, NEEDS_UPDATE, statusMeta, filterRows, groupByProject, counts, details, ageDays }
  from './aggiornamenti-model.js';

const ui = { onlyUpdates: false, q: '' };
try { ui.onlyUpdates = localStorage.getItem('sb-upd-only') === '1'; } catch { /* storage bloccato */ }

/**
 * `fmt` = { fmtDt, fmtAgo, copyable } from sistema.js, passed in and not imported:
 * sistema.js already imports this module, and a backward import would be a
 * cycle (see docs/i18n.md §2 on the blank-page incident).
 */
export async function renderAggiornamenti(body, fmt) {
  const d = await api('/v1/system/updates');
  if (d.status !== 'ok') {
    body.innerHTML = `<div class="settings-section">
      <div class="settings-title">${escHtml(t('tab.sistema.updates.title'))}</div>
      <div class="settings-note">${escHtml(d.status === 'invalid' ? t('tab.sistema.updates.invalid') : t('tab.sistema.updates.missing'))}</div>
    </div>`;
    return;
  }
  const rows = d.containers || [];
  const c = counts(rows);
  const kpi = (num, lbl, cls = '') =>
    `<div class="kpi ${escHtml(cls)}"><div class="kpi-num">${escHtml(n(num))}</div><div class="kpi-lbl">${escHtml(lbl)}</div></div>`;

  body.innerHTML = `
    <div class="kpi-strip">
      ${kpi(c.updates, t('tab.sistema.updates.kpi.updates'), c.updates ? 'kpi--warn' : '')}
      ${kpi(c.current, t('tab.sistema.updates.kpi.current'))}
      ${kpi(c.pinned, t('tab.sistema.updates.kpi.pinned'))}
      ${kpi(c.nightly, t('tab.sistema.updates.kpi.nightly'))}
      ${kpi(c.unknown + c.local, t('tab.sistema.updates.kpi.unknown'))}
    </div>
    <div class="settings-note">
      ${escHtml(t('tab.sistema.updates.snapshot', { when: fmt.fmtDt(d.generated_at), ago: fmt.fmtAgo(d.generated_at), total: n(c.total) }))}
      ${d.stale ? `<span class="settings-err"> · ${escHtml(t('tab.sistema.updates.stale'))}</span>` : ''}
      ${c.pinnedUpdates ? `<span class="settings-dim"> · ${escHtml(t('tab.sistema.updates.pinned_updates', { count: c.pinnedUpdates }))}</span>` : ''}
    </div>
    <div class="upd-bar">
      <input type="search" class="upd-search" data-upd="q" autocomplete="off"
        placeholder="${escHtml(t('tab.sistema.updates.search'))}" aria-label="${escHtml(t('tab.sistema.updates.search'))}" value="${escHtml(ui.q)}">
      <label class="upd-only"><input type="checkbox" data-upd="only"${ui.onlyUpdates ? ' checked' : ''}>
        ${escHtml(t('tab.sistema.updates.only_updates'))}</label>
    </div>
    <div data-upd-list></div>
    <div class="settings-note">${escHtml(t('tab.sistema.updates.note'))}</div>`;

  const list = body.querySelector('[data-upd-list]');
  const draw = () => { list.innerHTML = listHtml(rows, fmt); };
  draw();
  body.oninput = e => {
    const el = e.target.closest('[data-upd]');
    if (!el) return;
    if (el.dataset.upd === 'q') ui.q = el.value;
    if (el.dataset.upd === 'only') {
      ui.onlyUpdates = el.checked;
      try { localStorage.setItem('sb-upd-only', el.checked ? '1' : '0'); } catch { /* facoltativo */ }
    }
    draw();
  };
}

function listHtml(rows, fmt) {
  const shown = filterRows(rows, ui);
  if (!shown.length)
    return `<div class="settings-note">${escHtml(ui.onlyUpdates && !ui.q ? t('tab.sistema.updates.all_current') : t('tab.sistema.updates.no_match'))}</div>`;
  return groupByProject(shown).map(g => `
    <div class="settings-section">
      <div class="settings-title upd-proj">
        <span>${escHtml(g.project || t('tab.sistema.updates.no_project'))}</span>
        ${g.project ? fmt.copyable(g.project) : ''}
        <span class="settings-dim">${escHtml(t('tab.sistema.updates.group_count', { count: g.items.length }))}${g.updates
          ? ` · ${escHtml(t('tab.sistema.updates.group_updates', { count: g.updates }))}` : ''}</span>
      </div>
      ${g.items.map(r => rowHtml(r, fmt)).join('')}
    </div>`).join('');
}

function rowHtml(r, fmt) {
  const meta = statusMeta(r.status);
  const status = STATUSES.includes(r.status) ? r.status : 'sconosciuto';
  const chip = `<span class="set-chip${meta.tone ? ` set-chip--${meta.tone}` : ''}${meta.pinned ? ' set-chip--pinned' : ''}"
    title="${escHtml(t(`tab.sistema.updates.hint.${status}`))}">${escHtml(t(`tab.sistema.updates.status.${status}`))}</span>`;
  const info = details(r).map(([k, vars]) => t(`tab.sistema.updates.detail.${k}`, vars));
  const age = ageDays(r.image_created);
  if (age !== null) info.push(t('tab.sistema.updates.image_age', { count: age }));
  if (NEEDS_UPDATE.has(r.status) && r.update_created) info.push(t('tab.sistema.updates.since', { ago: fmt.fmtAgo(r.update_created) }));
  if (r.state && r.state !== 'running') info.push(t('tab.sistema.updates.state', { state: r.state }));
  // Concatenated, not interpolated: `chip` is markup built (and escaped) above.
  return '<div class="upd-row">'
    + `<div class="upd-main"><span class="upd-name">${escHtml(r.name)}</span>`
    + `<span class="upd-image">${escHtml(r.image || '')}</span></div>`
    + chip
    + (info.length ? `<div class="upd-info">${escHtml(info.join(' · '))}</div>` : '')
    + '</div>';
}
