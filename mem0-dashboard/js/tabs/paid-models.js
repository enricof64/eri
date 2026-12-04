// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Impostazioni → I miei modelli: cloud models with the person's OWN API key
 * (P3 §5, SPEC §73) — Anthropic, OpenAI, Google Gemini, Mistral, OpenRouter.
 *
 * Every person allowed by `MODEL_BYOK` sees it (brain-assist answers 403
 * `models.forbidden` to anyone else and the page says so). A scope selector
 * shows Personal and the work spaces the person manages: a space's keys are
 * the space's, used by its members in that space only.
 * Adding a provider key or a model needs the dashboard login (web identity):
 * with a bearer token the server answers 403 `models.web_only` and
 * `can_manage` is false, so the card is read-only. The API key is sent once
 * and never shown again: the API returns only its last 4 characters.
 */
import { escHtml, toast, fmtDate } from '../ui.js';
import { t, lang as uiLang } from '../i18n.js';
import { assist } from '../chat/client.js';
import { defaultChoices, levelKey, pickLabel, OFF } from '../chat/reasoning.js';
import { costPerMtok } from '../chat/models.js';
import { samplingHtml, mountSampling } from '../settings/sampling-ui.js';
import { healthLine, healthById, priceInfo, KINDS, CURRENCIES, errorKey, budgetLine, groupModels, modelState, providerBody, prefillCost,
  modelBody, filterCatalog, keyScopes, recommendedSet, pickGroups, pickSummary, rowFacts, fmtCtx,
  allProjectsState, shareMode, sharingBody, personLine, personName } from './paid-models-model.js';
import { spaces as spaceList, spacesEnabled } from '../space-state.js';

// per-provider «add a model» form state, kept across re-renders; `scope` =
// '' (Personal) or the id of a work space whose keys are shown
const ui = { adding: {}, picking: {}, sharing: {}, scope: '', people: [], health: {} };

/** brain-assist in the chosen scope: Personal never sends a space. */
const call = (path, opts = {}) => assist(path, ui.scope ? { ...opts, spaceId: ui.scope } : { ...opts, space: false });

const lang = () => uiLang || 'en';

function errText(e) {
  const k = errorKey(e && e.code);
  if (k) return t(k);
  return t('tab.sistema.paid.error', { message: (e && (e.message || e.code)) || '?' });
}

export async function renderPaidModels(el) {
  if (!el) return;
  const scopes = keyScopes(spaceList(), spacesEnabled());
  if (!scopes.some(s => s.id === ui.scope)) ui.scope = '';
  let data;
  try {
    data = await call('/v1/models/paid');
  } catch (e) {
    el.innerHTML = `<div class="settings-section"><div class="settings-title">${escHtml(t('tab.sistema.paid.title'))}</div>
      <p class="settings-note">${escHtml(e && e.code === 'models.forbidden' ? t('tab.sistema.paid.err.forbidden') : errText(e))}</p></div>`;
    return;
  }
  const manage = !!data.can_manage;
  ui.people = data.people || [];
  ui.canShare = !!data.can_share;
  const kinds = data.kinds && data.kinds.length ? data.kinds : KINDS.map(k => ({ kind: k, label: k }));
  const groups = groupModels(data);
  const lt = data.litellm || {};
  el.innerHTML = `
    <div class="settings-section">
      <div class="settings-title">${escHtml(t('tab.sistema.paid.title'))}</div>
      <p class="settings-note">${escHtml(t('tab.sistema.paid.intro'))}</p>
      <p class="settings-note paid-privacy">${escHtml(t('tab.sistema.paid.privacy'))}</p>
      ${scopes.length > 1 ? `<div class="set-form-row"><label>${escHtml(t('tab.sistema.paid.scope_label'))}
        <select data-paid-scope aria-label="${escHtml(t('tab.sistema.paid.scope_label'))}">${scopes.map(s =>
          `<option value="${escHtml(s.id)}"${s.id === ui.scope ? ' selected' : ''}>${escHtml(s.personal
            ? t('tab.sistema.paid.scope_personal') : t('tab.sistema.paid.scope_space', { name: s.name }))}</option>`).join('')}
        </select></label></div>` : ''}
      ${data.space ? `<div class="settings-note">${escHtml(t('tab.sistema.paid.space_note', { name: data.space.name || '' }))}</div>` : ''}
      ${lt.problem ? `<div class="settings-note">${escHtml(t('tab.sistema.paid.litellm_problem', { problem: lt.problem }))}</div>` : ''}
      ${manage ? '' : `<div class="settings-note">${escHtml(t('tab.sistema.paid.read_only'))}</div>`}
      ${manage ? `<div class="settings-note"><button class="btn btn-sm" data-paid="repair" data-paid-repair hidden>${escHtml(t('tab.sistema.paid.health.repair'))}</button></div>` : ''}
      <div data-paid-allproj-bulk></div>
      <div data-paid-groups></div>
      <div data-paid-add></div>
      <div data-paid-shared></div>
    </div>`;
  // markup built (and escaped) by the helpers below: assigned, not interpolated
  el.querySelector('[data-paid-groups]').innerHTML = groups.length
    ? groups.map(g => groupHtml(g, manage)).join('')
    : `<div class="settings-note">${escHtml(t('tab.sistema.paid.none'))}</div>`;
  el.querySelector('[data-paid-allproj-bulk]').innerHTML = manage && ui.canShare && (data.providers || []).length
    ? allProjectsBulkHtml(data.providers) : '';
  el.querySelector('[data-paid-add]').innerHTML = manage ? addProviderHtml(kinds) : '';
  el.querySelector('[data-paid-shared]').innerHTML = sharedWithMeHtml(data.shared_with_me || []);
  if (manage && groups.some(g => g.models.length)) paintHealth(el);

  Object.keys(ui.picking).forEach(pid => paintPicker(el, pid));
  // SPEC §842: the model's temperature record (the provider owns the range; the owner edits ours and «adjustable»)
  mountSampling(el, (id, b) => call(`/v1/models/paid/models/${encodeURIComponent(id)}`, {
    method: 'PATCH', body: b.reset ? { sampling_reset: b.reset } : { sampling: b.sampling } }),
  { withRange: false, onError: e => toast(errText(e)), onDone: async () => { toast(t('tab.sistema.paid.reasoning.on')); await renderPaidModels(el); } });
  el.onclick = e => onAction(el, e);
  el.oninput = e => { onPickSearch(el, e); onCatalogSearch(el, e); };
  el.onchange = e => {
    const th = e.target.closest('[data-paid-reasoning]');
    if (th) { setReasoning(el, th); return; }
    const rs = e.target.closest('[data-paid-default-reasoning], [data-paid-can-disable]');
    if (rs) { setReasoningSetting(el, rs); return; }
    const ap = e.target.closest('[data-paid-allproj]');
    if (ap) { setAllProjects(el, ap); return; }
    const pc = e.target.closest('[data-paid-cache]');
    if (pc) { setPromptCache(pc); return; }
    const pv = e.target.closest('[data-paid-privacy]');
    if (pv) { setPrivacy(pv); return; }
    const sel = e.target.closest('[data-paid-scope]');
    if (sel) { ui.scope = sel.value; ui.adding = {}; ui.picking = {}; renderPaidModels(el); return; }
    if (onShareChange(el, e)) return;
    if (onPickChange(el, e)) return;
    onCatalogPick(el, e);
  };
}

