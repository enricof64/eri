// SPDX-License-Identifier: AGPL-3.0-only
/** Impostazioni → Modelli: model roles, chat context window and the two `ai` shared connectors. */
import { api, errMessage } from '../api.js';
import { assist } from '../chat/client.js';
import * as LM from './local-models-model.js';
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
    ${sect(t('tab.sistema.models.local_title'), `<div id="local-models-box">${spinner()}</div>`)}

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

  renderLocalModels(body.querySelector('#local-models-box'));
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

// ── Local models (brain-assist `/v1/models/local`, owner only) ───────────────
// ONE list for ERI Chat, ERI Code and QuERI, and their sampling per surface. Everything is decided on the server;
// this page only edits (js/settings/local-models-model.js has the pure parts).
async function renderLocalModels(host) {
  if (!host) return;
  let doc;
  try {
    doc = LM.normalize(await assist('/v1/models/local'));
  } catch (e) {
    host.innerHTML = `<div class="settings-note">${escHtml(e && e.status === 403 ? t('tab.sistema.models.local_forbidden')
      : t('tab.sistema.models.local_error', { message: errMessage(e) }))}</div>`;
    return;
  }
  const tt = k => t(`tab.sistema.models.${k}`);
  const surfaceHeadHtml = LM.SURFACES.map(s => `<th>${escHtml(tt('local_col_' + s))}</th>`).join('');
  const infoText = m => [m.size, m.vision ? tt('local_vision') : '', m.mtp ? tt('local_mtp') : '',
    m.loaded === null ? '' : m.loaded ? tt('local_loaded') : tt('local_on_demand'),
    m.inRegistry ? '' : tt('local_not_in_registry')].filter(Boolean).join(' · ');
  const thinkLabel = { on: tt('local_thinking_on'), off: tt('local_thinking_off'), effort: tt('local_effort') };
  // the model behind a nickname: a select of the llama-swap models; the nickname's own thinking defaults beside it
  const behindHtml = m => {
    const ids = doc.swapModels.includes(m.model) || !m.model ? doc.swapModels : [m.model, ...doc.swapModels];
    const selHtml = ids.length ? `<select data-behind aria-label="${escHtml(tt('local_col_behind'))}">${ids.map(id =>
      `<option value="${escHtml(id)}"${id === m.model ? ' selected' : ''}>${escHtml(id)}</option>`).join('')}</select>`
      : `<span class="mono">${escHtml(m.model)}</span>`;
    const line = LM.thinkingLine(m.thinking, thinkLabel);
    const warnHtml = LM.NICKNAME_RX.test(m.id) || !m.model ? '' : `<div class="settings-dim">${escHtml(tt('local_legacy_name'))}</div>`;
    return `${selHtml}<div class="settings-dim">${escHtml(m.modelLabel)}${line ? ' · ' + escHtml(line) : ''}</div>${warnHtml}`;
  };
  const rowsHtml = doc.models.map(m => { const cellHtml = behindHtml(m); return `<tr data-model="${escHtml(m.id)}">
      <td><strong>${escHtml(m.label)}</strong><div class="mono settings-dim">${escHtml(m.id)}</div></td>
      <td>${cellHtml}</td>
      <td class="settings-dim">${escHtml(infoText(m))}</td>
      ${LM.SURFACES.map(s => `<td><input type="checkbox" data-surface="${escHtml(s)}"${m.surfaces[s] ? ' checked' : ''}
        aria-label="${escHtml(m.label + ' ' + tt('local_col_' + s))}"></td>`).join('')}
      <td><input type="text" data-users size="14" value="${escHtml(m.users.join(', '))}" aria-label="${escHtml(tt('local_col_people'))}"></td>
    </tr>`; }).join('');
  const defaultsHtml = LM.SURFACES.map(s => `<label class="settings-field"><span>${escHtml(tt('local_surface_' + s))}</span>
      <select data-default="${escHtml(s)}"><option value="">${escHtml(tt('local_default_none'))}</option>${doc.models
        .filter(m => m.surfaces[s]).map(m => `<option value="${escHtml(m.id)}"${doc.defaults[s] === m.id ? ' selected' : ''}>${escHtml(m.label)}</option>`).join('')}
      </select></label>`).join('');
  const samplingHtml = LM.SURFACES.map(s => `<div class="settings-subsect" data-sampling="${escHtml(s)}">
      <h4>${escHtml(tt('local_surface_' + s))}</h4>
      <table class="set-table"><tr><th></th>${LM.PARAMS.map(k => `<th>${escHtml(tt('local_param_' + k))}</th>`).join('')}</tr>
      ${LM.MODES.map(mode => `<tr data-mode="${escHtml(mode)}"><td>${escHtml(tt('local_mode_' + mode))}</td>${LM.PARAMS.map(k => {
        const cell = doc.sampling[s][mode];
        const r = doc.ranges[k] || {};
        return `<td><input type="text" inputmode="decimal" size="5" data-param="${escHtml(k)}"
          placeholder="${escHtml(String(cell.defaults[k] ?? ''))}" value="${cell.stored[k] == null ? '' : escHtml(String(cell.stored[k]))}"
          title="${escHtml(`${r.min ?? ''} – ${r.max ?? ''}`)}"></td>`;
      }).join('')}</tr>`).join('')}</table>
      <button class="sb-btn" type="button" data-save-sampling="${escHtml(s)}">${escHtml(t('common.save'))}</button></div>`).join('');
  const filterHtml = doc.models.length > 6
    ? `<input type="search" id="local-filter" placeholder="${escHtml(tt('local_search'))}" aria-label="${escHtml(tt('local_search'))}">` : '';
  host.innerHTML = `
    ${doc.problem ? `<div class="settings-note">${escHtml(doc.problem)}</div>` : ''}
    <div class="settings-note">${escHtml(tt('local_note'))}</div>
    ${filterHtml}
    ${doc.models.length ? `<div class="set-scroll"><table class="set-table" id="local-models-table">
      <tr><th>${escHtml(tt('local_col_model'))}</th><th>${escHtml(tt('local_col_behind'))}</th><th>${escHtml(tt('local_col_info'))}</th>${surfaceHeadHtml}<th>${escHtml(tt('local_col_people'))}</th></tr>${rowsHtml}</table></div>
      <button class="sb-btn" type="button" id="local-save">${escHtml(t('common.save'))}</button>`
      : `<div class="empty">${escHtml(tt('local_empty'))}</div>`}
    <h3>${escHtml(tt('local_default_title'))}</h3>${defaultsHtml}
    <h3>${escHtml(tt('local_sampling_title'))}</h3><div class="settings-note">${escHtml(tt('local_sampling_note'))}</div>${samplingHtml}`;

  const done = async (fn) => {
    try { await fn(); toast(tt('local_saved')); await renderLocalModels(host); } catch (e) { toast(errMessage(e)); }
  };
  host.querySelector('#local-filter')?.addEventListener('input', ev => {
    const q = ev.target.value.trim().toLowerCase();
    host.querySelectorAll('#local-models-table tr[data-model]').forEach(tr => {
      tr.hidden = !!q && !tr.textContent.toLowerCase().includes(q);
    });
  });
  host.querySelector('#local-save')?.addEventListener('click', () => done(async () => {
    for (const tr of host.querySelectorAll('tr[data-model]')) {
      const sw = Object.fromEntries(LM.SURFACES.map(s => [s, tr.querySelector(`[data-surface="${escHtml(s)}"]`).checked]));
      const body = LM.modelPatch(sw, tr.querySelector('[data-users]').value);
      const m = doc.models.find(x => x.id === tr.dataset.model);
      const behind = tr.querySelector('[data-behind]');
      if (m && behind && behind.value !== m.model) {
        const res = await assist(`/v1/models/local/nicknames/${encodeURIComponent(m.id)}`, { method: 'PUT', body: { model: behind.value } });
        (res.warnings || []).forEach(w => toast(w));
      }
      // only rows that changed are written (an untouched seed model stays «not stored»)
      if (m && LM.SURFACES.every(s => m.surfaces[s] === body[s]) && m.users.join(',') === body.users.join(',')) continue;
      await assist(`/v1/models/local/models/${encodeURIComponent(tr.dataset.model).replace(/%2F/g, '/')}`, { method: 'PATCH', body });
    }
    const defaults = Object.fromEntries(LM.SURFACES.map(s => [s, host.querySelector(`[data-default="${escHtml(s)}"]`).value]));
    await assist('/v1/models/local/defaults', { method: 'PUT', body: defaults });
  }));
  host.querySelectorAll('[data-save-sampling]').forEach(btn => btn.addEventListener('click', () => done(async () => {
    const s = btn.dataset.saveSampling;
    const values = {};
    host.querySelectorAll(`[data-sampling="${escHtml(s)}"] tr[data-mode]`).forEach(tr => {
      values[tr.dataset.mode] = Object.fromEntries([...tr.querySelectorAll('[data-param]')].map(i => [i.dataset.param, i.value]));
    });
    let body;
    try { body = LM.samplingBody(values, doc.ranges); } catch (e) { throw new Error(t('tab.sistema.models.local_bad_number', { param: e.message })); }
    await assist(`/v1/models/local/sampling/${s}`, { method: 'PUT', body });
  })));
}
