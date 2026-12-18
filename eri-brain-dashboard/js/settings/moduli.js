// SPDX-License-Identifier: MPL-2.0
/**
 * Settings -> Admin -> Modules: which optional areas this install shows.
 *
 * A saved toggle replaces only the signal of a module whose own switch variable is not set (brain_core/modules.py);
 * an add-on, ERI_MODULES or a pinned variable still win and show as locked. Modules without a server gate only hide
 * their tabs and cards: the API still answers (the help text says so). Data: GET/PATCH /v1/admin/instance.
 */
import { api, errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { load as loadCapabilities } from '../capabilities.js';
import { saveValues, section } from './instance-fields.js';
import { moduleRows, toggleMap } from './instance-fields-model.js';

function rowHtml(r) {
  const src = r.locked
    ? (r.pin ? t('tab.sistema.modules.pinned', { var: r.pin.var, service: r.pin.service }) : t('tab.sistema.modules.locked_by', { source: r.source }))
    : t(`tab.sistema.modules.source.${r.saved ? 'stored' : 'default'}`);
  return '<div class="settings-row"><label class="settings-key" for="mod-' + escHtml(r.name) + '">'
    + escHtml(t(`tab.sistema.modules.name.${r.name}`)) + '</label><span class="settings-val">'
    + '<select id="mod-' + escHtml(r.name) + '" data-module="' + escHtml(r.name) + '"' + (r.locked ? ' disabled' : '') + '>'
    + '<option value="true"' + (r.on ? ' selected' : '') + '>' + escHtml(t('tab.sistema.instance.on')) + '</option>'
    + '<option value="false"' + (r.on ? '' : ' selected') + '>' + escHtml(t('tab.sistema.instance.off')) + '</option></select> '
    + '<span class="badge">' + escHtml(src) + '</span>'
    + (r.presentationOnly ? '<div class="settings-note" data-presentation>' + escHtml(t('tab.sistema.modules.presentation')) + '</div>' : '')
    + '</span></div>';
}

export function modulesHtml(data, caps) {
  const rows = moduleRows(data, caps);
  const ro = (k, v) => '<div class="settings-row"><span class="settings-key">' + escHtml(k) + '</span><span class="settings-val">'
    + escHtml(v || t('tab.sistema.modules.unset')) + '</span></div>';
  const r = data.readonly || {};
  return '<div class="settings-note">' + escHtml(t('tab.sistema.modules.intro')) + '</div>'
    + section(t('tab.sistema.modules.title'), rows.map(rowHtml).join('')
      + '<div class="settings-inline"><button class="sb-btn" type="button" data-modules-save>' + escHtml(t('tab.sistema.instance.save')) + '</button></div>')
    + section(t('tab.sistema.modules.readonly'),
      ro('ERI_MODULES', r.ERI_MODULES) + ro('SPACES_ENABLED', r.SPACES_ENABLED)
      + '<div class="settings-note">' + escHtml(t('tab.sistema.modules.mcp_note')) + '</div>'
      + '<div class="settings-note">' + escHtml(t('tab.sistema.modules.finance_note')) + '</div>');
}

/** `{name: bool}` of the selects that differ from what is shown now. */
export function moduleChanges(root, rows) {
  const out = {};
  root.querySelectorAll('[data-module]').forEach(el => {
    const r = rows.find(x => x.name === el.dataset.module);
    const v = el.value === 'true';
    if (r && !r.locked && v !== r.on) out[r.name] = v;
  });
  return out;
}

export async function renderModuli(body) {
  let data, caps = null;
  try {
    data = await api('/v1/admin/instance');
    caps = await api('/v1/capabilities', { space: false }).catch(() => null);
  } catch (e) {
    body.innerHTML = '<div class="empty settings-err">' + escHtml(t('tab.sistema.instance.error', { message: errMessage(e) })) + '</div>';
    return;
  }
  body.innerHTML = modulesHtml(data, caps);
  body.querySelector('[data-modules-save]')?.addEventListener('click', async () => {
    const changes = moduleChanges(body, moduleRows(data, caps));
    if (!Object.keys(changes).length) { toast(t('tab.sistema.instance.nothing')); return; }
    if (await saveValues({ modules: toggleMap(data, changes) }, { fields: data.fields, root: body })) {
      await loadCapabilities();            // the tabs follow the new table
      await renderModuli(body);
    }
  });
}