/** «Is each model usable by ERI?»: registered in LiteLLM, allowed for ERI's key, last refusal. */
async function paintHealth(el) {
  let h;
  try { h = healthById(await call('/v1/models/paid/health')); } catch (_) { return; }
  ui.health = h;
  el.querySelectorAll('[data-paid-model]').forEach(row => {
    const line = healthLine(h[row.dataset.paidModel]);
    const slot = row.querySelector('[data-paid-health]');
    if (!slot) return;
    slot.className = `set-chip set-chip--${line ? line.tone : 'idle'}`;
    slot.textContent = line ? t(line.key, line.vars) : '';
    slot.hidden = !line;
  });
  const bad = Object.values(h).some(m => { const l = healthLine(m); return l && l.tone === 'bad'; });
  const fix = el.querySelector('[data-paid-repair]');
  if (fix) fix.hidden = !bad;
}

/** SPEC §374: the OpenRouter privacy switches of one key (`deny` = exclude providers that keep/train, `zdr`). */
async function setPrivacy(box) {
  box.disabled = true;
  try {
    await call(`/v1/models/paid/providers/${encodeURIComponent(box.dataset.id)}/privacy`,
      { method: 'PATCH', body: { [box.dataset.paidPrivacy]: box.checked } });
    toast(t('tab.sistema.paid.orprivacy.saved'));
  } catch (e) {
    box.checked = !box.checked;
    toast(errText(e));
  } finally { box.disabled = false; }
}

/** SPEC §373: the prompt-cache switch of one key. */
async function setPromptCache(box) {
  box.disabled = true;
  try {
    await call(`/v1/models/paid/providers/${encodeURIComponent(box.dataset.id)}/cache`, { method: 'PATCH', body: { prompt_cache: box.checked } });
    toast(t(box.checked ? 'tab.sistema.paid.cache.on' : 'tab.sistema.paid.cache.off'));
  } catch (e) {
    box.checked = !box.checked;
    toast(errText(e));
  } finally { box.disabled = false; }
}

/** The owner says whether a model can think: the chat then offers its Thinking levels (SPEC §286). */
async function setReasoning(el, box) {
  box.disabled = true;
  try {
    await call(`/v1/models/paid/models/${encodeURIComponent(box.dataset.id)}`, { method: 'PATCH', body: { reasoning: box.checked } });
    toast(t(box.checked ? 'tab.sistema.paid.reasoning.on' : 'tab.sistema.paid.reasoning.off'));
  } catch (e) {
    box.checked = !box.checked;
    toast(errText(e));
  } finally { box.disabled = false; }
}

function groupHtml(g, manage) {
  const p = g.provider;
  const head = p ? providerHtml(p, manage) : `<div class="settings-strong">${escHtml(t('tab.sistema.paid.orphans'))}</div>`;
  const rows = g.models.map(m => modelHtml(m, manage)).join('')
    || (p ? `<div class="settings-note">${escHtml(t('tab.sistema.paid.no_models'))}</div>` : '');
  const add = p && manage ? addModelHtml(p) : '';
  const pick = p && manage ? pickerHtml(p) : '';
  const share = p && manage && ui.canShare ? allProjectsHtml(p) + shareHtml(p) : '';
  return `<div class="settings-row paid-group" data-paid-provider="${escHtml(p ? p.id : '')}" style="display:block">`
    + head + rows + pick + add + share + '</div>';
}

function providerHtml(p, manage) {
  const b = budgetLine(p, lang());
  const name = p.label || p.kind;
  return `<div class="set-form-row">
      <span><b>${escHtml(name)}</b> · ${escHtml(t(`tab.sistema.paid.kind.${p.kind}`, undefined, p.kind))}
        · <code class="settings-mono">…${escHtml(p.key_hint || '')}</code></span>
      <span class="set-chip ${b.over ? 'set-chip--bad' : 'set-chip--ok'}">${escHtml(b.budget
        ? t('tab.sistema.paid.spent_of', { spent: b.spent, budget: b.budget })
        : t('tab.sistema.paid.spent', { spent: b.spent }))}</span>
      ${manage && p.prompt_cache_supported ? `<label class="settings-note" title="${escHtml(t('tab.sistema.paid.cache.hint'))}">
        <input type="checkbox" data-paid-cache data-id="${escHtml(p.id)}"${p.prompt_cache ? ' checked' : ''}> ${escHtml(t('tab.sistema.paid.cache.label'))}</label>` : ''}
      ${manage && p.privacy ? privacyHtml(p) : ''}
      ${manage ? `<button class="btn btn-sm" data-paid="remove-provider" data-id="${escHtml(p.id)}"
          data-name="${escHtml(name)}">${escHtml(t('tab.sistema.paid.remove'))}</button>` : ''}
    </div>`
    + (b.pct !== null ? `<div class="paid-bar${b.over ? ' paid-bar--over' : ''}" role="meter" aria-valuemin="0" aria-valuemax="100"
        aria-valuenow="${escHtml(String(b.pct))}" aria-label="${escHtml(t('tab.sistema.paid.budget_used'))}"><span style="width:${escHtml(String(b.pct))}%"></span></div>` : '')
    + (p.last_error ? `<div class="settings-note paid-err">${escHtml(t('tab.sistema.paid.last_error', { error: p.last_error }))}</div>` : '');
}

