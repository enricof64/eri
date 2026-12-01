// SPDX-License-Identifier: AGPL-3.0-only
/** Impostazioni → Modelli: model roles, chat context window and the two `ai` shared connectors. */
import { api, errMessage } from '../api.js';
import { escHtml, spinner, toast } from '../ui.js';
import { t } from '../i18n.js';
import { getCatalog, sect } from './core.js';
import { renderSharedConnectors } from './connector-forms.js';

// ── 1d. Modelli ──────────────────────────────────────────────────────────────
// The design asks for a ROLE / MODEL / HARNESS / STATE table with six rows
// (conversational assistant, distillation, embedding, voice transcription,
// coding agent, long reflection). Here four appear and without the HARNESS
// column, and the reason is that the others do not exist in this installation:
//
//  · HARNESS is not exposed by any endpoint. mem0-api talks to an
//    OpenAI-compatible URL and does not know — nor can it know — whether behind
//    it there is llama.cpp, vLLM or a remote service. A hand-filled column
//    would be the first thing to become false, and in a settings page a false
//    row is worse than a missing row.
//  · voice transcription, coding agent and long reflection have no
//    connector: transcription goes through pocket-tts-proxy configured in
//    compose, the other two are simply not roles of this backend.
//
// The four roles shown are instead REAL fields of the `llm` connector and of
// the `embeddings` connector, read from the registry.
const MODEL_ROLES = [
  { role: 'chat',     service: 'llm',        field: 'model' },
  { role: 'distill',  service: 'llm',        field: 'distill_model' },
  { role: 'autotag',  service: 'llm',        field: 'autotag_model' },
  { role: 'embed',    service: 'embeddings', field: 'model' },
];

export async function renderModelli(body) {
  await getCatalog();
  // The GET masks secrets but returns the other fields in clear: it is the same
  // call that feeds the forms below, so just one per service.
  const cfg = {};
  for (const key of ['llm', 'embeddings']) {
    try { cfg[key] = (await api(`/v1/services/${encodeURIComponent(key)}`)).config || {}; }
    catch { cfg[key] = null; }
  }

  const rows = MODEL_ROLES.map(r => {
    const c = cfg[r.service];
    const value = c ? c[r.field] : null;
    // Telling the three cases apart matters: an EMPTY role in the registry is not a
    // switched-off role — almost all of this installation takes the model from the
    // compose environment variables, and saying "not configured" would be false.
    const origin = c === null ? 'unknown' : value ? 'set' : 'env';
    const chip = origin === 'set' ? 'set-chip--ok' : origin === 'env' ? 'set-chip--beta' : 'set-chip--warn';
    // Distillation falls back to the chat model when the field is empty: it is the
    // backend's behaviour, and without saying so the row would look inactive.
    const fallback = r.role === 'distill' || r.role === 'autotag';
    return `<tr>
      <td>${escHtml(t(`tab.sistema.role.${r.role}`))}</td>
      <td class="mono mono--model">${escHtml(value || (origin === 'env'
        ? t(fallback ? 'tab.sistema.model.inherited' : 'tab.sistema.model.from_env')
        : '—'))}</td>
      <td class="mono settings-dim">${escHtml(r.service)}.${escHtml(r.field)}</td>
      <td><span class="set-chip ${escHtml(chip)}">${escHtml(t(`tab.sistema.model.state_${origin}`))}</span></td>
    </tr>`;
  }).join('');

  body.innerHTML = `
    ${sect(t('tab.sistema.models.roles_title'), `
      <div class="set-scroll"><table class="set-table">
        <tr><th>${escHtml(t('tab.sistema.models.col_role'))}</th>
            <th>${escHtml(t('tab.sistema.models.col_model'))}</th>
            <th>${escHtml(t('tab.sistema.models.col_field'))}</th>
            <th>${escHtml(t('tab.sistema.models.col_state'))}</th></tr>
        ${rows}
      </table></div>
      <div class="settings-note">${escHtml(t('tab.sistema.models.note'))}</div>`)}

    ${sect(t('tab.sistema.models.context_title'), `<div id="context-limits-box" class="settings-inline"></div>`)}

    ${sect(t('tab.sistema.models.config_title'), `<div id="shared-list">${spinner()}</div>`)}`;

  renderContextLimits(body.querySelector('#context-limits-box'));
  await renderSharedConnectors(body.querySelector('#shared-list'), c => c.category === 'ai');
}

// Chat context window (brain-assist, SPEC §34): cap for local models and for
// cloud ones, safety margin, condensation threshold. Like the extraction
// limits: web first, empty field = environment/default (shown as a
// placeholder). The real validation lives in the server.
const CONTEXT_FIELDS = [
  ['max_tokens', 'max_local'], ['max_tokens_cloud', 'max_cloud'],
  ['margin_pct', 'margin_local'], ['margin_cloud_pct', 'margin_cloud'],
  ['condense_at_pct', 'condense_at'],
];

async function renderContextLimits(host) {
  if (!host) return;
  let cfg = { defaults: {}, limits: {} };
  try { cfg = await api('/v1/settings/context'); } catch { /* defaults below */ }
  const defaults = cfg.defaults || {};
  const limits = cfg.limits || {};
  host.innerHTML = CONTEXT_FIELDS.map(([key, label]) => {
    const [lo, hi] = limits[key] || [0, 1000000];
    return `<label class="settings-field">
      <span>${escHtml(t(`tab.sistema.models.ctx_${label}`))}</span>
      <input id="ctx-${escHtml(key)}" type="number" inputmode="numeric" min="${escHtml(String(lo))}" max="${escHtml(String(hi))}" size="9"
             placeholder="${escHtml(String(defaults[key] ?? ''))}"
             value="${cfg[key] == null ? '' : escHtml(String(cfg[key]))}">
    </label>`;
  }).join('') + `
    <button id="context-limits-save" class="sb-btn" type="button">${escHtml(t('common.save'))}</button>
    <div class="settings-note">${escHtml(t('tab.sistema.models.ctx_note'))}</div>`;
  host.querySelector('#context-limits-save')?.addEventListener('click', async (ev) => {
    const btn = ev.currentTarget;
    const body = {};
    for (const [key] of CONTEXT_FIELDS) {
      const raw = host.querySelector(`#ctx-${key}`)?.value?.trim() || '';
      body[key] = raw === '' ? null : Number(raw);
    }
    btn.disabled = true;
    try {
      await api('/v1/settings/context', { method: 'PATCH', body });
      toast(t('tab.sistema.models.ctx_saved'));
    } catch (e) {
      toast(errMessage(e));
    } finally {
      btn.disabled = false;
    }
  });
}
