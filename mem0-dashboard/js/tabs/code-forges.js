// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Impostazioni → I miei collegamenti → «ERI Code: GitHub e Forgejo».
 *
 * Only the Code owner sees this block (brain-assist answers 403/503 to anyone
 * else and the block is simply not drawn). Adding or removing a token needs
 * the dashboard login (OIDC identity): with a bearer token, or on the LAN port
 * without identity, the cards are read-only — same rule as the phone roles.
 * The token is sent once and never shown again: the API returns only a prefix.
 */
import { escHtml, toast } from '../ui.js';
import { t, d as fmtDate } from '../i18n.js';
import { assist } from '../chat/client.js';
import { PROVIDERS, byProvider, checkStatus, looksLikeUrl, forgejoTokenPage, connectionBody, duplicates }
  from './code-forges-model.js';
import { isApp } from './github-connect-model.js';

const errText = e => (e && (e.message || e.code)) || '';

export async function renderCodeForges(el) {
  if (!el) return;
  let data, usage;
  try {
    data = await assist('/v1/code/connections');
  } catch {
    el.innerHTML = '';            // not the Code owner, Code not configured, or no assist here
    return;
  }
  // Load usage info (ignore errors — no usage info if the endpoint fails)
  try {
    const resp = await assist('/v1/code/connections/usage');
    usage = (resp && resp.usage) || {};
  } catch {
    usage = {};
  }
  const groups = byProvider(data.connections);
  const manage = !!data.can_manage;
  const defs = data.defaults || {};
  const dups = duplicates(data.connections || []);
  el.innerHTML = `
    <div class="settings-section">
      <div class="settings-title">${escHtml(t('tab.sistema.code.title'))}</div>
      <p class="settings-note">${escHtml(t('tab.sistema.code.intro'))}</p>
      ${data.encryption ? '' : `<div class="settings-note">${escHtml(t('tab.sistema.code.no_key'))}</div>`}
      ${manage ? '' : `<div class="settings-note">${escHtml(t('tab.sistema.code.read_only'))}</div>`}
      <div data-cards></div>
    </div>`;
  // cards are markup built (and escaped) by card(): appended, not interpolated
  el.querySelector('[data-cards]').innerHTML = PROVIDERS.map(p => card(p, groups[p], manage, defs, usage, dups)).join('');

  el.onclick = async e => {
    const b = e.target.closest('[data-forge]');
    if (!b) return;
    const act = b.dataset.forge;
    b.disabled = true;
    try {
      if (act === 'test') {
        const c = await assist(`/v1/code/connections/${encodeURIComponent(b.dataset.id)}/test`, { method: 'POST' });
        const st = checkStatus(c);
        toast(t(st.key, st.params));
      } else if (act === 'remove') {
        if (!confirm(t('tab.sistema.code.remove_confirm', { name: b.dataset.name || '' }))) return;
        await assist(`/v1/code/connections/${encodeURIComponent(b.dataset.id)}`, { method: 'DELETE' });
        toast(t('tab.sistema.code.removed'));
      } else if (act === 'add') {
        const prov = b.dataset.provider;
        const box = el.querySelector(`[data-card="${prov}"]`);
        const val = n => (box.querySelector(`[name="${n}"]`) || {}).value || '';
        const body = connectionBody(prov, { token: val('token'), label: val('label'),
          base_url: val('base_url'), public_url: val('public_url') });
        if (!body.token) { toast(t('tab.sistema.code.token_missing')); return; }
        if (prov === 'forgejo' && (!looksLikeUrl(body.base_url) || !looksLikeUrl(body.public_url, { optional: true }))) {
          toast(t('tab.sistema.code.bad_url')); return;
        }
        const c = await assist('/v1/code/connections', { body });
        toast(t('tab.sistema.code.added', { login: c.login || '' }));
      }
      await renderCodeForges(el);
    } catch (err) {
      toast(t('tab.sistema.code.error', { message: errText(err) }));
    } finally {
      b.disabled = false;
    }
  };
}

