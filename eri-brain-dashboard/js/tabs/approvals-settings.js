// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni → Approvazioni di ERI Code (SPEC §998): what ERI Code does without asking, by mode and by kind of action. A preset
 * (Quiet / Strict) sets every cell; a cell the person changes is kept on top of it. The same record is read by the apps and by the
 * runner of every new session (`GET/PUT /v1/app/settings/approvals`). The server owns the floor: what must always ask is shown
 * locked, and a change it refuses comes back as a message, never as a silent no-op.
 */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t, d } from '../i18n.js';
import * as M from './approvals-settings-model.js';

let mode = 'semi_auto';          // the mode shown (a view choice, not stored)

const card = (title, inner) => '<div class="settings-section"><div class="settings-title">' + escHtml(title) + '</div>' + inner + '</div>';
const note = text => '<div class="settings-note">' + escHtml(text) + '</div>';
const tr = (key, fallback) => t(key, undefined, fallback);

function presetHtml(v) {
  const rows = M.PRESETS.map(id => '<label class="set-inline-label"><input type="radio" name="appr-preset" data-appr-preset="' + id + '"'
    + (v.preset === id ? ' checked' : '') + '> <strong>' + escHtml(t(`tab.sistema.approvals.preset.${id}`)) + '</strong> '
    + escHtml(t(`tab.sistema.approvals.preset.${id}-note`)) + '</label>').join('');
  return card(t('tab.sistema.approvals.preset.title'), '<div class="settings-row" role="radiogroup" aria-label="' + escHtml(t('tab.sistema.approvals.preset.title'))
    + '">' + rows + '</div>');
}

function modeHtml() {
  return '<div class="settings-row" role="group" aria-label="' + escHtml(t('tab.sistema.approvals.mode.title')) + '">'
    + M.MODES.map(id => '<button type="button" class="sb-btn' + (mode === id ? ' primary' : '') + '" data-appr-mode="' + id + '" aria-pressed="' + (mode === id) + '">'
      + escHtml(t(`tab.sistema.approvals.mode.${id}`)) + '</button>').join(' ') + '</div>'
    + note(t(`tab.sistema.approvals.mode.${mode}-note`));
}

function cellsHtml(v) {
  const rows = v.categories.map(cat => {
    const c = M.cell(v, mode, cat);
    const opts = c.options.map(o => '<option value="' + o.level + '"' + (o.level === c.level ? ' selected' : '') + (o.disabled && o.level !== c.level ? ' disabled' : '') + '>'
      + escHtml(t(`tab.sistema.approvals.level.${o.level}`)) + '</option>').join('');
    const why = c.why ? ' <span class="settings-note">' + escHtml(t(`tab.sistema.approvals.lock.${c.why}`)) + '</span>' : '';
    const id = `appr-${mode}-${cat}`;
    return '<div class="settings-row settings-row--center"><label class="settings-key settings-key--auto" for="' + id + '">'
      + escHtml(tr(`tab.sistema.approvals.cat.${cat.replace(/_/g, '-')}`, cat)) + (c.changed ? ' <em>' + escHtml(t('tab.sistema.approvals.changed')) + '</em>' : '') + '</label>'
      + '<select id="' + id + '" class="search-input set-select" data-appr-cat="' + escHtml(cat) + '"' + (c.locked ? ' disabled' : '') + '>' + opts + '</select>' + why + '</div>';
  }).join('');
  return card(t('tab.sistema.approvals.cells.title'), modeHtml() + rows
    + '<div class="settings-row"><button type="button" class="sb-btn" data-appr-reset' + (M.changedCount(v) ? '' : ' disabled') + '>'
    + escHtml(t('tab.sistema.approvals.reset', { n: M.changedCount(v) })) + '</button></div>');
}

function auditHtml(v) {
  const rows = v.audit.slice(0, 5).map(a => '<li>' + escHtml(d(new Date(a.at * 1000))) + ' · ' + escHtml(t(`tab.sistema.safety.audit.by_${a.by}`)) + ' · '
    + escHtml(t('tab.sistema.approvals.audit.n', { n: a.n })) + '</li>').join('');
  return card(t('tab.sistema.approvals.audit.title'), rows ? '<ul class="settings-note">' + rows + '</ul>' : note(t('tab.sistema.approvals.audit.none')));
}

// `send` is the call itself, written at the call site (tests/assist-allowlist reads the literals)
async function save(send) {
  try {
    await send();
    toast(t('tab.sistema.approvals.saved'));
  } catch (e) {
    toast(M.notAllowed(e) ? t('tab.sistema.approvals.not_allowed') : M.locked(e) ? t('tab.sistema.approvals.refused') : errMessage(e));
  }
}

export async function renderApprovals(body) {
  let v;
  try {
    v = M.normalize(await assist('/v1/app/settings/approvals', { space: false }));
  } catch (e) {
    body.innerHTML = `<div class="empty settings-err">${escHtml(t('tab.sistema.approvals.error', { message: errMessage(e) }))}</div>`;
    return;
  }
  body.innerHTML = '<div class="settings-title">' + escHtml(t('tab.sistema.approvals.title')) + '</div>' + note(t('tab.sistema.approvals.intro'))
    + (v.fullAutoAllowed ? '' : note(t('tab.sistema.approvals.full_auto_closed'))) + presetHtml(v) + cellsHtml(v) + auditHtml(v);
  const again = () => renderApprovals(body);

  body.querySelectorAll('[data-appr-preset]').forEach(el => el.addEventListener('change', async () => {
    await save(() => assist('/v1/app/settings/approvals', { method: 'PUT', body: M.presetBody(el.dataset.apprPreset), space: false }));
    again();
  }));
  body.querySelectorAll('[data-appr-mode]').forEach(el => el.addEventListener('click', () => { mode = el.dataset.apprMode; again(); }));
  body.querySelectorAll('[data-appr-cat]').forEach(el => el.addEventListener('change', async () => {
    await save(() => assist('/v1/app/settings/approvals', { method: 'PUT', body: M.setCell(v, mode, el.dataset.apprCat, el.value), space: false }));
    again();
  }));
  body.querySelector('[data-appr-reset]')?.addEventListener('click', async () => {
    await save(() => assist('/v1/app/settings/approvals', { method: 'PUT', body: M.resetBody(), space: false }));
    again();
  });
}
