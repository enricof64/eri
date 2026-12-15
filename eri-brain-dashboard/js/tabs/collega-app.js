// SPDX-License-Identifier: MPL-2.0
/**
 * Settings → «Connect the app» (2026-10-06).
 *
 * Creates an `sbmcp_` token for the user looking at the page and shows a
 * QR to scan with the Android app «Second Brain» (onboarding → «Scan
 * a QR»). QR content, contract in docs/brain-assist/SPEC.md §4.A-bis:
 *
 *   {"v":2,"server":"https://assist.example.com","pair":"sbpair_…","name":"…"}
 *
 * The token is NOT in the QR (multi-user audit 2026-10-11, point 21): eri-brain-api
 * (`POST /v1/app-pairing/`) mints it with the same rules as /v1/mcp-tokens/ and
 * returns only a one-time code that expires in 5 minutes; the app exchanges it
 * for the token (`POST /v1/app/pair` on brain-assist). A photo of the QR, after the
 * first use or after 5 minutes, is worth nothing; a code never used causes
 * its token to be revoked. If eri-brain-api is not yet updated (404) it falls back to the
 * old QR with the token inside, flagged as such.
 *
 * Three choices:
 * - the token is seen ONCE: it stays in the DOM until «Done» is pressed or the
 *   section is changed, then disappears (the database holds only the hash);
 * - the scope is the user + their shared groups (`alice+family`): it is what
 *   the app expects (Today, ERI and the family data) and what eri-brain-api lets
 *   a non-administrator issue. It is computed by eri-brain-api (`user_scope: "@me"`),
 *   not by the page: from the public domain /v1/me might not list the groups and the
 *   token was born without `family` (2026-10-08);
 * - for each phone two switches, «Can request actions on the server» and «Can
 *   approve (Confirm/Deny)»: brain-assist `/v1/ops-devices` (via
 *   /assist/v1/…), only with the OIDC identity. The entries of the server
 *   configuration (OPS_TOKENS, OPS_APPROVER_TOKENS) are shown on and locked;
 * - «Copy token» next to the QR (2026-10-20): the app also has «paste token» and
 *   `eri login` accepts only the token, not the QR text. The button redeems
 *   the one-time code as the app would (`POST /assist/v1/app/pair`, same
 *   origin, nginx lets it through), copies the token and shows it once;
 *   the QR disappears because it is now used. The token never ends up in the QR or in logs;
 * - the QR library is vendored (vendor/qrcode-generator, MIT) and loaded
 *   with a dynamic import only when needed: no CDN, see vendor/README.md.
 *
 * The QR's JSON writes non-ASCII characters as \uXXXX: the library encodes
 * strings in Latin-1 by default, and this way the QR stays pure ASCII.
 */
import { api, errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import {
  appTokens, withRoles, defaultApprove, copyText, pairingPayload, serverProblem,
  tokenKind, deviceLabel, lastUse, sortByLastUse, redeemPairing,
} from './collega-app-tokens.js';
import { assist } from '../chat/client.js';

const SERVER_KEY = 'sb-app-server';
// Default deduced from the dashboard's host (brain.example.com → assist.example.com),
// like the MCP URLs in sistema.js: on another installation nothing is
// hardwired. On the LAN (bare IP) it stays empty and is typed by hand.
function defaultServer() {
  const parts = location.hostname.split('.');
  return (location.protocol === 'https:' && parts.length > 2 && !/^\d+$/.test(parts[0]))
    ? `${location.protocol}//assist.${parts.slice(1).join('.')}` : '';
}
// An app token lasts a year: the phone does not renew it by itself, and
// expiring every 90 days (eri-brain-api's default) would mean redoing the QR.
const EXPIRES_DAYS = 365;

function storedServer() {
  try { return localStorage.getItem(SERVER_KEY) || defaultServer(); } catch { return defaultServer(); }
}

/** `app-alice-phone`: the token name must be [a-z0-9._-], unique. */
export function tokenName(user, device) {
  const slug = (device || '').normalize('NFD').replace(/[̀-ͯ]/g, '')
    .toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 30) || 'telefono';
  return `app-${user}-${slug}`.slice(0, 64);
}

