// SPDX-License-Identifier: MPL-2.0
/**
 * Instance settings editor, shared by every card that edits them (Instance, Modules, Automations, Mail, Retention).
 *
 * Rule (packages/brain_core/instance.py): environment variable > value saved here > default. A field pinned by an
 * environment (this service's or brain-assist's) is shown locked with the variable to remove. A restart badge says
 * when a change needs one. A guarded change (a mode that becomes `live`, a mailbox allowlist, a shorter retention
 * window...) asks for a typed confirmation first. Data: GET/PATCH /v1/admin/instance (administrators only).
 */
import { api, errMessage } from '../api.js';
import { escHtml, toast, modal } from '../ui.js';
import { t } from '../i18n.js';
import {
  groupsFor, collectChanges, isBool, lockInfo, isLocked, validate, csvOf, splitCsv, guardedPatch, wordMatches,
} from './instance-fields-model.js';

const LONG = new Set(['stt_prompt', 'stt_vocabulary']);
const HOST_KEYS = new Set(['mail_assistant_accounts', 'mail_accounts_enabled']);

export function sourceBadge(f) {
  const lock = lockInfo(f);
  if (lock && lock.service) {
    return '<span class="badge" title="' + escHtml(t('tab.sistema.instance.pinned_hint', { var: lock.var, service: lock.service })) + '">'
      + escHtml(t('tab.sistema.instance.pinned_by', { var: lock.var, service: lock.service })) + '</span>';
  }
  if (f.source === 'env') {
    return '<span class="badge" title="' + escHtml(t('tab.sistema.instance.env_hint', { var: f.env_var || '' })) + '">'
      + escHtml(t('tab.sistema.instance.source.env', { var: f.env_var || '' })) + '</span>';
  }
  if (f.source === 'stored') {
    const seeded = f.seeded ? ' · ' + t('tab.sistema.instance.seeded') : '';
    return '<span class="badge">' + escHtml(t('tab.sistema.instance.source.stored') + seeded) + '</span>';
  }
  return '<span class="badge">' + escHtml(t('tab.sistema.instance.source.default')) + '</span>';
}

const restartBadge = f => f.apply === 'restart'
  ? ' <span class="badge" data-restart>' + escHtml(t('tab.sistema.instance.restart')) + '</span>' : '';

const choiceLabel = v => t(`tab.sistema.instance.choice.${v === '' ? 'default' : v}`, null, String(v));

export function inputFor(key, f, { hostAccounts } = {}) {
  const dis = isLocked(f) ? ' disabled' : '';
  const id = 'inst-' + key;
  if (HOST_KEYS.has(key)) {
    if (!Array.isArray(hostAccounts)) {
      return '<span class="settings-note" data-host-unavailable>' + escHtml(t('tab.sistema.instance.host_unavailable')) + '</span>';
    }
    const on = new Set(splitCsv(f.stored ?? f.value));
    const boxes = hostAccounts.map(a => '<label class="set-check"><input type="checkbox" data-inst-pick="' + escHtml(key)
      + '" value="' + escHtml(a) + '"' + (on.has(a) ? ' checked' : '') + dis + '> ' + escHtml(a) + '</label>').join('');
    return '<span data-inst-multi="' + escHtml(key) + '">' + (boxes || '<span class="settings-note">'
      + escHtml(t('tab.sistema.instance.host_none')) + '</span>') + '</span>';
  }
  if (isBool(key, f)) {
    const on = f.value === true;
    return '<select id="' + escHtml(id) + '" data-inst="' + escHtml(key) + '"' + dis + '>'
      + '<option value="true"' + (on ? ' selected' : '') + '>' + escHtml(t('tab.sistema.instance.on')) + '</option>'
      + '<option value="false"' + (on ? '' : ' selected') + '>' + escHtml(t('tab.sistema.instance.off')) + '</option></select>';
  }
  if (f.kind === 'choice') {
    return '<select id="' + escHtml(id) + '" data-inst="' + escHtml(key) + '"' + dis + '>'
      + (f.choices || []).map(c => '<option value="' + escHtml(c) + '"' + (String(f.value) === c ? ' selected' : '') + '>'
        + escHtml(choiceLabel(c)) + '</option>').join('') + '</select>';
  }
  const shown = f.stored ?? (isLocked(f) ? f.value : '');
  const ph = String(f.value ?? '');
  if (f.kind === 'int') {
    return '<input id="' + escHtml(id) + '" type="number" step="1" min="' + escHtml(f.lo) + '" max="' + escHtml(f.hi)
      + '" data-inst="' + escHtml(key) + '" value="' + escHtml(String(shown ?? '')) + '" placeholder="' + escHtml(ph) + '"' + dis + '>';
  }
  if (LONG.has(key)) {
    return '<textarea id="' + escHtml(id) + '" data-inst="' + escHtml(key) + '" rows="3" placeholder="'
      + escHtml(ph) + '"' + dis + '>' + escHtml(String(shown ?? '')) + '</textarea>';
  }
  return '<input id="' + escHtml(id) + '" type="text" data-inst="' + escHtml(key) + '" value="'
    + escHtml(String(shown ?? '')) + '" placeholder="' + escHtml(ph) + '"' + (f.max_len ? ' maxlength="' + escHtml(f.max_len) + '"' : '') + dis + '>';
}

