// SPDX-License-Identifier: MPL-2.0
/** Impostazioni → Servizi → ERI Search: provider order policy, caps, cost, cache and client tokens (administrators). The keys are
 *  shown by NAME and by "present or not"; no value is ever read or typed here. */
import { assist } from '../chat/client.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { sect } from './core.js';
import { POLICIES, buildChange, rows } from './search-gateway-model.js';

const BASE = '/v1/app/search/gateway';

function providerRow(r) {
  const id = `sg-${r.name}`;
  const keyHtml = r.needsKey
    ? `<span class="settings-note">${escHtml(t('tab.sistema.search.key_name'))} <code>${escHtml(r.keyEnv)}</code> `
      + `<span class="conn-chip ${r.keyPresent ? 'conn--ok' : 'conn--off'}">${escHtml(t(r.keyPresent ? 'tab.sistema.search.key_present' : 'tab.sistema.search.key_missing'))}</span></span>`
    : '';
  const warnHtml = r.uncapped ? `<div class="settings-note settings-err">${escHtml(t('tab.sistema.search.uncapped'))}</div>` : '';
  return `<div class="settings-row settings-row--center" data-sg-row="${escHtml(r.name)}">`
    + `<label class="settings-key settings-key--auto"><input type="checkbox" data-sg="${escHtml(id)}-enabled" ${r.enabled ? 'checked' : ''}> ${escHtml(r.name)}</label>`
    + `<input class="search-input" style="max-width:90px" type="number" min="0" step="1" aria-label="${escHtml(t('tab.sistema.search.daily'))}" placeholder="${escHtml(t('tab.sistema.search.daily'))}" data-sg="${escHtml(id)}-daily" value="${escHtml(r.daily)}">`
    + `<input class="search-input" style="max-width:100px" type="number" min="0" step="1" aria-label="${escHtml(t('tab.sistema.search.monthly'))}" placeholder="${escHtml(t('tab.sistema.search.monthly'))}" data-sg="${escHtml(id)}-monthly" value="${escHtml(r.monthly)}">`
    + (r.quota ? `<input class="search-input" style="max-width:90px" type="text" inputmode="decimal" aria-label="${escHtml(t('tab.sistema.search.cost'))}" placeholder="${escHtml(t('tab.sistema.search.cost'))}" data-sg="${escHtml(id)}-cost" value="${escHtml(r.cost)}">` : '')
    + keyHtml + '</div>' + warnHtml;
}

function readForm(body, view) {
  const q = k => body.querySelector(`[data-sg="${k}"]`);
  const providers = {};
  for (const r of rows(view)) {
    const id = `sg-${r.name}`;
    providers[r.name] = {
      enabled: q(`${escHtml(id)}-enabled`)?.checked,
      daily: q(`${escHtml(id)}-daily`)?.value, monthly: q(`${escHtml(id)}-monthly`)?.value, cost: q(`${escHtml(id)}-cost`)?.value,
    };
  }
  return { policy: q('policy')?.value, providers, ceiling: q('ceiling')?.value, cacheEntries: q('cache')?.value };
}