/** SPEC §374: the two OpenRouter privacy switches (defaults: exclude = on, ZDR = off). */
function privacyHtml(p) {
  const box = (key, on, label, hint) => `<label class="settings-note" title="${escHtml(hint)}">
        <input type="checkbox" data-paid-privacy="${escHtml(key)}" data-id="${escHtml(p.id)}"${on ? ' checked' : ''}> ${escHtml(label)}</label>`;
  return box('deny', p.privacy.deny, t('tab.sistema.paid.orprivacy.deny'), t('tab.sistema.paid.orprivacy.deny_hint'))
    + box('zdr', p.privacy.zdr, t('tab.sistema.paid.orprivacy.zdr'), t('tab.sistema.paid.orprivacy.zdr_hint'));
}

/** SPEC §373: price source and date, the cache prices, a held-back change (with its buttons), the manual lock. */
function priceHtml(m, manage) {
  const pi = priceInfo(m);
  const cur = (m.cost && m.cost.currency) || 'USD';
  const money = v => (v == null ? '—' : costPerMtok({ input_per_mtok: v, output_per_mtok: v, currency: cur }, lang()).input);
  const parts = [t(pi.sourceKey)];
  if (pi.when) parts.push(fmtDate(new Date(pi.when * 1000)));
  if (pi.cache) parts.push(t('tab.sistema.paid.price.cache', { read: money(pi.cache.read), write: money(pi.cache.write) }));
  let html = `<div class="settings-note paid-price">${escHtml(t('tab.sistema.paid.price.line', { info: parts.join(' · ') }))}`;
  if (pi.manual && manage) {
    html += ` <button class="btn btn-sm" data-paid="price-auto" data-id="${escHtml(m.id)}">${escHtml(t('tab.sistema.paid.price.auto'))}</button>`;
  }
  html += '</div>';
  if (pi.manual && pi.seen && pi.seen.price) {
    html += `<div class="settings-note">${escHtml(t('tab.sistema.paid.price.seen', {
      input: money(pi.seen.price.input_per_mtok), output: money(pi.seen.price.output_per_mtok),
      source: t(`tab.sistema.paid.price.src_${String(pi.seen.source || 'typed').replace('-', '_')}`) }))}</div>`;
  }
  if (pi.pending && pi.pending.price) {
    html += `<div class="settings-note paid-err">${escHtml(t('tab.sistema.paid.price.pending', {
      input: money(pi.pending.price.input_per_mtok), output: money(pi.pending.price.output_per_mtok) }))}
      ${manage ? `<button class="btn btn-sm" data-paid="price-confirm" data-id="${escHtml(m.id)}">${escHtml(t('tab.sistema.paid.price.confirm'))}</button>
      <button class="btn btn-sm" data-paid="price-reject" data-id="${escHtml(m.id)}">${escHtml(t('tab.sistema.paid.price.reject'))}</button>` : ''}</div>`;
  }
  return html;
}

/** A reasoning option as a word: «Off», «High»… (the chat picker's own keys). */
function reasoningWord(o, row) {
  if (!o) return '-';
  const d = row && Array.isArray(row.reasoning_options_detail) && row.reasoning_options_detail.find(x => x.id === o);
  if (d && d.label) return pickLabel(d.label, o);          // SPEC §831: the server's wording
  if (o === OFF) return t('tab.chat.reason_select.off');
  const k = levelKey(o);
  return k ? t(k) : o;
}

/** SPEC §828: «Default reasoning» (only the levels the model supports) and «Can run without reasoning». */
function reasoningSettingsHtml(m) {
  const c = defaultChoices(m);
  if (!c.show) return '';
  const word = v => v === '' ? t('tab.sistema.models.reasoning_class_default', { level: reasoningWord(m.effective_reasoning_level, m) }) : reasoningWord(v, m);
  return `<label class="settings-note paid-think" title="${escHtml(t('tab.sistema.models.reasoning_default_hint'))}">${escHtml(t('tab.sistema.models.reasoning_default_label'))}
      <select data-paid-default-reasoning data-id="${escHtml(m.id)}">${c.options.map(v =>
        `<option value="${escHtml(v)}"${v === c.saved ? ' selected' : ''}>${escHtml(word(v))}</option>`).join('')}</select></label>
    <label class="settings-note paid-think"><input type="checkbox" data-paid-can-disable data-id="${escHtml(m.id)}"${m.can_disable_thinking ? ' checked' : ''}> ${escHtml(t('tab.sistema.models.reasoning_can_disable'))}</label>`;
}

/** Saves the model's default reasoning or whether it can run without reasoning (SPEC §828), then redraws the page. */
async function setReasoningSetting(el, ctl) {
  ctl.disabled = true;
  const body = ctl.matches('[data-paid-can-disable]') ? { can_disable_thinking: ctl.checked } : { default_reasoning_level: ctl.value };
  try {
    await call(`/v1/models/paid/models/${encodeURIComponent(ctl.dataset.id)}`, { method: 'PATCH', body });
    toast(t('tab.sistema.paid.reasoning.on'));
    renderPaidModels(el);
  } catch (e) {
    toast(errText(e));
  } finally { ctl.disabled = false; }
}