/** The QR text, pure ASCII. */
export function qrPayload(server, token, name) {
  return JSON.stringify({ server, token, name })
    .replace(/[\u007f-￿]/g, c => '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0'));
}

export async function renderCollegaApp(body, who) {
  const user = who.user_id;
  const scope = who.app_scope
    || [user, ...(who.memberships || []).filter(m => m && m !== user)].join('+');
  const wrap = document.createElement('div');
  wrap.innerHTML = `
    <div class="settings-section">
      <div class="settings-title">${escHtml(t('tab.sistema.app.title'))}</div>
      <p class="settings-note">${escHtml(t('tab.sistema.app.intro', { scope }))}</p>
      <div class="app-link-form">
        <label>${escHtml(t('tab.sistema.app.device'))}
          <input class="search-input" id="app-device" type="text" maxlength="30"
                 placeholder="${escHtml(t('tab.sistema.app.device_ph'))}"></label>
        <label>${escHtml(t('tab.sistema.app.server'))}
          <input class="search-input" id="app-server" type="url"></label>
        <label class="app-approve-check"><input type="checkbox" id="app-approve">
          ${escHtml(t('tab.sistema.app.use_for_approvals'))}</label>
        <button class="btn btn-primary btn-sm" data-app="create">${escHtml(t('tab.sistema.app.create'))}</button>
      </div>
      <div id="app-qr-out" aria-live="polite"></div>
      <div class="settings-note">${escHtml(t('tab.sistema.app.note', { days: EXPIRES_DAYS }))}</div>
      <div class="settings-title">${escHtml(t('tab.sistema.app.list_title'))}</div>
      <p class="settings-note">${escHtml(t('tab.sistema.app.roles_note'))}</p>
      <div id="app-tokens"></div>
    </div>`;
  body.innerHTML = '';
  body.appendChild(wrap);
  wrap.querySelector('#app-server').value = storedServer();

  const out = wrap.querySelector('#app-qr-out');
  const clear = () => { out.replaceChildren(); };
  const list = wrap.querySelector('#app-tokens');
  const approveBox = wrap.querySelector('#app-approve');
  let touched = false;
  approveBox.addEventListener('change', () => { touched = true; });
  const refresh = async () => {
    const { rows, roles } = await renderTokenList(list, user);
    // Without an identity here (LAN port) the roles cannot be set: no checkbox.
    approveBox.closest('label').hidden = !roles;
    if (!touched) approveBox.checked = !!roles && defaultApprove(rows);
  };
  refresh();

  wrap.addEventListener('change', async e => {
    const cb = e.target.closest('[data-role]');
    if (!cb) return;
    cb.disabled = true;
    try {
      await assist(`/v1/ops-devices/${encodeURIComponent(cb.dataset.name)}`,
        { method: 'PUT', body: { [cb.dataset.role]: cb.checked } });
      toast(t('tab.sistema.app.roles_saved'));
    } catch (err) {
      cb.checked = !cb.checked;
      toast(t('tab.sistema.app.roles_error', { message: err.message || '' }));
    } finally { refresh(); }
  });

  wrap.addEventListener('click', async e => {
    const b = e.target.closest('[data-app]');
    if (!b) return;
    if (b.dataset.app === 'done') { clear(); return; }
    if (b.dataset.app === 'copy' || b.dataset.app === 'copy-token') {
      const text = b.dataset.app === 'copy-token'
        ? (out.querySelector('.app-qr code')?.textContent || '') : (b.dataset.text || '');
      const res = await copyText(text, {
        clipboard: navigator.clipboard, isSecureContext: window.isSecureContext, fallback: legacyCopy });
      toast(res === 'ok' ? t(b.dataset.app === 'copy-token' ? 'tab.sistema.app.token_copied' : 'common.copied')
        : t('tab.sistema.app.copy_unavailable'));
      return;
    }
    if (b.dataset.app === 'redeem') {
      // Spends the QR: from now on only the token shown below links a device.
      b.disabled = true;
      let token;
      try {
        token = await redeemPairing(b.dataset.code || '', assist);
      } catch (err) {
        b.disabled = false;
        toast(t('tab.sistema.app.redeem_error', { message: err.message || '' }));
        return;
      }
      showToken(out, token, deviceLabel(b.dataset.name || '', user));
      const res = await copyText(token, {
        clipboard: navigator.clipboard, isSecureContext: window.isSecureContext, fallback: legacyCopy });
      toast(t(res === 'ok' ? 'tab.sistema.app.token_copied' : 'tab.sistema.app.copy_unavailable'));
      refresh();
      return;
    }
    if (b.dataset.app === 'revoke') {
      if (!confirm(t('tab.sistema.app.revoke_confirm', {
        name: b.dataset.label || b.dataset.name || '', kind: b.dataset.kind || '', used: b.dataset.used || '' }))) return;
      b.disabled = true;
      try {
        await api(`/v1/mcp-tokens/${encodeURIComponent(b.dataset.id)}`, { method: 'DELETE' });
        // …and out of the phones that may ask for / approve server actions
        // (brain-assist also prunes it the next time the list is read).
        try {
          await assist(`/v1/ops-devices/${encodeURIComponent(b.dataset.name || '')}`, { method: 'DELETE' });
        } catch { /* no identity on this port: pruned on the next read */ }
        toast(t('tab.sistema.app.revoked', { name: b.dataset.name || '' }));
      } catch (err) {
        toast(t('tab.sistema.app.revoke_error', { message: errMessage(err) }));
      } finally { b.disabled = false; refresh(); }
      return;
    }
    if (b.dataset.app !== 'create') return;
    const device = wrap.querySelector('#app-device').value.trim();
    const server = wrap.querySelector('#app-server').value.trim().replace(/\/+$/, '');
    const problem = serverProblem(server);
    if (problem) { toast(t(problem === 'public_http' ? 'tab.sistema.app.http_public' : 'tab.sistema.app.bad_server')); return; }
    try { localStorage.setItem(SERVER_KEY, server); } catch { /* storage bloccato: pazienza */ }
    b.disabled = true;
    const name = tokenName(user, device);
    try {
      // The QR library is loaded BEFORE the token exists: if it fails, no
      // orphan token is left behind (it can only be shown once).
      const qrcode = await loadQr();
      const label = [who.display_name || user, device].filter(Boolean).join(' · ');
      let d;
      let payload;
      let legacy = false;
      try {
        // One-time code (5 minutes, single use): the token never goes in the QR.
        // "@me" is applied by eri-brain-api: the caller and their shared groups.
        d = await api('/v1/app-pairing/', { body: { name, expires_days: EXPIRES_DAYS, label } });
        payload = pairingPayload(server, d.code, label);
      } catch (err) {
        if (err.status !== 404) throw err;
        // eri-brain-api not updated yet: the old QR with the token inside, flagged.
        legacy = true;
        d = await api('/v1/mcp-tokens/', { body: { name, user_scope: '@me', expires_days: EXPIRES_DAYS } });
        payload = qrPayload(server, d.token, label);
        toast(t('tab.sistema.app.legacy_qr'));
      }
      showQr(out, payload, d, qrcode, legacy);
      if (approveBox.checked) {
        try {
          await assist(`/v1/ops-devices/${encodeURIComponent(d.name)}`, { method: 'PUT', body: { approve: true } });
        } catch (err) {
          toast(t('tab.sistema.app.roles_error', { message: err.message || '' }));
        }
      }
    } catch (err) {
      const msg = errMessage(err);
      toast(/already exists/i.test(msg)
        ? t('tab.sistema.app.exists', { name })
        : t('tab.sistema.app.create_error', { message: msg }));
    } finally { b.disabled = false; refresh(); }
  });
}