export function fieldRow(key, f, opts = {}) {
  const lock = lockInfo(f);
  const forget = f.stored != null && !lock
    ? '<button class="sb-btn" type="button" data-inst-forget="' + escHtml(key) + '">' + escHtml(t('tab.sistema.instance.forget')) + '</button>' : '';
  const guard = f.guard && !lock
    ? '<div class="settings-note" data-guarded>' + escHtml(t(`tab.sistema.instance.guard.${key}`)) + '</div>' : '';
  const locked = lock
    ? '<div class="settings-note" data-locked>' + escHtml(t('tab.sistema.instance.locked', { var: lock.var })) + '</div>' : '';
  return '<div class="settings-row">'
    + '<label class="settings-key" for="inst-' + escHtml(key) + '">' + escHtml(t(`tab.sistema.instance.field.${key}`)) + '</label>'
    + '<span class="settings-val">' + inputFor(key, f, opts) + ' ' + sourceBadge(f) + restartBadge(f) + ' ' + forget
    + '<div class="settings-note">' + escHtml(t(`tab.sistema.instance.help.${key}`, { default: String(f.default ?? '') })) + '</div>'
    + guard + locked + '<div class="settings-note settings-err" data-inst-err="' + escHtml(key) + '" hidden></div>'
    + '</span></div>';
}

export const section = (title, body) =>
  '<div class="settings-section"><div class="settings-title">' + escHtml(title) + '</div>' + body + '</div>';

/** The groups of `page` as HTML (no save button): `data` is GET /v1/admin/instance. */
export function fieldsHtml(data, { page, group = '', ...opts }) {
  const fields = (data && data.fields) || {};
  return groupsFor(fields, { page, group }).map(g =>
    section(t(`tab.sistema.instance.group.${g.id}`), g.keys.map(k => fieldRow(k, fields[k], opts)).join(''))).join('');
}

export const saveButton = () => '<div class="settings-inline"><button class="sb-btn" type="button" data-inst-save>'
  + escHtml(t('tab.sistema.instance.save')) + '</button></div>';

function readInputs(root) {
  const inputs = [...root.querySelectorAll('[data-inst]')].map(el => ({ key: el.dataset.inst, value: el.value }));
  const multi = {};
  root.querySelectorAll('[data-inst-pick]').forEach(el => { (multi[el.dataset.instPick] ||= []); if (el.checked) multi[el.dataset.instPick].push(el.value); });
  for (const [key, list] of Object.entries(multi)) inputs.push({ key, value: csvOf(list) });
  return inputs;
}