function modelHtml(m, manage) {
  const st = modelState(m);
  const c = costPerMtok(m.cost, lang());
  const uses = (m.uses || []).map(u => t(`tab.sistema.paid.use.${u}`, undefined, u)).join(', ');
  return `<div class="set-form-row paid-model" data-paid-model="${escHtml(m.id)}">
      <span><b>${escHtml(m.label || m.upstream || m.id)}</b> · <code class="settings-mono">${escHtml(m.id)}</code>
        ${uses ? `· ${escHtml(uses)}` : ''}
        ${c ? `· ${escHtml(t('tab.sistema.paid.cost_mtok', c))}` : ''}</span>
      <span class="set-chip set-chip--${escHtml(st.tone)}">${escHtml(t(st.key))}</span>
      <span data-paid-health hidden></span>
      ${manage && (m.uses || []).includes('chat') ? `<label class="settings-note paid-think" title="${escHtml(t('tab.sistema.paid.reasoning.hint'))}">
        <input type="checkbox" data-paid-reasoning data-id="${escHtml(m.id)}"${m.reasoning ? ' checked' : ''}> ${escHtml(t('tab.sistema.paid.reasoning.label'))}</label>` : ''}
      ${manage && m.reasoning ? reasoningSettingsHtml(m) : ''}
      ${manage ? `<button class="btn btn-sm" data-paid="toggle-model" data-id="${escHtml(m.id)}" data-enabled="${m.enabled === false ? '0' : '1'}">${escHtml(
        t(m.enabled === false ? 'tab.sistema.paid.enable' : 'tab.sistema.paid.disable'))}</button>
        <button class="btn btn-sm" data-paid="remove-model" data-id="${escHtml(m.id)}"
          data-name="${escHtml(m.label || m.id)}">${escHtml(t('tab.sistema.paid.remove'))}</button>` : ''}
    </div>`
    + (manage && (m.uses || []).includes('chat') ? samplingHtml(m.id, m.sampling, { withRange: false }) : '')
    + priceHtml(m, manage)
    + (m.zdr_blocked ? `<div class="settings-note paid-err">${escHtml(t('tab.sistema.paid.orprivacy.zdr_blocked'))}</div>` : '')
    + (m.last_error ? `<div class="settings-note paid-err">${escHtml(t('tab.sistema.paid.last_error', { error: m.last_error }))}</div>` : '');
}

// ── sharing a key with the other people (SPEC §200), administrator only ──────────────────────────────

/** SPEC §73.9: the administrator's switch «Usa in tutti i progetti» on one Personal key. */
function allProjectsHtml(p) {
  return `<div class="paid-allproj"><label><input type="checkbox" data-paid-allproj="${escHtml(p.id)}"${p.all_projects ? ' checked' : ''}>
      <b>${escHtml(t('tab.sistema.paid.allproj.label'))}</b></label>
      <div class="settings-note">${escHtml(t('tab.sistema.paid.allproj.note'))}</div></div>`;
}

/** The bulk row: every Personal key at once. */
function allProjectsBulkHtml(providers) {
  const st = allProjectsState(providers);
  return `<div class="set-form-row paid-allproj-bulk">
      <span class="settings-note">${escHtml(t(`tab.sistema.paid.allproj.state.${st}`))}</span>
      ${st === 'all' ? '' : `<button class="btn btn-sm" data-paid="allproj-bulk" data-on="1">${escHtml(t('tab.sistema.paid.allproj.bulk_on'))}</button>`}
      ${st === 'none' ? '' : `<button class="btn btn-sm" data-paid="allproj-bulk" data-on="0">${escHtml(t('tab.sistema.paid.allproj.bulk_off'))}</button>`}
    </div>`;
}

async function setAllProjects(el, box) {
  box.disabled = true;
  try {
    await call(`/v1/models/paid/providers/${encodeURIComponent(box.dataset.paidAllproj)}/all-projects`,
      { method: 'PUT', body: { enabled: box.checked } });
    toast(t(box.checked ? 'tab.sistema.paid.allproj.on' : 'tab.sistema.paid.allproj.off'));
  } catch (e) {
    box.checked = !box.checked;
    toast(errText(e));
  } finally { box.disabled = false; }
  await renderPaidModels(el);
}

function shareHtml(p) {
  const st = ui.sharing[p.id] || { mode: shareMode(p), people: Array.isArray(p.shared_with) ? p.shared_with : [],
    per_user: p.per_user_monthly_budget ? String(p.per_user_monthly_budget) : '' };
  const cur = p.currency || 'USD';
  const modes = [['private', 'tab.sistema.paid.share.private'], ['all', 'tab.sistema.paid.share.all'],
    ['people', 'tab.sistema.paid.share.people']];
  const peopleHtml = st.mode === 'people' ? `<div class="set-form-row">${ui.people.length ? ui.people.map(x =>
    `<label><input type="checkbox" data-share-person="${escHtml(x.id)}"${st.people.includes(x.id) ? ' checked' : ''}> ${escHtml(x.name)}</label>`).join(' ')
    : `<span class="settings-note">${escHtml(t('tab.sistema.paid.share.no_people'))}</span>`}</div>` : '';
  const capHtml = st.mode !== 'private' ? `<div class="set-form-row">
      <input class="search-input" data-share-cap type="text" inputmode="decimal" value="${escHtml(st.per_user)}"
             placeholder="${escHtml(t('tab.sistema.paid.share.per_user', { currency: cur }))}"
             aria-label="${escHtml(t('tab.sistema.paid.share.per_user', { currency: cur }))}">
      <span class="settings-note">${escHtml(t('tab.sistema.paid.share.cap_note'))}</span></div>` : '';
  const spend = (p.spent_by_person || []).length ? `<div class="settings-note">${escHtml(t('tab.sistema.paid.share.spend'))} ${
    p.spent_by_person.map(r => {
      const l = personLine(r.amount, p.per_user_monthly_budget, cur, lang());
      return `<span class="set-chip ${l.over ? 'set-chip--bad' : 'set-chip--ok'}">${escHtml(personName(ui.people, r.user))}: ${escHtml(
        l.budget ? t('tab.sistema.paid.spent_of', { spent: l.spent, budget: l.budget }) : l.spent)}</span>`;
    }).join(' ')}</div>` : '';
  return `<div class="paid-share" data-paid-share="${escHtml(p.id)}">
      <div class="settings-strong">${escHtml(t('tab.sistema.paid.share.title'))}</div>
      <div class="settings-note">${escHtml(t('tab.sistema.paid.share.note'))}</div>
      <div class="set-form-row">${modes.map(([v, key]) =>
        `<label><input type="radio" name="share-mode-${escHtml(p.id)}" data-share-mode="${v}"${st.mode === v ? ' checked' : ''}> ${escHtml(t(key))}</label>`).join(' ')}</div>`
    + peopleHtml + capHtml
    + `<div class="set-form-row"><button class="btn btn-primary btn-sm" data-paid="save-share" data-id="${escHtml(p.id)}">${escHtml(t('tab.sistema.paid.share.save'))}</button></div>`
    + spend + '</div>';
}

