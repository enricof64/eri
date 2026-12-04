// SPDX-License-Identifier: AGPL-3.0-only
/** Impostazioni → Modelli: model roles, chat context window and the two `ai` shared connectors. */
import { api, errMessage } from '../api.js';
import { assist } from '../chat/client.js';
import * as LM from './local-models-model.js';
import { escHtml, spinner, toast } from '../ui.js';
import { t } from '../i18n.js';
import { OFF, levelKey, defaultChoices, reasoningCaps, optionText } from '../chat/reasoning.js';
import { renderJobModels } from './job-models.js';
import { samplingHtml, mountSampling } from './sampling-ui.js';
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

/** A reasoning option as a word: «Off», «High»… (the chat picker's own keys). */
function reasoningWord(o, details) {
  if (!o) return '-';
  // the server's wording for THIS model (reasoning_options_detail), the locale words only on an older server
  const d = details && details[o];
  if (d && d.label) return optionText(o, details).text;
  if (o === OFF) return t('tab.chat.reason_select.off');
  const k = levelKey(o);
  return k ? t(k) : o;
}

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

    ${sect(t('tab.sistema.models.jobs_title'), `<div id="job-models-box">${spinner()}</div>`)}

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
  renderJobModels(body.querySelector('#job-models-box'));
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
  // the people the owner can pick (the list Settings → People & access reads); without it the cell shows the ids as chips only
  let people = [];
  try { people = LM.peopleList(await api('/v1/users/?active=true')); } catch { /* chips of ids, no list */ }
  const tt = k => t(`tab.sistema.models.${k}`);
  const chipsHtml = ids => {
    const chips = LM.peopleChips(ids, people);
    if (!chips.length) return `<span class="set-chip lm-chip lm-chip--all">${escHtml(tt('people_everybody'))}</span>`;
    return chips.map(c => `<span class="set-chip lm-chip${c.known ? '' : ' lm-chip--muted'}" title="${escHtml(c.known ? c.id : tt('people_unknown'))}">${escHtml(c.label)}</span>`).join('');
  };
  const peopleCellHtml = m => {
    const chipRowHtml = chipsHtml(m.users);
    return `<div class="lm-people" data-people>
      <input type="hidden" data-users value="${escHtml(LM.serializePeople(m.users))}">
      <div class="lm-chips" data-chips>${chipRowHtml}</div>
      <button type="button" class="btn btn-sm" data-people-open aria-haspopup="dialog" aria-expanded="false"
        aria-label="${escHtml(m.label + ' ' + tt('local_col_people'))}">${escHtml(tt('people_choose'))}</button>
      <div class="lm-pop" role="dialog" aria-label="${escHtml(tt('local_col_people'))}" data-pop hidden></div></div>`;
  };
  const popHtml = ids => {
    const q = (host.querySelector('[data-people-q]') || {}).value || '';
    const opts = LM.filterPeople(people, q).map(p => ({ p, on: ids.includes(p.id) })).map(({ p, on }) => `<label class="lm-opt"><input type="checkbox" data-person="${escHtml(p.id)}"${on ? ' checked' : ''}>
        <span class="lm-av" aria-hidden="true">${escHtml(LM.initials(p.name))}</span><span>${escHtml(p.name)}</span></label>`).join('');
    const searchHtml = LM.needsSearch(people)
      ? `<input type="search" data-people-q value="${escHtml(q)}" placeholder="${escHtml(tt('people_search'))}" aria-label="${escHtml(tt('people_search'))}">` : '';
    const listHtml = opts || `<div class="settings-dim">${escHtml(tt('people_none'))}</div>`;
    return `${searchHtml}<div class="lm-list">${listHtml}</div>
      <div class="settings-dim lm-note">${escHtml(tt('people_note'))}</div>`;
  };
  const reasoningCellHtml = m => {
    const c = defaultChoices({ reasoning_options: m.reasoningOptions, default_reasoning_level: m.reasoningDefault });
    if (!c.show) return '<span class="settings-dim">-</span>';
    const caps = reasoningCaps({ supports_thinking: true, reasoning_options: m.reasoningOptions, reasoning_options_detail: m.reasoningDetail });
    const details = caps ? caps.details : {};
    const opt = v => v === '' ? t('tab.sistema.models.reasoning_class_default', { level: reasoningWord(m.reasoningEffective, details) }) : reasoningWord(v, details);
    return `<select data-reasoning aria-label="${escHtml(m.label + ' ' + tt('local_col_reasoning'))}">${c.options.map(v =>
      `<option value="${escHtml(v)}"${v === c.saved ? ' selected' : ''}>${escHtml(opt(v))}</option>`).join('')}</select>`;
  };
  const surfaceHeadHtml = LM.SURFACES.map(s => `<th>${escHtml(tt('local_col_' + s))}</th>`).join('');
  const infoText = m => [m.size, m.vision ? tt('local_vision') : '', m.context ? `${Math.round(m.context / 1024)}k` : '',
    m.inRegistry ? '' : tt('local_not_in_registry')].filter(Boolean).join(' · ');
  const rowsHtml = doc.models.map(m => ({ m, reasoningHtml: reasoningCellHtml(m), peopleHtml: peopleCellHtml(m) })).map(({ m, reasoningHtml, peopleHtml }) => `<tr data-model="${escHtml(m.id)}">
      <td><input type="text" data-label size="18" maxlength="60" value="${escHtml(m.label)}" aria-label="${escHtml(tt('local_col_model'))}">
        <div class="mono settings-dim">${escHtml(m.id)}</div></td>
      <td class="settings-dim">${escHtml(infoText(m))}</td>
      ${LM.SURFACES.map(s => `<td><input type="checkbox" data-surface="${escHtml(s)}"${m.surfaces[s] ? ' checked' : ''}
        aria-label="${escHtml(m.label + ' ' + tt('local_col_' + s))}"></td>`).join('')}
      <td>${peopleHtml}</td>
      <td>${reasoningHtml}</td>
    </tr>`).join('');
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
        // SPEC §842: the Chat temperature is the model's own setting (Sampling, above), not the surface's
        if (s === 'chat' && k === 'temperature') return `<td class="settings-dim" title="${escHtml(tt('local_chat_temp_note'))}">-</td>`;
        return `<td><input type="text" inputmode="decimal" size="5" data-param="${escHtml(k)}"
          placeholder="${escHtml(String(cell.defaults[k] ?? ''))}" value="${cell.stored[k] == null ? '' : escHtml(String(cell.stored[k]))}"
          title="${escHtml(`${r.min ?? ''} – ${r.max ?? ''}`)}"></td>`;
      }).join('')}</tr>`).join('')}</table>
      <button class="sb-btn" type="button" data-save-sampling="${escHtml(s)}">${escHtml(t('common.save'))}</button></div>`).join('');
  // SPEC §842: the model's own temperature record (vendor figure next to ours, range, adjustable, reset to vendor)
  const modelSamplingHtml = doc.models.map(m => ({ m, bodyHtml: samplingHtml(m.id, m.sampling) })).filter(x => x.bodyHtml)
    .map(({ m, bodyHtml }) => `<div class="settings-subsect"><h4>${escHtml(m.label)}</h4>${bodyHtml}</div>`).join('');
  const modelSamplingBlockHtml = modelSamplingHtml ? `<h3>${escHtml(t('tab.sistema.models.sampling.title'))}</h3>${modelSamplingHtml}` : '';
  const filterHtml = doc.models.length > 6
    ? `<input type="search" id="local-filter" placeholder="${escHtml(tt('local_search'))}" aria-label="${escHtml(tt('local_search'))}">` : '';
  host.innerHTML = `
    ${doc.problem ? `<div class="settings-note">${escHtml(doc.problem)}</div>` : ''}
    <div class="settings-note">${escHtml(tt('local_note'))}</div>
    ${filterHtml}
    ${doc.models.length ? `<div class="set-scroll"><table class="set-table" id="local-models-table">
      <tr><th>${escHtml(tt('local_col_model'))}</th><th>${escHtml(tt('local_col_info'))}</th>${surfaceHeadHtml}<th>${escHtml(tt('local_col_people'))}</th><th>${escHtml(tt('local_col_reasoning'))}</th></tr>${rowsHtml}</table></div>
      <button class="sb-btn" type="button" id="local-save">${escHtml(t('common.save'))}</button>`
      : `<div class="empty">${escHtml(tt('local_empty'))}</div>`}
    <h3>${escHtml(tt('local_default_title'))}</h3>${defaultsHtml}
    ${modelSamplingBlockHtml}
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
  // the «People» picker: one popover open at a time; the hidden input stays the value the save path reads
  const closePop = (focus = false) => {
    host.querySelectorAll('[data-pop]:not([hidden])').forEach(pop => {
      pop.hidden = true;
      const btn = pop.parentElement.querySelector('[data-people-open]');
      btn.setAttribute('aria-expanded', 'false');
      if (focus) btn.focus();
    });
  };
  const idsOf = cell => LM.parseUsers(cell.querySelector('[data-users]').value);
  const paintPop = cell => { cell.querySelector('[data-pop]').innerHTML = popHtml(idsOf(cell)); };
  host.addEventListener('click', ev => {
    const open = ev.target.closest('[data-people-open]');
    if (!open) { if (!ev.target.closest('[data-pop]')) closePop(); return; }
    const cell = open.closest('[data-people]');
    const wasOpen = !cell.querySelector('[data-pop]').hidden;
    closePop();
    if (wasOpen) return;
    paintPop(cell);
    cell.querySelector('[data-pop]').hidden = false;
    open.setAttribute('aria-expanded', 'true');
    (cell.querySelector('[data-people-q], [data-person]') || open).focus();
  });
  host.addEventListener('change', ev => {
    const box = ev.target.closest('[data-person]');
    if (!box) return;
    const cell = box.closest('[data-people]');
    const ids = LM.togglePerson(idsOf(cell), box.dataset.person);
    cell.querySelector('[data-users]').value = LM.serializePeople(ids);
    cell.querySelector('[data-chips]').innerHTML = chipsHtml(ids);
  });
  host.addEventListener('input', ev => {
    if (!ev.target.matches('[data-people-q]')) return;
    const cell = ev.target.closest('[data-people]');
    paintPop(cell);
    const q = cell.querySelector('[data-people-q]');
    q.focus(); q.setSelectionRange(q.value.length, q.value.length);
  });
  host.addEventListener('keydown', ev => {
    const pop = ev.target.closest('[data-pop]');
    if (!pop) return;
    if (ev.key === 'Escape') { ev.stopPropagation(); closePop(true); return; }
    if (ev.key !== 'ArrowDown' && ev.key !== 'ArrowUp') return;
    const items = [...pop.querySelectorAll('[data-people-q], [data-person]')];
    const at = items.indexOf(ev.target);
    const next = items[Math.max(0, Math.min(items.length - 1, at + (ev.key === 'ArrowDown' ? 1 : -1)))];
    if (next) { ev.preventDefault(); next.focus(); }
  });
  host.querySelector('#local-save')?.addEventListener('click', () => done(async () => {
    for (const tr of host.querySelectorAll('tr[data-model]')) {
      const sw = Object.fromEntries(LM.SURFACES.map(s => [s, tr.querySelector(`[data-surface="${escHtml(s)}"]`).checked]));
      const m = doc.models.find(x => x.id === tr.dataset.model);
      const typed = tr.querySelector('[data-label]').value.trim();
      const rsel = tr.querySelector('[data-reasoning]');
      const rChanged = !!(rsel && m && rsel.value !== defaultChoices({ reasoning_options: m.reasoningOptions, default_reasoning_level: m.reasoningDefault }).saved);
      const body = LM.modelPatch(sw, tr.querySelector('[data-users]').value, m && typed === m.label ? null : typed, rChanged ? rsel.value : null);
      // only rows that changed are written (an untouched seed model stays «not stored»)
      if (m && !('label' in body) && !rChanged && LM.SURFACES.every(s => m.surfaces[s] === body[s]) && m.users.join(',') === body.users.join(',')) continue;
      await assist(`/v1/models/local/models/${encodeURIComponent(tr.dataset.model).replace(/%2F/g, '/')}`, { method: 'PATCH', body });
    }
    const defaults = Object.fromEntries(LM.SURFACES.map(s => [s, host.querySelector(`[data-default="${escHtml(s)}"]`).value]));
    await assist('/v1/models/local/defaults', { method: 'PUT', body: defaults });
  }));
  mountSampling(host, (id, b) => assist(`/v1/models/local/models/${encodeURIComponent(id).replace(/%2F/g, '/')}`, {
    method: 'PATCH', body: b.reset ? { sampling_reset: b.reset } : { sampling_model: b.sampling } }),
  { onError: e => toast(errMessage(e)), onDone: async () => { toast(tt('local_saved')); await renderLocalModels(host); } });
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