/** The typed-confirmation modal; resolves to the typed text, or null when cancelled. */
export function askConfirm(info, fields = {}) {
  return new Promise(resolve => {
    const lines = info.changes.map(c => '<li><b>' + escHtml(t(`tab.sistema.instance.field.${c.key}`)) + '</b>: '
      + escHtml(String(c.from === '' ? '—' : c.from)) + ' → ' + escHtml(String(c.to === '' ? '—' : c.to)) + '<div class="settings-note">'
      + escHtml(t(c.impact || `tab.sistema.instance.guard.${c.key}`)) + '</div></li>').join('');
    const bk = modal('<h3>' + escHtml(t('tab.sistema.instance.confirm.title')) + '</h3>'
      + (info.expired ? '<div class="settings-note">' + escHtml(t('tab.sistema.instance.confirm.expired')) + '</div>' : '')
      + '<ul>' + lines + '</ul>'
      + '<label class="set-field">' + escHtml(t('tab.sistema.instance.confirm.type', { word: info.word }))
      + '<input type="text" data-confirm-text autocomplete="off"></label>'
      + '<div class="settings-inline"><button class="sb-btn" type="button" data-confirm-ok disabled>'
      + escHtml(t('tab.sistema.instance.confirm.ok')) + '</button> <button class="sb-btn" type="button" data-confirm-cancel>'
      + escHtml(t('tab.sistema.instance.confirm.cancel')) + '</button></div>');
    const input = bk.querySelector('[data-confirm-text]');
    const ok = bk.querySelector('[data-confirm-ok]');
    const done = v => { bk.remove(); resolve(v); };
    input.addEventListener('input', () => { ok.disabled = !wordMatches(input.value, info.word); });
    ok.addEventListener('click', () => done(input.value));
    bk.querySelector('[data-confirm-cancel]').addEventListener('click', () => done(null));
    bk.addEventListener('click', e => { if (e.target === bk) done(null); });
    input.focus();
  });
}

/** PATCH /v1/admin/instance through the guarded flow. Resolves true when saved. Errors are shown, not thrown. */
export async function saveValues(values, { fields = {}, root = null } = {}) {
  try {
    const r = await guardedPatch(values, {
      send: body => api('/v1/admin/instance', { method: 'PATCH', body }),
      ask: info => askConfirm(info, fields),
    });
    if (r.status === 'cancelled') return false;
    toast(t('tab.sistema.instance.saved'));
    return true;
  } catch (e) {
    const key = Object.keys(values).find(k => String(e.message || '').startsWith(k + ':'));
    const slot = root && key ? root.querySelector(`[data-inst-err="${key}"]`) : null;
    if (slot) { slot.textContent = errMessage(e); slot.hidden = false; }
    toast(t('tab.sistema.instance.error', { message: errMessage(e) }));
    return false;
  }
}

/** Inline validation while typing / before saving; true when everything shown is acceptable. */
function validateAll(root, fields) {
  let ok = true;
  root.querySelectorAll('[data-inst]').forEach(el => {
    const f = fields[el.dataset.inst];
    const slot = root.querySelector(`[data-inst-err="${el.dataset.inst}"]`);
    const bad = f && !isLocked(f) ? validate(f, el.value) : null;
    if (slot) { slot.hidden = !bad; slot.textContent = bad ? t(`tab.sistema.instance.invalid.${bad.key}`, bad.params) : ''; }
    if (bad) ok = false;
  });
  return ok;
}

/** Wire the save / forget buttons inside `root`. `get()` returns the latest admin answer; `reload()` redraws. */
export function wireFields(root, { get, reload, extra }) {
  root.querySelectorAll('[data-inst]').forEach(el => el.addEventListener('input', () => validateAll(root, get().fields || {})));
  root.querySelector('[data-inst-save]')?.addEventListener('click', async () => {
    const fields = get().fields || {};
    if (!validateAll(root, fields)) return;
    const values = { ...collectChanges(fields, readInputs(root)), ...(extra ? extra(root) : {}) };
    if (!Object.keys(values).length) { toast(t('tab.sistema.instance.nothing')); return; }
    if (await saveValues(values, { fields, root })) await reload();
  });
  root.querySelectorAll('[data-inst-forget]').forEach(btn => btn.addEventListener('click', async () => {
    if (await saveValues({ [btn.dataset.instForget]: null }, { fields: get().fields || {}, root })) await reload();
  }));
}

/**
 * Draw the fields of `page` (optionally one `group`) into `host`: fetch, rows, save button, wiring.
 * `hostAccounts` (array, or null when the host cannot list its mailboxes) feeds the mailbox pickers.
 */
export async function renderInstanceFields(host, { page, group = '', hostAccounts, before = '', after = '' } = {}) {
  let data;
  try { data = await api('/v1/admin/instance'); } catch (e) {
    host.innerHTML = '<div class="empty settings-err">' + escHtml(t('tab.sistema.instance.error', { message: errMessage(e) })) + '</div>';
    return null;
  }
  const draw = () => {
    host.innerHTML = before + fieldsHtml(data, { page, group, hostAccounts }) + after + saveButton();
    wireFields(host, { get: () => data, reload: async () => { data = await api('/v1/admin/instance'); draw(); } });
  };
  draw();
  return data;
}