/** «Condivisi con te»: the keys another person shared with the viewer — models, own month, own budget. Never a key. */
function sharedWithMeHtml(rows) {
  if (!rows.length) return '';
  return `<div class="settings-row" style="display:block"><div class="settings-strong">${escHtml(t('tab.sistema.paid.share.with_me'))}</div>`
    + rows.map(r => {
      const l = personLine(r.spent_month, r.per_user_monthly_budget, r.currency, lang());
      const names = (r.models || []).filter(m => m.enabled !== false).map(m => m.label).join(', ');
      return `<div class="set-form-row"><span><b>${escHtml(r.label || r.kind)}</b>${names ? ` · ${escHtml(names)}` : ''}</span>
        <span class="set-chip ${l.over ? 'set-chip--bad' : 'set-chip--ok'}">${escHtml(l.budget
          ? t('tab.sistema.paid.share.my_month_of', { spent: l.spent, budget: l.budget })
          : t('tab.sistema.paid.share.my_month', { spent: l.spent }))}</span></div>`
        + (l.pct !== null ? `<div class="paid-bar${l.over ? ' paid-bar--over' : ''}" role="meter" aria-valuemin="0" aria-valuemax="100"
          aria-valuenow="${escHtml(String(l.pct))}" aria-label="${escHtml(t('tab.sistema.paid.budget_used'))}"><span style="width:${escHtml(String(l.pct))}%"></span></div>` : '');
    }).join('') + '</div>';
}

/** Keeps the editor's draft (mode, ticked people, budget) while it is redrawn. */
function onShareChange(el, e) {
  const box = e.target.closest('[data-paid-share]');
  if (!box) return false;
  const pid = box.dataset.paidShare;
  const st = ui.sharing[pid] || {};
  const mode = box.querySelector('[data-share-mode]:checked');
  ui.sharing[pid] = { mode: mode ? mode.dataset.shareMode : 'private',
    people: [...box.querySelectorAll('[data-share-person]:checked')].map(x => x.dataset.sharePerson),
    per_user: (box.querySelector('[data-share-cap]') || { value: st.per_user || '' }).value };
  if (e.target.closest('[data-share-mode]')) renderPaidModels(el);     // the people / budget rows follow the mode
  return true;
}

// ── the model picker (SPEC §194): tick the models you want, from the provider's whole catalog ──────────

function pickerHtml(p) {
  const k = ui.picking[p.id];
  if (!k) {
    return `<div class="set-form-row"><button class="btn btn-primary btn-sm" data-paid="open-picker" data-id="${escHtml(p.id)}">${escHtml(
      t('tab.sistema.paid.pick.open'))}</button></div>`;
  }
  if (k.loading) return `<div class="settings-note">${escHtml(t('tab.sistema.paid.catalog_loading'))}</div>`;
  if (k.error) {
    return `<div class="settings-note paid-err">${escHtml(k.error)}</div><div class="set-form-row">
      <button class="btn btn-sm" data-paid="close-picker" data-id="${escHtml(p.id)}">${escHtml(t('common.cancel'))}</button></div>`;
  }
  const radiosHtml = [['all', 'tab.sistema.paid.pick.filter_all'], ['rec', 'tab.sistema.paid.pick.filter_rec'],
    ['sel', 'tab.sistema.paid.pick.filter_sel']].map(([v, key]) =>
    '<label><input type="radio" name="pick-only-' + escHtml(p.id) + '" data-pick-only="' + v + '"' + (k.only === v ? ' checked' : '')
    + '> ' + escHtml(t(key)) + '</label>').join('');
  return `<div class="paid-picker" data-paid-picker="${escHtml(p.id)}">
      <div class="settings-note">${escHtml(t('tab.sistema.paid.pick.hint'))}</div>
      <div class="set-form-row">
        <input class="search-input" data-pick-q type="search" value="${escHtml(k.q)}" autocomplete="off"
               placeholder="${escHtml(t('tab.sistema.paid.search'))}" aria-label="${escHtml(t('tab.sistema.paid.search'))}">
        ${radiosHtml}
        <button class="btn btn-sm" data-paid="pick-recommended" data-id="${escHtml(p.id)}">${escHtml(t('tab.sistema.paid.pick.rec_btn'))}</button>
        <button class="btn btn-sm" data-paid="pick-clear" data-id="${escHtml(p.id)}">${escHtml(t('tab.sistema.paid.pick.clear_btn'))}</button>
      </div>
      <div class="paid-pick-list" data-pick-list style="max-height:360px;overflow:auto"></div>
      <div class="set-form-row">
        <button class="btn btn-primary btn-sm" data-paid="save-picker" data-id="${escHtml(p.id)}" data-pick-save></button>
        <button class="btn btn-sm" data-paid="close-picker" data-id="${escHtml(p.id)}">${escHtml(t('common.cancel'))}</button>
        <span class="settings-note" data-pick-count></span>
      </div>
    </div>`;
}

