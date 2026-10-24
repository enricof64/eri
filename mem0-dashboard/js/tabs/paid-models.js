/**
 * Impostazioni → I miei modelli: cloud models with the person's OWN API key
 * (P3 §5, SPEC §73) — Anthropic, OpenAI, Google Gemini, OpenRouter.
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
import { escHtml, toast } from '../ui.js';
import { t, lang as uiLang } from '../i18n.js';
import { assist } from '../chat/client.js';
import { costPerMtok } from '../chat/models.js';
import { KINDS, CURRENCIES, errorKey, budgetLine, groupModels, modelState, providerBody, prefillCost,
  modelBody, filterCatalog, keyScopes } from './paid-models-model.js';
import { spaces as spaceList, spacesEnabled } from '../space-state.js';

// per-provider «add a model» form state, kept across re-renders; `scope` =
// '' (Personal) or the id of a work space whose keys are shown
const ui = { adding: {}, scope: '' };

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
      <div data-paid-groups></div>
      <div data-paid-add></div>
    </div>`;
  // markup built (and escaped) by the helpers below: assigned, not interpolated
  el.querySelector('[data-paid-groups]').innerHTML = groups.length
    ? groups.map(g => groupHtml(g, manage)).join('')
    : `<div class="settings-note">${escHtml(t('tab.sistema.paid.none'))}</div>`;
  el.querySelector('[data-paid-add]').innerHTML = manage ? addProviderHtml(kinds) : '';

  el.onclick = e => onAction(el, e);
  el.oninput = e => onCatalogSearch(el, e);
  el.onchange = e => {
    const sel = e.target.closest('[data-paid-scope]');
    if (sel) { ui.scope = sel.value; ui.adding = {}; renderPaidModels(el); return; }
    onCatalogPick(el, e);
  };
}

function groupHtml(g, manage) {
  const p = g.provider;
  const head = p ? providerHtml(p, manage) : `<div class="settings-strong">${escHtml(t('tab.sistema.paid.orphans'))}</div>`;
  const rows = g.models.map(m => modelHtml(m, manage)).join('')
    || (p ? `<div class="settings-note">${escHtml(t('tab.sistema.paid.no_models'))}</div>` : '');
  const add = p && manage ? addModelHtml(p) : '';
  return `<div class="settings-row paid-group" data-paid-provider="${escHtml(p ? p.id : '')}" style="display:block">`
    + head + rows + add + '</div>';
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
      ${manage ? `<button class="btn btn-sm" data-paid="remove-provider" data-id="${escHtml(p.id)}"
          data-name="${escHtml(name)}">${escHtml(t('tab.sistema.paid.remove'))}</button>` : ''}
    </div>`
    + (b.pct !== null ? `<div class="paid-bar${b.over ? ' paid-bar--over' : ''}" role="meter" aria-valuemin="0" aria-valuemax="100"
        aria-valuenow="${escHtml(String(b.pct))}" aria-label="${escHtml(t('tab.sistema.paid.budget_used'))}"><span style="width:${escHtml(String(b.pct))}%"></span></div>` : '')
    + (p.last_error ? `<div class="settings-note paid-err">${escHtml(t('tab.sistema.paid.last_error', { error: p.last_error }))}</div>` : '');
}

function modelHtml(m, manage) {
  const st = modelState(m);
  const c = costPerMtok(m.cost, lang());
  const uses = (m.uses || []).map(u => t(`tab.sistema.paid.use.${u}`, undefined, u)).join(', ');
  return `<div class="set-form-row paid-model">
      <span><b>${escHtml(m.label || m.upstream || m.id)}</b> · <code class="settings-mono">${escHtml(m.id)}</code>
        ${uses ? `· ${escHtml(uses)}` : ''}
        ${c ? `· ${escHtml(t('tab.sistema.paid.cost_mtok', c))}` : ''}</span>
      <span class="set-chip set-chip--${escHtml(st.tone)}">${escHtml(t(st.key))}</span>
      ${manage ? `<button class="btn btn-sm" data-paid="toggle-model" data-id="${escHtml(m.id)}" data-enabled="${m.enabled === false ? '0' : '1'}">${escHtml(
        t(m.enabled === false ? 'tab.sistema.paid.enable' : 'tab.sistema.paid.disable'))}</button>
        <button class="btn btn-sm" data-paid="remove-model" data-id="${escHtml(m.id)}"
          data-name="${escHtml(m.label || m.id)}">${escHtml(t('tab.sistema.paid.remove'))}</button>` : ''}
    </div>`
    + (m.last_error ? `<div class="settings-note paid-err">${escHtml(t('tab.sistema.paid.last_error', { error: m.last_error }))}</div>` : '');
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
    if (act === 'open-catalog') { await loadCatalog(el, id); }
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