async function loadQr() {
  const { default: qrcode } = await import('../../vendor/qrcode-generator/qrcode.mjs');
  return qrcode;
}

async function renderTokenList(el, user) {
  let rows = [];
  try { rows = appTokens((await api('/v1/mcp-tokens/'))?.tokens, user); } catch { /* list is a convenience */ }
  let roles = null;
  try { roles = await assist('/v1/ops-devices'); } catch { /* no identity here (LAN port) or older server */ }
  if (!rows.length) {
    el.innerHTML = `<div class="settings-note">${escHtml(t('tab.sistema.app.list_empty'))}</div>`;
    return { rows, roles };
  }
  const day = v => (v ? String(v).slice(0, 10) : '—');
  const used = v => { const u = lastUse(v); return t(`tab.sistema.app.used_${u.key}`, u.vars); };
  const kind = x => t(`tab.sistema.app.kind_${tokenKind(x.name)}`);
  const toggle = (x, role, on, locked) => `
      <label class="app-role${locked ? ' is-locked' : ''}" title="${escHtml(locked ? t('tab.sistema.app.from_config') : '')}">
        <input type="checkbox" data-role="${escHtml(role)}" data-name="${escHtml(x.name)}" ${escHtml([on && 'checked', locked && 'disabled'].filter(Boolean).join(' '))}>
        ${escHtml(t(`tab.sistema.app.role_${role}`))}${locked ? ` <span class="settings-dim">(${escHtml(t('tab.sistema.app.from_config'))})</span>` : ''}
      </label>`;
  el.innerHTML = withRoles(sortByLastUse(rows), roles).map(x => `
    <div class="token-row app-token-row">
      <span class="app-token-head">
        <strong class="app-token-label" title="${escHtml(x.name)}">${escHtml(deviceLabel(x.name, user))}</strong>
        <span class="badge app-kind app-kind--${escHtml(tokenKind(x.name))}">${escHtml(kind(x))}</span>
        <span class="app-token-used${x.last_used_at ? '' : ' is-never'}">${escHtml(used(x.last_used_at))}</span>
      </span>
      <span class="settings-note">${escHtml(t('tab.sistema.app.list_meta', {
        name: x.name, created: day(x.created_at), expires: day(x.expires_at) }))}</span>
      <button class="btn btn-ghost btn-sm" data-app="revoke" data-id="${escHtml(String(x.id))}"
              data-name="${escHtml(x.name)}" data-label="${escHtml(deviceLabel(x.name, user))}"
              data-kind="${escHtml(kind(x))}" data-used="${escHtml(used(x.last_used_at))}">${escHtml(t('tab.sistema.app.revoke'))}</button>
      ${x.roles ? `<div class="app-roles">
        ${roles.can_request_ops ? toggle(x, 'request', x.roles.request, x.roles.requestLocked) : ''}
        ${toggle(x, 'approve', x.roles.approve, x.roles.approveLocked)}
      </div>` : ''}
    </div>`).join('') + (roles
    ? (roles.can_request_ops && roles.request_open
      ? `<div class="settings-note">${escHtml(t('tab.sistema.app.request_open'))}</div>` : '')
    : `<div class="settings-note">${escHtml(t('tab.sistema.app.roles_unavailable'))}</div>`);
  return { rows, roles };
}