/** The list and the counter of one open picker, redrawn alone (the search box keeps its focus). */
function paintPicker(el, pid) {
  const k = ui.picking[pid];
  const box = el.querySelector(`[data-paid-picker="${CSS.escape(pid)}"]`);
  if (!k || !box) return;
  const groups = pickGroups(k.results, { q: k.q, only: k.only, picked: k.picked });
  const row = r => {
    const f = rowFacts(r);
    const c = costPerMtok(r.cost, lang());
    const factsHtml = [
      r.recommended ? `<span class="set-chip set-chip--ok">${escHtml(t('tab.sistema.paid.pick.recommended'))}</span>` : '',
      f.free ? `<span class="set-chip">${escHtml(t('tab.sistema.paid.pick.free'))}</span>` : '',
      f.chatOnly ? `<span class="set-chip">${escHtml(t('tab.sistema.paid.pick.chat_only'))}</span>` : '',
      !f.priced ? `<span class="set-chip set-chip--bad">${escHtml(t('tab.sistema.paid.pick.no_price'))}</span>` : '',
    ].join(' ');
    const isOn = k.picked.has(r.upstream);
    return `<label class="paid-pick-row" style="display:flex;gap:8px;align-items:baseline;padding:2px 0">
      <input type="checkbox" data-pick-up="${escHtml(r.upstream)}"${isOn ? ' checked' : ''}${f.priced ? '' : ' disabled'}>
      <span><b>${escHtml(r.label || r.upstream)}</b> <code class="settings-mono">${escHtml(r.upstream)}</code>
        ${c ? `· ${escHtml(t('tab.sistema.paid.cost_mtok', c))}` : ''}${f.ctx ? ` · ${escHtml(fmtCtx(f.ctx))}` : ''} ${factsHtml}</span></label>`;
  };
  box.querySelector('[data-pick-list]').innerHTML = groups.length
    ? groups.map(g => `<div class="settings-strong" style="margin-top:6px">${escHtml(g.vendor || '—')} <span class="settings-note">(${escHtml(String(g.rows.length))})</span></div>`
      + g.rows.map(row).join('')).join('')
    : `<div class="settings-note">${escHtml(t('tab.sistema.paid.pick.none'))}</div>`;
  const s = pickSummary(k.picked, k.initial);
  const save = box.querySelector('[data-pick-save]');
  save.textContent = t('tab.sistema.paid.pick.save', { add: s.add, remove: s.remove });
  save.disabled = !s.changed;
  box.querySelector('[data-pick-count]').textContent = t('tab.sistema.paid.pick.selected_n', { n: s.total });
}

/** Opens the picker of a provider: its whole catalog, and what is already registered ticked. */
async function openPicker(el, pid) {
  ui.picking[pid] = { loading: true };
  await renderPaidModels(el);
  try {
    const [cat, cur] = await Promise.all([call(`/v1/models/paid/providers/${encodeURIComponent(pid)}/catalog`), call('/v1/models/paid')]);
    const initial = new Set((cur.models || []).filter(m => m.provider_id === pid).map(m => m.upstream));
    ui.picking[pid] = { loading: false, error: '', results: cat.results || [], q: '', only: 'all',
      initial, picked: new Set(initial) };
  } catch (e) {
    ui.picking[pid] = { loading: false, error: errText(e) };
  }
  await renderPaidModels(el);
  paintPicker(el, pid);
}

function addModelHtml(p) {
  const a = ui.adding[p.id];
  if (!a) {
    return `<div class="set-form-row"><button class="btn btn-sm" data-paid="open-catalog" data-id="${escHtml(p.id)}">${escHtml(
      t('tab.sistema.paid.add_model'))}</button></div>`;
  }
  if (a.loading) return `<div class="settings-note">${escHtml(t('tab.sistema.paid.catalog_loading'))}</div>`;
  const list = filterCatalog(a.results, a.q);
  const opts = [`<option value="">${escHtml(t('tab.sistema.paid.pick_model'))}</option>`].concat(list.map(r =>
    `<option value="${escHtml(r.upstream)}"${r.upstream === a.upstream ? ' selected' : ''}>${escHtml(
      r.label && r.label !== r.upstream ? `${r.label} — ${r.upstream}` : r.upstream)}</option>`)).join('');
  const entry = (a.results || []).find(r => r.upstream === a.upstream) || null;
  const pre = prefillCost(entry);
  const costHelp = pre.known ? t('tab.sistema.paid.cost_from_catalog') : t('tab.sistema.paid.cost_type');
  return `<form class="paid-add-model" data-paid-form="${escHtml(p.id)}">
      ${a.error ? `<div class="settings-note paid-err">${escHtml(a.error)}</div>` : ''}
      <div class="set-form-row">
        <input class="search-input" name="q" type="search" value="${escHtml(a.q || '')}" autocomplete="off"
               placeholder="${escHtml(t('tab.sistema.paid.search'))}" aria-label="${escHtml(t('tab.sistema.paid.search'))}">
        <select name="upstream" aria-label="${escHtml(t('tab.sistema.paid.pick_model'))}">` + opts + `</select>
      </div>
      <div class="set-form-row">
        <input class="search-input" name="label" type="text" maxlength="80" value="${escHtml(a.label || (entry && entry.label) || '')}"
               placeholder="${escHtml(t('tab.sistema.paid.model_label'))}" aria-label="${escHtml(t('tab.sistema.paid.model_label'))}">
        <label><input type="checkbox" name="uses" value="chat" checked> ${escHtml(t('tab.sistema.paid.use.chat'))}</label>
        <label><input type="checkbox" name="uses" value="code"> ${escHtml(t('tab.sistema.paid.use.code'))}</label>
        <label><input type="checkbox" name="code_roles" value="executor" checked> ${escHtml(t('tab.sistema.paid.role.executor'))}</label>
        <label><input type="checkbox" name="code_roles" value="planner"> ${escHtml(t('tab.sistema.paid.role.planner'))}</label>
      </div>
      <div class="set-form-row">
        <input class="search-input" name="input_per_mtok" type="text" inputmode="decimal" value="${escHtml(pre.input)}"
               placeholder="${escHtml(t('tab.sistema.paid.cost_in'))}" aria-label="${escHtml(t('tab.sistema.paid.cost_in'))}">
        <input class="search-input" name="output_per_mtok" type="text" inputmode="decimal" value="${escHtml(pre.output)}"
               placeholder="${escHtml(t('tab.sistema.paid.cost_out'))}" aria-label="${escHtml(t('tab.sistema.paid.cost_out'))}">
        <input class="search-input" name="note" type="text" maxlength="200"
               placeholder="${escHtml(t('tab.sistema.paid.note'))}" aria-label="${escHtml(t('tab.sistema.paid.note'))}">
      </div>
      <div class="settings-note">${escHtml(costHelp)}</div>
      <div class="set-form-row">
        <button type="button" class="btn btn-primary btn-sm" data-paid="add-model" data-id="${escHtml(p.id)}">${escHtml(t('tab.sistema.paid.add'))}</button>
        <button type="button" class="btn btn-sm" data-paid="close-catalog" data-id="${escHtml(p.id)}">${escHtml(t('common.cancel'))}</button>
      </div>
    </form>`;
}