function card(provider, conns, manage, defs, usage, dups) {
  usage = usage || {};
  // SPEC §95.6: connections with the same provider and name are told apart
  const dupIds = new Set(Object.values(dups || {}).flat().filter(c => c.provider === provider).map(c => c.id));
  const dupNotice = dupIds.size ? `<div class="settings-note">${escHtml(t('tab.sistema.code.duplicates'))}</div>` : '';

  const rows = conns.map(c => {
    const st = checkStatus(c);
    const name = c.label || c.login || c.provider;
    const dup = dupIds.has(c.id);
    const u = usage[c.id] || {};
    const spaces = (u.spaces || []).map(s => s.name || s.id).join(', ');
    const created = c.created ? fmtDate(c.created * 1000, { dateStyle: 'short' }) : '';
    const updated = c.updated ? fmtDate(c.updated * 1000, { dateStyle: 'short' }) : '';
    const datesHtml = dup && (created || updated) ? `<div class="settings-note">${created ? escHtml(t('tab.sistema.code.created')) + ': ' + escHtml(created) : ''}`
      + `${updated ? ' · ' + escHtml(t('tab.sistema.code.updated')) + ': ' + escHtml(updated) : ''}</div>` : '';
    const usageHtml = !dup ? '' : `<div class="settings-note">${escHtml(u.linked && u.linked > 0
      ? t('tab.sistema.code.in_use', { spaces }) : t('tab.sistema.code.not_used'))}</div>`;

    return `
      <div class="set-form-row">
        <span><b>${escHtml(name)}</b> · ${escHtml(c.web_url || '')}
          · <code class="settings-mono">${escHtml(c.token_hint || '')}</code></span>
        <span class="set-chip ${st.ok ? 'set-chip--ok' : 'set-chip--bad'}">${escHtml(t(st.key, st.params))}</span>
        <button class="btn btn-sm" data-forge="test" data-id="${escHtml(c.id)}">${escHtml(t('tab.sistema.code.test'))}</button>
        ${isApp(c) ? `<span class="settings-note">${escHtml(t('tab.sistema.github.via_connect'))}</span>` : ''}
        ${manage && !isApp(c) ? `<button class="btn btn-sm" data-forge="remove" data-id="${escHtml(c.id)}"
            data-name="${escHtml(name)}">${escHtml(t('tab.sistema.code.remove'))}</button>` : ''}
      </div>` + datesHtml + usageHtml
      + `${dup && manage && !isApp(c) && !(u.linked > 0) ? `<button class="btn btn-sm" data-forge="remove" data-id="${escHtml(c.id)}"
            data-name="${escHtml(name)}">${escHtml(t('tab.sistema.code.remove_unused'))}</button>` : ''}`;
  }).join('');
  const empty = conns.length ? '' : `<div class="settings-note">${escHtml(t('tab.sistema.code.none'))}</div>`;
  const tokenPage = provider === 'github'
    ? t('tab.sistema.code.github_token_page')
    : forgejoTokenPage(defs.forgejo_public_url, defs.forgejo_url);
  const form = !manage ? '' : `
      <div class="set-form-row">
        ${provider === 'forgejo' ? `
        <input class="search-input" name="base_url" type="url" value="${escHtml(defs.forgejo_url || '')}"
               placeholder="${escHtml(t('tab.sistema.code.base_url'))}" aria-label="${escHtml(t('tab.sistema.code.base_url'))}">
        <input class="search-input" name="public_url" type="url" value="${escHtml(defs.forgejo_public_url || '')}"
               placeholder="${escHtml(t('tab.sistema.code.public_url'))}" aria-label="${escHtml(t('tab.sistema.code.public_url'))}">` : ''}
        <input class="search-input" name="token" type="password" autocomplete="off" spellcheck="false"
               placeholder="${escHtml(t('tab.sistema.code.token'))}" aria-label="${escHtml(t('tab.sistema.code.token'))}">
        <input class="search-input" name="label" type="text" maxlength="60"
               placeholder="${escHtml(t('tab.sistema.code.label'))}" aria-label="${escHtml(t('tab.sistema.code.label'))}">
        <button class="btn btn-primary btn-sm" data-forge="add" data-provider="${escHtml(provider)}">${escHtml(t('tab.sistema.code.add'))}</button>
      </div>`;
  return `
    <div class="settings-row" data-card="${escHtml(provider)}" style="display:block">
      <div class="settings-strong">${escHtml(t(`tab.sistema.code.${provider}.name`))}</div>
      ${dupNotice}`
    + rows + empty + form + `
      <div class="settings-note">${escHtml(t(`tab.sistema.code.${provider}.permissions`))}
        ${tokenPage ? `<br>${escHtml(t('tab.sistema.code.token_page', { url: tokenPage }))}` : ''}</div>
    </div>`;
}
