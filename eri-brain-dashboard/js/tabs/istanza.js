// SPDX-License-Identifier: MPL-2.0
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
import { escHtml } from '../ui.js';
import { t } from '../i18n.js';
import { fieldsHtml, saveButton, section, wireFields } from '../settings/instance-fields.js';

let last = null;   // last answer of GET /v1/admin/instance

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
  let html = '<div class="settings-note">' + escHtml(t('tab.sistema.instance.intro')) + '</div>';
  html += fieldsHtml(last, { page: 'istanza' });
  html += section(t('tab.sistema.instance.stt_preview'),
    '<div class="settings-row"><span class="settings-val settings-mono">'
    + escHtml(last.stt_prompt_preview || t('tab.sistema.instance.stt_none')) + '</span></div>');
  html += section(t('tab.sistema.instance.registry'), registryBox(last.registry || {}));
  html += saveButton();
  body.innerHTML = html;
  wireFields(body, { get: () => last, reload: () => renderIstanza(body) });
}
