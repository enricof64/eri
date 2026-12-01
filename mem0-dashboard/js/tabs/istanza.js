// SPDX-License-Identifier: AGPL-3.0-only
/**
 * System → Instance — the installation's settings.
 *
 * Assistant name, time zone, models, voice and transcription vocabulary:
 * before, they lived in the compose or, worse, were written in the source (the
 * STT prompt named the people of one specific household). Here an
 * administrator changes them, without touching the server.
 *
 * Rule (packages/brain_core/instance.py): environment variable > value
 * saved here > neutral default. A field fixed by the environment is shown
 * locked, with the name of the variable to remove from the compose to manage it from
 * here. On first start the services copy here the values that their environment
 * fixes (seed), so removing the variable changes nothing.
 *
 * Who the owner is and who lives in the house are NOT settings: they come from the
 * user registry (Users section). Their names no longer go in the STT prompt
 * (2026-10-14: «Che ora è?» became a household name); if needed, vocabulary.
 *
 * Data: GET/PATCH /v1/admin/instance (administrators only).
 */
import { api } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { collectChanges } from './istanza-model.js';

// Order and type of the fields on the page. The keys are the API's.
const GROUPS = [
  { id: 'identity', keys: ['assistant_name', 'timezone'] },
  { id: 'models', keys: ['model_default', 'model_deep'] },
  { id: 'voice', keys: ['stt_model', 'stt_hints', 'stt_vocabulary', 'stt_prompt', 'tts_model', 'tts_voice'] },
  { id: 'images', keys: ['image_model', 'image_models', 'image_models_paid', 'image_gen_max_per_hour'] },
];
const LONG = new Set(['stt_prompt', 'stt_vocabulary']);
const BOOL = new Set(['stt_hints']);

let last = null;   // ultima risposta di GET /v1/admin/instance

function sourceBadge(f) {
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

function inputFor(key, f) {
  const locked = f.source === 'env';
  const dis = locked ? ' disabled' : '';
  const id = 'inst-' + key;
  if (BOOL.has(key)) {
    const on = f.value === true;
    return '<select id="' + escHtml(id) + '" data-inst="' + escHtml(key) + '"' + dis + '>'
      + '<option value="true"' + (on ? ' selected' : '') + '>' + escHtml(t('tab.sistema.instance.on')) + '</option>'
      + '<option value="false"' + (on ? '' : ' selected') + '>' + escHtml(t('tab.sistema.instance.off')) + '</option>'
      + '</select>';
  }
  const shown = f.stored ?? (locked ? f.value : '');
  const ph = String(f.value ?? '');
  if (LONG.has(key)) {
    return '<textarea id="' + escHtml(id) + '" data-inst="' + escHtml(key) + '" rows="3" placeholder="'
      + escHtml(ph) + '"' + dis + '>' + escHtml(String(shown ?? '')) + '</textarea>';
  }
  return '<input id="' + escHtml(id) + '" type="text" data-inst="' + escHtml(key) + '" value="'
    + escHtml(String(shown ?? '')) + '" placeholder="' + escHtml(ph) + '"' + dis + '>';
}

function fieldRow(key, f) {
  const forget = f.stored != null && f.source !== 'env'
    ? '<button class="sb-btn" type="button" data-inst-forget="' + escHtml(key) + '">'
      + escHtml(t('tab.sistema.instance.forget')) + '</button>'
    : '';
  return '<div class="settings-row">'
    + '<label class="settings-key" for="inst-' + escHtml(key) + '">' + escHtml(t(`tab.sistema.instance.field.${key}`)) + '</label>'
    + '<span class="settings-val">' + inputFor(key, f) + ' ' + sourceBadge(f) + ' ' + forget
    + '<div class="settings-note">' + escHtml(t(`tab.sistema.instance.help.${key}`, { default: String(f.default ?? '') })) + '</div>'
    + '</span></div>';
}

function section(title, body) {
  return '<div class="settings-section"><div class="settings-title">' + escHtml(title) + '</div>' + body + '</div>';
}

function registryBox(reg) {
  const row = (k, v) => '<div class="settings-row"><span class="settings-key">' + escHtml(k)
    + '</span><span class="settings-val">' + escHtml(v || '—') + '</span></div>';
  return row(t('tab.sistema.instance.owner'), reg.owner)
    + row(t('tab.sistema.instance.admins'), (reg.admins || []).join(', '))
    + row(t('tab.sistema.instance.household'), (reg.household || []).join(', '))
    + '<div class="settings-note">' + escHtml(t('tab.sistema.instance.registry_note')) + '</div>';
}

export async function renderIstanza(body) {
  last = await api('/v1/admin/instance');
  const fields = last.fields || {};
  let html = '<div class="settings-note">' + escHtml(t('tab.sistema.instance.intro')) + '</div>';
  for (const g of GROUPS) {
    const rows = g.keys.filter(k => fields[k]).map(k => fieldRow(k, fields[k])).join('');
    html += section(t(`tab.sistema.instance.group.${g.id}`), rows);
  }
  html += section(t('tab.sistema.instance.stt_preview'),
    '<div class="settings-row"><span class="settings-val settings-mono">'
    + escHtml(last.stt_prompt_preview || t('tab.sistema.instance.stt_none')) + '</span></div>');
  html += section(t('tab.sistema.instance.registry'), registryBox(last.registry || {}));
  html += '<div class="settings-inline"><button id="inst-save" class="sb-btn" type="button">'
    + escHtml(t('tab.sistema.instance.save')) + '</button></div>';
  body.innerHTML = html;

  body.querySelector('#inst-save')?.addEventListener('click', () => save(body));
  body.querySelectorAll('[data-inst-forget]').forEach(btn =>
    btn.addEventListener('click', () => patch(body, { [btn.dataset.instForget]: null })));
}

async function save(body) {
  const inputs = [...body.querySelectorAll('[data-inst]')]
    .map(el => ({ key: el.dataset.inst, value: el.value }));
  const values = collectChanges(last?.fields || {}, inputs);
  if (!Object.keys(values).length) { toast(t('tab.sistema.instance.nothing')); return; }
  await patch(body, values);
}

async function patch(body, values) {
  try {
    await api('/v1/admin/instance', { method: 'PATCH', body: { values } });
    toast(t('tab.sistema.instance.saved'));
    await renderIstanza(body);
  } catch (e) {
    toast(t('tab.sistema.instance.error', { message: e.message }));
  }
}