function addProviderHtml(kinds) {
  const kindOpts = kinds.filter(k => KINDS.includes(k.kind)).map(k =>
    `<option value="${escHtml(k.kind)}">${escHtml(k.label || k.kind)}</option>`).join('');
  const curOpts = CURRENCIES.map(c => `<option value="${escHtml(c)}">${escHtml(c)}</option>`).join('');
  const pages = kinds.filter(k => /^https:\/\//.test(k.key_hint_url || ''))
    .map(k => `${escHtml(k.label || k.kind)}: ${escHtml(k.key_hint_url)}`).join(' · ');
  return `<div class="settings-row" data-paid-new style="display:block">
      <div class="settings-strong">${escHtml(t('tab.sistema.paid.add_provider'))}</div>
      <div class="set-form-row">
        <select name="kind" aria-label="${escHtml(t('tab.sistema.paid.kind_label'))}">` + kindOpts + `</select>
        <input class="search-input" name="label" type="text" maxlength="60"
               placeholder="${escHtml(t('tab.sistema.paid.provider_label'))}" aria-label="${escHtml(t('tab.sistema.paid.provider_label'))}">
        <input class="search-input" name="api_key" type="password" autocomplete="off" spellcheck="false"
               placeholder="${escHtml(t('tab.sistema.paid.api_key'))}" aria-label="${escHtml(t('tab.sistema.paid.api_key'))}">
      </div>
      <div class="set-form-row">
        <input class="search-input" name="monthly_budget" type="text" inputmode="decimal"
               placeholder="${escHtml(t('tab.sistema.paid.monthly_budget'))}" aria-label="${escHtml(t('tab.sistema.paid.monthly_budget'))}">
        <select name="currency" aria-label="${escHtml(t('tab.sistema.paid.currency'))}">` + curOpts + `</select>
        <button class="btn btn-primary btn-sm" data-paid="add-provider">${escHtml(t('tab.sistema.paid.add'))}</button>
      </div>
      <div class="settings-note">${escHtml(t('tab.sistema.paid.key_note'))}</div>
      ${pages ? `<div class="settings-note">${escHtml(t('tab.sistema.paid.key_pages'))} ${pages}</div>` : ''}
    </div>`;
}

async function loadCatalog(el, pid) {
  ui.adding[pid] = { loading: true, results: [], q: '', upstream: '', error: '' };
  await renderPaidModels(el);
  try {
    const d = await call(`/v1/models/paid/providers/${encodeURIComponent(pid)}/catalog`);
    ui.adding[pid] = { loading: false, results: d.results || [], q: '', upstream: '', error: '' };
  } catch (e) {
    ui.adding[pid] = { loading: false, results: [], q: '', upstream: '', error: errText(e) };
  }
}

function formValues(form) {
  const v = n => (form.querySelector(`[name="${n}"]`) || {}).value || '';
  const checked = n => [...form.querySelectorAll(`[name="${n}"]:checked`)].map(x => x.value);
  return { label: v('label'), upstream: v('upstream'), input_per_mtok: v('input_per_mtok'),
    output_per_mtok: v('output_per_mtok'), note: v('note'), uses: checked('uses'), code_roles: checked('code_roles') };
}

async function onAction(el, e) {
  const b = e.target.closest('[data-paid]');
  if (!b) return;
  e.preventDefault();
  const act = b.dataset.paid;
  const id = b.dataset.id || '';
  b.disabled = true;
  try {
    if (act === 'open-picker') { await openPicker(el, id); return; }
    else if (act === 'close-picker') { delete ui.picking[id]; }
    else if (act === 'pick-recommended' || act === 'pick-clear') {
      const k = ui.picking[id];
      if (!k || !k.results) return;
      if (act === 'pick-clear') k.picked = new Set();
      else recommendedSet(k.results).forEach(u => k.picked.add(u));
      paintPicker(el, id);
      return;
    } else if (act === 'save-picker') {
      const k = ui.picking[id];
      if (!k || !k.results) return;
      const out = await call(`/v1/models/paid/providers/${encodeURIComponent(id)}/selection`,
        { body: { upstreams: [...k.picked] } });
      delete ui.picking[id];
      toast(t('tab.sistema.paid.pick.saved', { added: out.added.length, removed: out.removed.length }));
      if (out.skipped && out.skipped.length) {
        toast(t('tab.sistema.paid.pick.skipped', { n: out.skipped.length, list: out.skipped.map(s => s.upstream).slice(0, 4).join(', ') }));
      }
    }
    else if (act === 'price-auto' || act === 'price-confirm' || act === 'price-reject') {
      await call(`/v1/models/paid/models/${encodeURIComponent(id)}`,
        { method: 'PATCH', body: { price_action: act.slice('price-'.length) } });
      toast(t('tab.sistema.paid.price.done'));
    }
    else if (act === 'repair') {
      const r = await call('/v1/models/paid/reconcile', { method: 'POST' });
      toast(t('tab.sistema.paid.health.repaired', { state: r.ok ? 'OK' : (r.error || '?') }));
    }
    else if (act === 'save-share') {
      const box = el.querySelector(`[data-paid-share="${CSS.escape(id)}"]`);
      const mode = box.querySelector('[data-share-mode]:checked');
      const r = sharingBody({ mode: mode ? mode.dataset.shareMode : 'private',
        people: [...box.querySelectorAll('[data-share-person]:checked')].map(x => x.dataset.sharePerson),
        per_user: (box.querySelector('[data-share-cap]') || {}).value || '' });
      if (r.error) { toast(t(r.error)); return; }
      await call(`/v1/models/paid/providers/${encodeURIComponent(id)}/sharing`, { method: 'PUT', body: r.body });
      delete ui.sharing[id];
      toast(t('tab.sistema.paid.share.saved'));
    }
    else if (act === 'allproj-bulk') {
      await call('/v1/models/paid/all-projects', { method: 'PUT', body: { enabled: b.dataset.on === '1' } });
      toast(t(b.dataset.on === '1' ? 'tab.sistema.paid.allproj.on' : 'tab.sistema.paid.allproj.off'));
    }
    else if (act === 'open-catalog') { await loadCatalog(el, id); }
    else if (act === 'close-catalog') { delete ui.adding[id]; }
    else if (act === 'remove-provider') {
      if (!confirm(t('tab.sistema.paid.remove_provider_confirm', { name: b.dataset.name || '' }))) return;
      await call(`/v1/models/paid/providers/${encodeURIComponent(id)}`, { method: 'DELETE' });
      delete ui.adding[id];
      toast(t('tab.sistema.paid.removed'));
    } else if (act === 'remove-model') {
      if (!confirm(t('tab.sistema.paid.remove_model_confirm', { name: b.dataset.name || '' }))) return;
      await call(`/v1/models/paid/models/${encodeURIComponent(id)}`, { method: 'DELETE' });
      toast(t('tab.sistema.paid.removed'));
    } else if (act === 'toggle-model') {
      const enabled = b.dataset.enabled !== '1';
      await call(`/v1/models/paid/models/${encodeURIComponent(id)}`, { method: 'PATCH', body: { enabled } });
    } else if (act === 'add-provider') {
      const box = el.querySelector('[data-paid-new]');
      const v = n => (box.querySelector(`[name="${n}"]`) || {}).value || '';
      const r = providerBody({ kind: v('kind'), label: v('label'), api_key: v('api_key'),
        monthly_budget: v('monthly_budget'), currency: v('currency') });
      if (r.error) { toast(t(r.error)); return; }
      const p = await call('/v1/models/paid/providers', { body: r.body });
      const key = box.querySelector('[name="api_key"]');
      if (key) key.value = '';
      toast(t('tab.sistema.paid.provider_added', { name: p.label || p.kind || '' }));
      await openPicker(el, p.id);     // SPEC §194: a key brings its catalog: pick the models right away
      return;
    } else if (act === 'add-model') {
      const form = el.querySelector(`[data-paid-form="${CSS.escape(id)}"]`);
      const a = ui.adding[id] || {};
      const f = formValues(form);
      const entry = (a.results || []).find(r => r.upstream === f.upstream) || null;
      const r = modelBody(id, entry, f);
      if (r.error) { toast(t(r.error)); return; }
      const m = await call('/v1/models/paid/models', { body: r.body });
      delete ui.adding[id];
      toast(t('tab.sistema.paid.model_added', { name: m.label || m.id || '' }));
    }
    await renderPaidModels(el);
  } catch (err) {
    toast(errText(err));
  } finally {
    b.disabled = false;
  }
}

/** Typing in the picker's search box narrows its list (no full re-render: keeps the focus). */
function onPickSearch(el, e) {
  const q = e.target.closest('[data-pick-q]');
  const box = q && q.closest('[data-paid-picker]');
  if (!box) return;
  const k = ui.picking[box.dataset.paidPicker];
  if (!k) return;
  k.q = q.value;
  paintPicker(el, box.dataset.paidPicker);
}

/** A tick or a filter change in the picker; true when it was one. */
function onPickChange(el, e) {
  const box = e.target.closest('[data-paid-picker]');
  if (!box) return false;
  const pid = box.dataset.paidPicker;
  const k = ui.picking[pid];
  if (!k) return true;
  const tick = e.target.closest('[data-pick-up]');
  const only = e.target.closest('[data-pick-only]');
  if (tick) {
    if (tick.checked) k.picked.add(tick.dataset.pickUp); else k.picked.delete(tick.dataset.pickUp);
    const s = pickSummary(k.picked, k.initial);
    const save = box.querySelector('[data-pick-save]');
    save.textContent = t('tab.sistema.paid.pick.save', { add: s.add, remove: s.remove });
    save.disabled = !s.changed;
    box.querySelector('[data-pick-count]').textContent = t('tab.sistema.paid.pick.selected_n', { n: s.total });
  } else if (only) {
    k.only = only.dataset.pickOnly;
    paintPicker(el, pid);
  }
  return true;
}

/** Typing in the catalog search narrows the select (no full re-render: keeps the focus). */
function onCatalogSearch(el, e) {
  const q = e.target.closest('[name="q"]');
  const form = q && q.closest('[data-paid-form]');
  if (!form) return;
  const a = ui.adding[form.dataset.paidForm];
  if (!a) return;
  a.q = q.value;
  const sel = form.querySelector('[name="upstream"]');
  const list = filterCatalog(a.results, a.q);
  sel.innerHTML = [`<option value="">${escHtml(t('tab.sistema.paid.pick_model'))}</option>`].concat(list.map(r =>
    `<option value="${escHtml(r.upstream)}"${r.upstream === a.upstream ? ' selected' : ''}>${escHtml(
      r.label && r.label !== r.upstream ? `${r.label} — ${r.upstream}` : r.upstream)}</option>`)).join('');
}

/** Picking a catalog model fills its label and (when the provider gives it) its cost. */
function onCatalogPick(el, e) {
  const sel = e.target.closest('[name="upstream"]');
  const form = sel && sel.closest('[data-paid-form]');
  if (!form) return;
  const a = ui.adding[form.dataset.paidForm];
  if (!a) return;
  a.upstream = sel.value;
  const entry = (a.results || []).find(r => r.upstream === a.upstream) || null;
  const pre = prefillCost(entry);
  const set = (n, v) => { const x = form.querySelector(`[name="${n}"]`); if (x) x.value = v; };
  if (entry && entry.label) set('label', entry.label);
  set('input_per_mtok', pre.input);
  set('output_per_mtok', pre.output);
}