export async function renderSearchGateway(body) {
  let view;
  try { view = await assist(BASE); } catch { body.innerHTML = ''; return; }   // off, not an administrator, or unreachable: nothing to show
  const eff = view.effective || {};
  const optionsHtml = POLICIES.map(p => `<option value="${escHtml(p)}" ${eff.policy === p ? 'selected' : ''}>${escHtml(t(`tab.sistema.search.policy.${p}`))}</option>`).join('');
  const restartHtml = view.restart_required
    ? `<div class="settings-note" data-sg-restart>${escHtml(t('tab.sistema.search.restart_needed'))} <button class="btn btn-sm" data-sg-restart-btn>${escHtml(t('tab.sistema.search.restart'))}</button></div>` : '';
  body.innerHTML = sect(t('tab.sistema.search.title'),
    `<p class="settings-note">${escHtml(t('tab.sistema.search.intro'))}</p>`
    + `<div class="settings-row settings-row--center"><label class="settings-key settings-key--auto" for="sg-policy">${escHtml(t('tab.sistema.search.policy_label'))}</label>`
    + `<select id="sg-policy" class="search-input" data-sg="policy">${optionsHtml}</select></div>`
    + rows(view).map(providerRow).join('')
    + `<div class="settings-row settings-row--center"><label class="settings-key settings-key--auto" for="sg-ceiling">${escHtml(t('tab.sistema.search.ceiling'))}</label>`
    + `<input id="sg-ceiling" class="search-input" style="max-width:100px" type="text" inputmode="decimal" data-sg="ceiling" value="${escHtml(eff.budget?.monthly_ceiling ?? 0)}">`
    + `<label class="settings-key settings-key--auto" for="sg-cache">${escHtml(t('tab.sistema.search.cache_entries'))}</label>`
    + `<input id="sg-cache" class="search-input" style="max-width:100px" type="number" min="1" step="1" data-sg="cache" value="${escHtml(eff.cache?.max_entries ?? 2000)}"></div>`
    + `<p class="settings-note">${escHtml(t('tab.sistema.search.secrets_note'))}</p>`
    + `<div class="settings-row"><button class="btn btn-sm" data-sg-save>${escHtml(t('tab.sistema.search.save'))}</button> `
    + `<button class="btn btn-sm" data-sg-clear>${escHtml(t('tab.sistema.search.clear_cache'))}</button></div>`
    + restartHtml + '<div data-sg-tokens></div>');
  body.querySelector('[data-sg-save]')?.addEventListener('click', async () => {
    const r = buildChange(readForm(body, view));
    if (r.error) { toast(t('tab.sistema.search.invalid', { field: r.error })); return; }
    try { await assist(BASE, { method: 'PUT', body: r.change }); toast(t('tab.sistema.search.saved')); }
    catch (e) { toast(e.message || t('tab.sistema.search.error')); }
    renderSearchGateway(body);
  });
  body.querySelector('[data-sg-clear]')?.addEventListener('click', async () => {
    try { await assist(`${BASE}/cache/clear`, { method: 'POST', body: {} }); toast(t('tab.sistema.search.cache_cleared')); }
    catch (e) { toast(e.message || t('tab.sistema.search.error')); }
  });
  body.querySelector('[data-sg-restart-btn]')?.addEventListener('click', async () => {
    try { await assist(`${BASE}/restart`, { method: 'POST', body: {} }); toast(t('tab.sistema.search.restarting')); }
    catch (e) { toast(e.message || t('tab.sistema.search.error')); }
  });
  await renderTokens(body.querySelector('[data-sg-tokens]'));
}

async function renderTokens(el) {
  let list;
  try { list = (await assist(`${BASE}/tokens`)).tokens || []; } catch { el.innerHTML = ''; return; }
  const row = x => `<div class="settings-row settings-row--center"><span class="settings-key settings-key--auto">${escHtml(x.name)}</span>`
    + `<span class="settings-note">${escHtml(x.revoked ? t('tab.sistema.search.token_revoked') : t('tab.sistema.search.token_calls', { n: x.quota_calls_this_month }))}</span>`
    + (x.revoked ? '' : `<button class="btn btn-sm" data-sg-revoke="${escHtml(x.name)}">${escHtml(t('tab.sistema.search.revoke'))}</button>`) + '</div>';
  el.innerHTML = `<h4>${escHtml(t('tab.sistema.search.tokens'))}</h4><p class="settings-note">${escHtml(t('tab.sistema.search.tokens_note'))}</p>`
    + list.map(row).join('')
    + `<div class="settings-row settings-row--center"><input class="search-input" style="max-width:180px" data-sg-newname placeholder="${escHtml(t('tab.sistema.search.token_name'))}" aria-label="${escHtml(t('tab.sistema.search.token_name'))}">`
    + `<button class="btn btn-sm" data-sg-add>${escHtml(t('tab.sistema.search.token_add'))}</button></div><div data-sg-shown></div>`;
  el.querySelector('[data-sg-add]')?.addEventListener('click', async () => {
    const name = el.querySelector('[data-sg-newname]').value.trim();
    try {
      const r = await assist(`${BASE}/tokens`, { method: 'POST', body: { name } });
      await renderTokens(el);
      // the value is shown once, here, and nowhere else
      el.querySelector('[data-sg-shown]').innerHTML = `<p class="settings-note">${escHtml(t('tab.sistema.search.token_once'))} <code>${escHtml(r.token)}</code></p>`;
    } catch (e) { toast(e.message || t('tab.sistema.search.error')); }
  });
  el.querySelectorAll('[data-sg-revoke]').forEach(b => b.addEventListener('click', async () => {
    try { await assist(`${BASE}/tokens/${encodeURIComponent(b.dataset.sgRevoke)}`, { method: 'DELETE' }); await renderTokens(el); }
    catch (e) { toast(e.message || t('tab.sistema.search.error')); }
  }));
}
