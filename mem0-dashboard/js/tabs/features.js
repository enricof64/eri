// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Settings → Features — «Dal core al completo» (SPEC §245).
 *
 * One row per entry of the README's «What you get» table: what is already there, what
 * is missing, and the ONLY action to turn it on (a Settings page, a compose
 * profile, a variable). Read-only: nothing is turned on from here.
 * Data: GET /assist/v1/app/features (brain-assist), for the person viewing.
 */
import { assist } from '../chat/client.js';
import { escHtml } from '../ui.js';
import { t } from '../i18n.js';
import { stateOf, partition, progress, missingFullProfiles, profilesLine, envLines, actionHref }
  from './features-model.js';

export async function renderFeatures(body, fmt = {}) {
  let d;
  try { d = await assist('/v1/app/features'); } catch { d = null; }
  if (!d || !Array.isArray(d.rows)) {
    body.innerHTML = `<div class="settings-section"><div class="settings-title">${escHtml(t('tab.sistema.features.title'))}</div>
      <div class="settings-note">${escHtml(t('tab.sistema.features.unavailable'))}</div></div>`;
    return;
  }
  const copyable = fmt.copyable || (txt => `<code>${escHtml(txt)}</code>`);
  const { ready, todo } = partition(d.rows);
  const fullMissing = missingFullProfiles(d.rows, d.full_profiles);
  const readyCount = d.summary?.ready ?? ready.length;
  const totalCount = d.summary?.total ?? d.rows.length;
  const ratio = readyCount + '/' + totalCount;
  const percent = progress(d.summary) + '%';

  const fullHtml = fullMissing.length
    ? '<div class="settings-section">'
      + `<div class="settings-title">${escHtml(t('tab.sistema.features.full.title'))}</div>`
      + `<div class="settings-note">${escHtml(t('tab.sistema.features.full.note'))}</div>`
      + `<div class="settings-note">${copyable(t('tab.sistema.features.full.cmd'))}</div>`
      + `<div class="settings-note settings-dim">${escHtml(t('tab.sistema.features.full.manual', { line: profilesLine(fullMissing) }))}</div>`
      + '</div>'
    : '';
  const todoHtml = todo.length
    ? '<div class="settings-section">'
      + `<div class="settings-title">${escHtml(t('tab.sistema.features.todo'))}</div>`
      + todo.map(r => rowHtml(r, copyable)).join('') + '</div>'
    : '';
  const readyHtml = ready.length
    ? ready.map(r => rowHtml(r, copyable)).join('')
    : `<div class="settings-note">${escHtml(t('tab.sistema.features.none_ready'))}</div>`;

  body.innerHTML = '<div class="settings-section">'
    + `<div class="settings-title">${escHtml(t('tab.sistema.features.title'))}</div>`
    + `<div class="settings-note">${escHtml(t('tab.sistema.features.intro'))}</div>`
    + '<div class="kpi-strip">'
    + `<div class="kpi"><div class="kpi-num">${escHtml(ratio)}</div><div class="kpi-lbl">${escHtml(t('tab.sistema.features.kpi.ready'))}</div></div>`
    + `<div class="kpi"><div class="kpi-num">${escHtml(percent)}</div><div class="kpi-lbl">${escHtml(t('tab.sistema.features.kpi.progress'))}</div></div>`
    + '</div></div>'
    + fullHtml + todoHtml
    + '<div class="settings-section">'
    + `<div class="settings-title">${escHtml(t('tab.sistema.features.ready'))}</div>`
    + readyHtml + '</div>';
}

function actionHtml(r, copyable) {
  const a = r.action;
  if (!a) return '';
  const href = actionHref(a);
  if (href) {
    return `<div class="settings-note settings-tight"><a href="${escHtml(href)}">${escHtml(t('tab.sistema.features.act.settings'))}</a></div>`;
  }
  if (a.kind === 'profile') {
    const lines = [profilesLine([a.profile]), ...envLines(a)];
    return `<div class="settings-note settings-tight">${escHtml(t('tab.sistema.features.act.profile'))} `
      + lines.map(l => copyable(l)).join(' ') + '</div>';
  }
  if (a.kind === 'env') {
    return `<div class="settings-note settings-tight">${escHtml(t('tab.sistema.features.act.env'))} `
      + envLines(a).map(l => copyable(l)).join(' ') + '</div>';
  }
  return '';
}

const safeId = x => String(x || '').replace(/[^a-z0-9_]/gi, '');

function rowHtml(r, copyable) {
  const st = stateOf(r);
  const chip = `<span class="set-chip${st === 'ready' ? ' set-chip--ok' : st === 'missing' ? ' set-chip--warn' : ''}">${escHtml(t(`tab.sistema.features.state.${st}`))}</span>`;
  const need = r.needs && st !== 'ready'
    ? `<div class="settings-note settings-tight settings-dim">${escHtml(t(`tab.sistema.features.need.${safeId(r.needs)}`))}</div>` : '';
  const full = r.full && st !== 'ready'
    ? ` <span class="settings-dim">· ${escHtml(t('tab.sistema.features.in_full'))}</span>` : '';
  return '<div class="svc-row"><div class="settings-note settings-tight">'
    + `<strong>${escHtml(t(`tab.sistema.features.row.${safeId(r.id)}`))}</strong> ` + chip + full + '</div>'
    + need + actionHtml(r, copyable) + '</div>';
}
