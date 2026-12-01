// SPDX-License-Identifier: AGPL-3.0-only
/** Impostazioni → Accessi: MCP endpoints and MCP tokens. */
import { api, errMessage } from '../api.js';
import { escHtml, spinner, toast } from '../ui.js';
import { t } from '../i18n.js';
import { S, copyable, fmtDt, getMe, row, sect } from './core.js';

// The MCP servers' URLs used to be hard-wired to the author's installation. Now
// they are derived from the page: the host you are reading the dashboard from is
// by definition the host the project runs on. They are values to copy and
// paste, so a reasonable guess is more useful than an empty placeholder.
function mcpPublicUrl(kind) {
  const parts = location.hostname.split('.');
  const base = parts.length > 2 ? parts.slice(1).join('.') : null;
  return (location.protocol === 'https:' && base)
    ? `https://${kind}-mcp.${base}/mcp`
    : `https://${kind}-mcp.<tuo-dominio>/mcp`;
}

function mcpLanUrl(port) { return `http://${location.hostname}:${port}/mcp`; }

// ── 4. Accessi ───────────────────────────────────────────────────────────────
export async function renderAccessi(body) {
  body.innerHTML = `
    ${sect(t('tab.sistema.mcp.brain_title'), `
      ${row(escHtml(t('tab.sistema.mcp.public_url')), copyable(mcpPublicUrl('brain')))}
      ${row(escHtml(t('tab.sistema.mcp.lan_url')), copyable(mcpLanUrl(8767)))}
      ${row(escHtml(t('tab.sistema.mcp.auth')), 'header <b>Authorization: Bearer &lt;token&gt;</b>')}
      ${row('Claude Code', copyable(`claude mcp add -t http brain ${mcpPublicUrl('brain')} -H "Authorization: Bearer <token>"`))}`)}

    ${sect(t('tab.sistema.mcp.coding_title'), `
      ${row(escHtml(t('tab.sistema.mcp.public_url')), copyable(mcpPublicUrl('coding')))}
      ${row(escHtml(t('tab.sistema.mcp.lan_url')), copyable(mcpLanUrl(8768)))}
      ${row('Claude Code', copyable(`claude mcp add -t http coding ${mcpPublicUrl('coding')} -H "Authorization: Bearer <token>"`))}`)}

    ${sect(t('tab.sistema.mcp.tokens_title'), `
      <div id="mcp-token-new"></div>
      <div id="mcp-token-list">${spinner()}</div>
      <div style="display:flex;gap:var(--s-2);margin-top:var(--s-3);align-items:center;flex-wrap:wrap">
        <input class="search-input" id="mcp-token-name" type="text" style="max-width:280px"
               placeholder="${escHtml(t('tab.sistema.mcp.client_name'))}">
        <select class="search-input" id="mcp-token-scope" style="max-width:180px"
                title="${escHtml(t('tab.sistema.mcp.scope_hint'))}">
          <option value="@me">${escHtml(t('tab.sistema.mcp.scope_me'))}</option>
        </select>
        <button class="btn btn-primary btn-sm" data-action="create-token">${escHtml(t('tab.sistema.mcp.generate'))}</button>
      </div>
      <div class="settings-note">
        ${escHtml(t('tab.sistema.mcp.token_note'))}<br>
        ${escHtml(t('tab.sistema.mcp.scope_note'))}
      </div>`)}`;

  await loadMcpTokens();
  await loadTokenScopes();
}