/** Copy without navigator.clipboard (plain HTTP on the LAN). */
function legacyCopy(text) {
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } finally { ta.remove(); }
  return ok;
}

function showQr(out, payload, d, qrcode, legacy) {
  const qr = qrcode(0, 'M');   // 0 = automatic version, M = ~15% redundancy
  qr.addData(payload, 'Byte');
  qr.make();
  const box = document.createElement('div');
  box.className = 'token-new app-qr';
  const warn = document.createElement('div');
  warn.textContent = legacy ? t('tab.sistema.app.once', { name: d.name }) : t('tab.sistema.app.pair_once', { name: d.name });
  const img = document.createElement('div');
  img.className = 'app-qr-img';
  img.setAttribute('role', 'img');
  img.setAttribute('aria-label', t('tab.sistema.app.qr_alt'));
  // SVG generated by the library from numeric data only: no user text inside.
  img.innerHTML = qr.createSvgTag({ cellSize: 6, margin: 4, scalable: true });
  const rowEl = document.createElement('div');
  rowEl.className = 'token-new-row';
  const copy = document.createElement('button');
  copy.className = 'btn btn-ghost btn-sm';
  copy.dataset.app = 'copy';
  copy.dataset.text = payload;
  copy.textContent = t('tab.sistema.app.copy_payload');
  const done = document.createElement('button');
  done.className = 'btn btn-primary btn-sm';
  done.dataset.app = 'done';
  done.textContent = t('tab.sistema.app.done');
  if (legacy) {
    const code = document.createElement('code');
    code.textContent = d.token;
    const copyTok = document.createElement('button');
    copyTok.className = 'btn btn-ghost btn-sm';
    copyTok.dataset.app = 'copy-token';
    copyTok.textContent = t('tab.sistema.app.copy_token');
    rowEl.append(code, copyTok, copy, done);
    box.append(warn, img, rowEl);
    out.replaceChildren(box);
    return;
  }
  // The code dies after expires_in seconds: count down, then take the QR away.
  const left = document.createElement('div');
  left.className = 'settings-note';
  left.setAttribute('aria-live', 'polite');
  const until = Date.now() + (Number(d.expires_in) || 300) * 1000;
  const tick = () => {
    if (!box.isConnected && left.textContent) { clearInterval(timer); return; }
    const s = Math.max(0, Math.round((until - Date.now()) / 1000));
    if (s <= 0) {
      clearInterval(timer);
      const gone = document.createElement('div');
      gone.className = 'settings-note';
      gone.textContent = t('tab.sistema.app.pair_expired');
      if (box.isConnected) out.replaceChildren(gone);
      return;
    }
    left.textContent = t('tab.sistema.app.pair_expires', { time: `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}` });
  };
  const timer = setInterval(tick, 1000);
  tick();
  const redeem = document.createElement('button');
  redeem.className = 'btn btn-ghost btn-sm';
  redeem.dataset.app = 'redeem';
  redeem.dataset.code = d.code;
  redeem.dataset.name = d.name;
  redeem.textContent = t('tab.sistema.app.copy_token');
  redeem.title = t('tab.sistema.app.copy_token_hint');
  rowEl.append(copy, redeem, done);
  box.append(warn, img, left, rowEl);
  out.replaceChildren(box);
}

/**
 * The QR was redeemed here («Copia token»): it is spent, so it goes away and
 * the token is shown ONCE in its place, with the copy button of the legacy
 * flow (`copy-token` reads this <code>) and «Fatto» to remove it.
 */
function showToken(out, token, name) {
  const box = document.createElement('div');
  box.className = 'token-new app-qr';
  const note = document.createElement('div');
  note.textContent = t('tab.sistema.app.qr_used', { name });
  const rowEl = document.createElement('div');
  rowEl.className = 'token-new-row';
  const code = document.createElement('code');
  code.textContent = token;
  const copyTok = document.createElement('button');
  copyTok.className = 'btn btn-ghost btn-sm';
  copyTok.dataset.app = 'copy-token';
  copyTok.textContent = t('tab.sistema.app.copy_token');
  const done = document.createElement('button');
  done.className = 'btn btn-primary btn-sm';
  done.dataset.app = 'done';
  done.textContent = t('tab.sistema.app.done');
  rowEl.append(code, copyTok, done);
  box.append(note, rowEl);
  out.replaceChildren(box);
}
