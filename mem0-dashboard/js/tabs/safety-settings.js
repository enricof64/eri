// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Impostazioni → Sicurezza di ERI Code (SPEC §857): what Classic does without asking, per person. ERI Chat, ERI Code and QuERI read the
 * same record (`GET/PUT /v1/app/settings/safety`). The server validates, audits (content-free) and never lets a value go below the
 * shipped minimum: the lists at the bottom are what it will not let anyone change, and why.
 */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t, d } from '../i18n.js';
import * as M from './safety-settings-model.js';

const card = (title, inner) => '<div class="settings-section"><div class="settings-title">' + escHtml(title) + '</div>' + inner + '</div>';
const note = text => '<div class="settings-note">' + escHtml(text) + '</div>';
const check = (attr, key, label, on) => '<div class="settings-row settings-row--center"><label class="set-inline-label">'
  + '<input type="checkbox" ' + attr + '="' + escHtml(key) + '"' + (on ? ' checked' : '') + '> ' + escHtml(label) + '</label></div>';
const tr = (key, fallback) => t(key, undefined, fallback);

function relaxedHtml(v) {
  return card(t('tab.sistema.safety.relaxed.title'), check('data-safety', 'relaxed', t('tab.sistema.safety.relaxed.label'), v.settings.relaxed)
    + note(t('tab.sistema.safety.relaxed.note')));
}

function hostsHtml(v) {
  return card(t('tab.sistema.safety.hosts.title'), note(t('tab.sistema.safety.hosts.intro'))
    + '<div class="settings-row"><textarea class="search-input" rows="5" id="safety-hosts" spellcheck="false" aria-label="'
    + escHtml(t('tab.sistema.safety.hosts.title')) + '" placeholder="docs.example.org">' + escHtml(v.settings.known_hosts_extra.join('\n')) + '</textarea></div>'
    + note(t('tab.sistema.safety.hosts.count', { n: v.settings.known_hosts_extra.length, max: v.maxHosts }))
    + '<div class="settings-row"><button class="sb-btn primary" type="button" data-safety-hosts-save>' + escHtml(t('tab.sistema.safety.save')) + '</button></div>');
}

function toolchainHtml(v) {
  const rows = M.TOOLCHAIN.map(id => check('data-safety-tool', id, t(`tab.sistema.safety.tool.${id}`), v.settings.own_toolchain.includes(id))).join('');
  return card(t('tab.sistema.safety.tools.title'), note(t('tab.sistema.safety.tools.intro')) + rows + note(t('tab.sistema.safety.tools.note')));
}

function defaultsHtml(v) {
  const opts = M.AUTONOMY.map(id => '<option value="' + escHtml(id) + '"' + (v.settings.default_autonomy === id ? ' selected' : '') + '>'
    + escHtml(t(`tab.sistema.safety.level.${id}`)) + '</option>').join('');
  return card(t('tab.sistema.safety.defaults.title'),
    '<div class="settings-row settings-row--center"><label class="settings-key settings-key--auto" for="safety-level">' + escHtml(t('tab.sistema.safety.defaults.level'))
    + '</label><select id="safety-level" class="search-input set-select" data-safety="default_autonomy">' + opts + '</select></div>'
    + note(t('tab.sistema.safety.defaults.level_note'))
    + check('data-safety', 'human_gate_default', t('tab.sistema.safety.defaults.gate'), v.settings.human_gate_default)
    + note(t('tab.sistema.safety.defaults.gate_note')));
}

function lockedHtml(v) {
  const list = (ids, prefix) => '<ul class="settings-note">' + ids.map(id => '<li>' + escHtml(tr(`${prefix}.${id}`, id)) + '</li>').join('') + '</ul>';
  return card(t('tab.sistema.safety.locked.title'), note(t('tab.sistema.safety.locked.intro'))
    + '<div class="settings-note"><strong>' + escHtml(t('tab.sistema.safety.locked.armed')) + '</strong></div>' + list(v.locked.armed, 'tab.sistema.safety.armed')
    + '<div class="settings-note"><strong>' + escHtml(t('tab.sistema.safety.locked.not_armed')) + '</strong></div>' + list(v.locked.notArmed, 'tab.sistema.safety.not_armed')
    + '<div class="settings-note"><strong>' + escHtml(t('tab.sistema.safety.locked.hard')) + '</strong></div>' + list(v.locked.hard, 'tab.sistema.safety.hard'));
}

function auditHtml(v) {
  const rows = v.audit.slice(0, 10).map(a => '<li>' + escHtml(d(new Date(a.at * 1000))) + ' · ' + escHtml(t(`tab.sistema.safety.audit.by_${a.by}`)) + ' · '
    + escHtml(a.fields.map(f => tr(`tab.sistema.safety.field.${f}`, f)).join(', ')) + '</li>').join('');
  return card(t('tab.sistema.safety.audit.title'), rows ? '<ul class="settings-note">' + rows + '</ul>' : note(t('tab.sistema.safety.audit.none')));
}

// `send` is the call itself, written at the call site (tests/assist-allowlist reads the literals)
async function save(send) {
  try {
    await send();
    toast(t('tab.sistema.safety.saved'));
  } catch (e) {
    toast(M.notAllowed(e) ? t('tab.sistema.safety.not_allowed') : errMessage(e));
  }
}

export async function renderSafety(body) {
  let v;
  try {
    v = M.normalize(await assist('/v1/app/settings/safety', { space: false }));
  } catch (e) {
    body.innerHTML = `<div class="empty settings-err">${escHtml(t('tab.sistema.safety.error', { message: errMessage(e) }))}</div>`;
    return;
  }
  body.innerHTML = note(t('tab.sistema.safety.intro')) + relaxedHtml(v) + hostsHtml(v) + toolchainHtml(v) + defaultsHtml(v) + lockedHtml(v) + auditHtml(v);
  const again = () => renderSafety(body);

  body.querySelectorAll('[data-safety]').forEach(el => el.addEventListener('change', async () => {
    const field = el.dataset.safety;
    await save(() => assist('/v1/app/settings/safety', { method: 'PUT', body: M.patch(field, el.type === 'checkbox' ? el.checked : el.value), space: false }));
    again();
  }));
  body.querySelectorAll('[data-safety-tool]').forEach(el => el.addEventListener('change', async () => {
    const next = M.toggled(v.settings.own_toolchain, el.dataset.safetyTool, el.checked);
    await save(() => assist('/v1/app/settings/safety', { method: 'PUT', body: M.patch('own_toolchain', next), space: false }));
    again();
  }));
  body.querySelector('[data-safety-hosts-save]')?.addEventListener('click', async () => {
    const { hosts, invalid } = M.parseHosts(body.querySelector('#safety-hosts').value, v.maxHosts);
    if (invalid.length) { toast(t('tab.sistema.safety.hosts.invalid', { items: invalid.join(', ') })); return; }
    await save(() => assist('/v1/app/settings/safety', { method: 'PUT', body: M.patch('known_hosts_extra', hosts), space: false }));
    again();
  });
}