async function loadTokenScopes() {
  const sel = S.root?.querySelector('#mcp-token-scope');
  if (!sel) return;
  const who = await getMe();
  try {
    const all = (await api('/v1/users/')).results || [];
    if (who.is_admin) {
      // Only an administrator can issue an assistant that sees everybody.
      // «Me and my groups» first: 'all' sees the data of all users and stays the
      // last choice, to be made on purpose (service tokens only).
      sel.innerHTML = `<option value="@me">${escHtml(t('tab.sistema.mcp.scope_me'))}</option>` +
        all.filter(u => u.active && u.kind !== 'shared').map(u =>
          `<option value="${escHtml(u.user_id)}">${escHtml(t('tab.sistema.mcp.scope_only', { user: u.user_id }))}</option>`).join('') +
        all.filter(u => u.active && u.kind === 'shared').map(u =>
          `<option value="${escHtml(u.user_id)}">${escHtml(t('tab.sistema.mcp.scope_only_group', { user: u.user_id }))}</option>`).join('') +
        `<option value="all">${escHtml(t('tab.sistema.mcp.scope_all'))}</option>`;
    } else {
      // For oneself and one's own groups: the server applies the same rule, here we
      // only avoid proposing an option that would be rejected.
      const mine = [who.user_id, ...(who.memberships || [])];
      sel.innerHTML = mine.map(u =>
        `<option value="${escHtml(u)}">${escHtml(t('tab.sistema.mcp.scope_only', { user: u }))}</option>`).join('') +
        (who.memberships?.length
          ? `<option value="${escHtml(mine.join('+'))}">${escHtml(mine.join(' + '))}</option>` : '');
    }
  } catch {}
}

// ── MCP tokens ───────────────────────────────────────────────────────────────
async function loadMcpTokens() {
  const el = S.root?.querySelector('#mcp-token-list');
  if (!el) return;
  try {
    const tokens = (await api('/v1/mcp-tokens/')).tokens || [];
    if (!tokens.length) {
      el.innerHTML = `<div class="settings-note">${escHtml(t('tab.sistema.token.none'))}</div>`;
      return;
    }
    el.innerHTML = tokens.map(tok => `
      <div class="settings-row" style="align-items:center">
        <span class="settings-key settings-strong">${escHtml(tok.name)}</span>
        <span class="settings-val">
          <code>${escHtml(tok.token_prefix)}…</code>
          <span class="settings-cyan"> [${escHtml(tok.user_scope || 'all')}]</span>
          <span class="settings-dim"> · ${escHtml(t('tab.sistema.token.created_used', {
            created: fmtDt(tok.created_at), used: fmtDt(tok.last_used_at) }))}</span>
        </span>
        <button class="btn btn-danger btn-sm" style="white-space:nowrap"
          data-action="revoke-token" data-id="${escHtml(String(tok.id))}"
          data-name="${escHtml(tok.name)}">${escHtml(t('tab.sistema.token.revoke'))}</button>
      </div>`).join('');
  } catch {
    el.innerHTML = `<div class="settings-err">${escHtml(t('tab.sistema.token.load_error'))}</div>`;
  }
}

export async function createMcpToken() {
  const input = S.root?.querySelector('#mcp-token-name');
  const name = input?.value.trim();
  if (!name) { toast(t('tab.sistema.token.name_required')); return; }
  const scope = S.root?.querySelector('#mcp-token-scope')?.value || '@me';
  try {
    const d = await api('/v1/mcp-tokens/', { body: { name, user_scope: scope } });
    if (input) input.value = '';
    const newEl = S.root?.querySelector('#mcp-token-new');
    if (newEl) {
      newEl.innerHTML = `
        <div class="token-new">
          <div>${escHtml(t('tab.sistema.token.new_warning', { name: d.name }))}</div>
          <div class="token-new-row">
            <code>${escHtml(d.token)}</code>
            <button class="btn btn-ghost btn-sm" data-action="copy" data-text="${escHtml(d.token)}">${escHtml(t('common.copy'))}</button>
            <button class="btn btn-ghost btn-sm" data-action="dismiss-new-token">✕</button>
          </div>
        </div>`;
    }
    await loadMcpTokens();
  } catch (e) { toast(t('tab.sistema.token.create_error', { message: errMessage(e) })); }
}

export async function revokeToken(id, name) {
  if (!confirm(t('tab.sistema.token.confirm_revoke', { name }))) return;
  try {
    await api(`/v1/mcp-tokens/${id}`, { method: 'DELETE' });
    toast(t('tab.sistema.token.revoked', { name }));
    await loadMcpTokens();
  } catch (e) { toast(t('tab.sistema.token.revoke_error', { message: errMessage(e) })); }
}
