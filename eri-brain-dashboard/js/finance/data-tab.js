// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (web), the «Data» tab (SPEC §919): upload a bank statement, link a bank, add an account that has no feed.
 *
 * Every action here WRITES, so none runs on the click: the page sends the request, brain-assist answers `approval_pending` and the
 * person approves a card on the phone (frozen arguments); `waitApproval` polls the approval and the screen says what happened.
 * Nothing but the file the person picked, an account id and the typed fields is ever sent, and no file or bank address is kept
 * after the answer. Pure `renderData` (markup) + `createDataTab` (the flow, with an injected client/clock/navigation for the tests).
 */
import { escHtml } from './esc.js';
import { renderConnections } from './connections.js';

const KINDS = ['bank', 'savings', 'cash'];
const DIS = ' disabled aria-disabled="true"';
const TERMINAL = new Set(['executed', 'failed', 'denied', 'expired', 'cancelled']);
const STATEMENT_ACCOUNTS = new Set(['bank', 'savings', 'cash', 'other']);
export const POLL_MS = 2000;
export const MAX_FILE = 5 * 1024 * 1024;

/**
 * What the bank sends the person back with (in the query, or in the query part of the hash of this single-page app): Enable Banking
 * `code` + `state`; Powens `connection_id`, and `state` only when it echoes it. Only the fields present are returned; the server
 * ties a callback without `state` to the person's single waiting link request.
 */
export function returnParams(search = '', hash = '') {
  const pick = q => {
    const p = new URLSearchParams(q);
    const out = {};
    for (const k of ['code', 'state', 'connection_id']) { const v = p.get(k); if (v) out[k] = v; }
    return out.code || out.connection_id ? out : null;
  };
  const inHash = String(hash).includes('?') ? String(hash).slice(String(hash).indexOf('?') + 1) : '';
  return pick(String(search).replace(/^\?/, '')) || pick(inHash);
}

const when = (st, h) => {
  const m = {
    waiting: h.t('finance.data.wait.waiting'), executed: h.t('finance.data.wait.done'), failed: h.t('finance.data.wait.failed'),
    denied: h.t('finance.data.wait.denied'), expired: h.t('finance.data.wait.expired'), cancelled: h.t('finance.data.wait.denied'),
  };
  return m[st] || m.waiting;
};

/** `d` = `{ accounts, institutions, ret, flow }`: `flow` = `{ pending: { label }, outcome: { ok, text }, error, address }`. */
export function renderData(d, st, h) {
  const flow = d.flow || {};
  const busy = !!flow.pending;
  const accs = ((d.accounts && d.accounts.accounts) || []).filter(a => a.active !== false && STATEMENT_ACCOUNTS.has(a.kind));
  const status = busy
    ? `<section class="fx-card" role="status" aria-live="polite"><div class="fx-grp"><h2>${escHtml(h.t('finance.data.wait.title'))}</h2></div>` +
      `<p>${escHtml(flow.pending.label)}</p><p class="fx-muted">${escHtml(h.t('finance.data.wait.body'))}</p>` +
      `<button type="button" class="fx-btn" data-fx-data-cancel>${escHtml(h.t('finance.data.wait.stop'))}</button></section>`
    : flow.outcome
      ? `<section class="fx-card" role="status" aria-live="polite"><div class="fx-grp"><h2>${escHtml(flow.outcome.ok ? h.t('finance.data.done.title') : h.t('finance.data.notdone.title'))}</h2></div>` +
        `<p class="${flow.outcome.ok ? '' : 'fx-warn'}">${escHtml(flow.outcome.text)}</p>` +
        (flow.address ? `<a class="fx-btn" href="${escHtml(flow.address)}" rel="noopener" data-fx-bank-go>${escHtml(h.t('finance.data.link.go'))}</a>` : '') + '</section>'
      : '';
  const err = flow.error ? `<p class="fx-hint" role="alert">${escHtml(flow.error)}</p>` : '';
  const ret = d.ret
    ? `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.data.return.title'))}</h2></div><p class="fx-muted">${escHtml(h.t('finance.data.return.body'))}</p>` +
      `<button type="button" class="fx-btn" data-fx-link-finish${busy ? DIS : ''}>${escHtml(h.t('finance.data.return.finish'))}</button></section>`
    : '';
  const statement = st.caps && st.caps.statement_import === true
    ? `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.data.stmt.title'))}</h2></div><p class="fx-muted">${escHtml(h.t('finance.data.stmt.body'))}</p>` +
      (accs.length
        ? `<label class="fx-lbl" for="fx-stmt-acc">${escHtml(h.t('finance.data.stmt.account'))}</label><select id="fx-stmt-acc" class="fx-field">` +
          accs.map(a => `<option value="${escHtml(a.id)}">${escHtml(a.name)}</option>`).join('') + '</select>' +
          `<label class="fx-lbl" for="fx-stmt-file">${escHtml(h.t('finance.data.stmt.file'))}</label><input id="fx-stmt-file" class="fx-field" type="file" accept=".csv,.ofx,.qif,.txt,text/csv,text/plain"${busy ? DIS : ''}>` +
          `<button type="button" class="fx-btn" data-fx-stmt-send${busy ? DIS : ''}>${escHtml(h.t('finance.data.stmt.send'))}</button>`
        : `<p class="fx-hint">${escHtml(h.t('finance.data.stmt.noaccount'))}</p>`) + '</section>'
    : '';
  const account = st.caps && st.caps.statement_import === true
    ? `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.data.acct.title'))}</h2></div><p class="fx-muted">${escHtml(h.t('finance.data.acct.body'))}</p>` +
      `<label class="fx-lbl" for="fx-acct-name">${escHtml(h.t('finance.data.acct.name'))}</label><input id="fx-acct-name" class="fx-field" maxlength="60" autocomplete="off"${busy ? DIS : ''}>` +
      `<label class="fx-lbl" for="fx-acct-kind">${escHtml(h.t('finance.data.acct.kind'))}</label><select id="fx-acct-kind" class="fx-field">` +
      KINDS.map(k => `<option value="${escHtml(k)}">${escHtml(h.t(`finance.data.kind.${k}`))}</option>`).join('') + '</select>' +
      `<button type="button" class="fx-btn" data-fx-acct-add${busy ? DIS : ''}>${escHtml(h.t('finance.data.acct.add'))}</button></section>`
    : '';
  const banks = d.institutions ? d.institutions.institutions || [] : null;
  const link = st.caps && st.caps.bank_link === true
    ? `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.data.link.title'))}</h2></div><p class="fx-muted">${escHtml(h.t('finance.data.link.body'))}</p>` +
      `<label class="fx-lbl" for="fx-link-country">${escHtml(h.t('finance.data.link.country'))}</label><input id="fx-link-country" class="fx-field" maxlength="2" size="2" value="${escHtml(d.country || '')}" autocomplete="off"${busy ? DIS : ''}>` +
      `<button type="button" class="fx-btn" data-fx-banks-find${busy ? DIS : ''}>${escHtml(h.t('finance.data.link.find'))}</button>` +
      (banks === null ? '' : banks.length
        ? banks.map(b => `<div class="fx-row"><div class="fx-l"><span>${escHtml(b.name)}</span></div>` +
          `<button type="button" class="fx-btn" data-fx-bank-pick="${escHtml(b.id)}"${busy ? DIS : ''}>${escHtml(h.t('finance.data.link.pick'))}</button></div>`).join('')
        : `<p class="fx-hint">${escHtml(h.t('finance.data.link.none'))}</p>`) + '</section>'
    : '';
  const none = !statement && !link && !d.conns ? `<p class="fx-hint">${escHtml(h.t('finance.data.off'))}</p>` : '';
  const conns = renderConnections(d.conns, h, { writes: !!(st.caps && st.caps.app_writes === true), busy });
  return status + err + ret + conns + statement + account + link + none + `<p class="fx-basis">${escHtml(h.t('finance.data.privacy'))}</p>`;
}

/**
 * `createDataTab({ client, st, h, paint, navigate, sleep, location })`:
 *   load() → fetches the accounts and the return of a bank, draws; click(target)/… handle the controls above.
 * `paint(html)` draws inside the shell; `navigate(url)` leaves for the bank's page (an https address only).
 */
export function createDataTab({ client, st, h, paint, navigate = () => {}, sleep = ms => new Promise(r => setTimeout(r, ms)), where = {} }) {
  const d = { accounts: null, institutions: null, conns: null, country: '', ret: null, flow: {} };
  let alive = true;
  let run = 0;

  const draw = () => { if (alive) paint(renderData(d, st, h)); };
  const fail = e => {
    if (e && e.name === 'AbortError') return;
    d.flow = { error: e && e.status === 404 ? h.t('finance.data.err.off') : (e && e.message) || h.t('finance.data.err.generic') };
    draw();
  };

  /** Poll the approval the phone is deciding. Resolves with its final row, or null when the page moved on. */
  async function waitApproval(id, token, maxMs = 16 * 60 * 1000) {
    const t0 = Date.now();
    for (;;) {
      if (!alive || token !== run) return null;
      const a = await client.approval(id);
      if (TERMINAL.has(a.status)) return a;
      if (Date.now() - t0 > maxMs) return { status: 'expired' };
      await sleep(POLL_MS);
    }
  }

  async function submit(label, send, { address = false, reload = true } = {}) {
    const token = ++run;
    d.flow = { pending: { label } };
    draw();
    try {
      const sent = await send();
      const a = await waitApproval(sent.approval_id, token);
      if (a === null) return;
      const ok = a.status === 'executed';
      const text = ok ? (a.summary || a.result || when('executed', h)) : (a.summary || a.result || when(a.status, h));
      const flow = { outcome: { ok, text: String(text).slice(0, 300) } };
      if (ok && address) {
        const where2 = await client.get(`link/${sent.approval_id}`);
        if (where2 && /^https:\/\//.test(String(where2.url || ''))) { flow.address = where2.url; navigate(where2.url); }
      }
      d.flow = flow;
      if (ok && reload) { try { d.accounts = await client.get('accounts'); } catch { /* the list refreshes next time */ } }
      if (ok) await loadConnections();
      draw();
    } catch (e) { fail(e); }
  }

  /** The bank connections' state. Unreadable or off on this server = no section (the rest of the tab is unaffected). */
  async function loadConnections() {
    try { d.conns = await client.get('native/connections'); } catch (e) { if (!(e && e.name === 'AbortError')) d.conns = null; }
  }

  async function load() {
    try {
      d.accounts = await client.get('accounts');
    } catch (e) { if (!(e && e.kind === 'no_bank')) d.accounts = { accounts: [] }; }
    await loadConnections();
    d.ret = returnParams(where.search, where.hash);
    draw();
  }

  const file = () => { const el = typeof document !== 'undefined' && document.getElementById('fx-stmt-file'); return el && el.files && el.files[0]; };
  const val = id => { const el = typeof document !== 'undefined' && document.getElementById(id); return el ? String(el.value || '').trim() : ''; };

  return {
    load, draw, d,
    destroy() { alive = false; run++; },
    cancel() { run++; d.flow = {}; draw(); },
    async sendStatement(accountId, f) {
      f = f || file();
      if (!f || !accountId) { d.flow = { error: h.t('finance.data.err.nofile') }; return draw(); }
      if (f.size > MAX_FILE) { d.flow = { error: h.t('finance.data.err.big') }; return draw(); }
      await submit(h.t('finance.data.stmt.wait', { name: f.name }), () => client.post('statement', f, { params: { account: accountId, filename: f.name } }));
    },
    async addAccount(name, kind) {
      name = name || val('fx-acct-name'); kind = kind || val('fx-acct-kind') || 'bank';
      if (!name) { d.flow = { error: h.t('finance.data.err.noname') }; return draw(); }
      await submit(h.t('finance.data.acct.wait', { name }), () => client.post('accounts', { name, kind, currency: 'EUR' }));
    },
    async findBanks(country) {
      country = String(country || val('fx-link-country')).toUpperCase();
      d.country = country;
      if (!/^[A-Z]{2}$/.test(country)) { d.flow = { error: h.t('finance.data.err.country') }; return draw(); }
      try { d.institutions = await client.get('native/institutions', { country }); d.flow = {}; draw(); } catch (e) { fail(e); }
    },
    async pickBank(id) {
      const b = ((d.institutions && d.institutions.institutions) || []).find(x => x.id === id);
      if (!b) return;
      await submit(h.t('finance.data.link.wait', { name: b.name }), () => client.post('link/start', { institution_id: b.id, country: d.country }), { address: true, reload: false });
    },
    /** Sync now: one account (its whole bank connection) or, with no argument, every connection. The server's dry run refuses first when no call is left. */
    async syncNow(account = '') {
      const c = account && ((d.conns && d.conns.connections) || []).find(x => (x.accounts || []).some(a => a.id === account));
      await submit(c ? h.t('finance.conn.sync_wait', { name: c.bank }) : h.t('finance.conn.sync_wait_all'), () => client.post('sync', { account }), { reload: false });
    },
    /** Renew a consent that is ending or over: the same provider and bank again (link/start), finished by the return page (link/complete). */
    async renew(ref) {
      const c = ((d.conns && d.conns.connections) || []).find(x => x.ref === ref);
      if (!c || !c.country) { d.flow = { error: h.t('finance.conn.renew_manual') }; return draw(); }
      await submit(h.t('finance.conn.renew_wait', { name: c.bank }), () => client.post('link/start', { institution_id: c.institution_id, country: c.country, provider: c.provider }), { address: true, reload: false });
    },
    /** Stop a bank feed (a card first). The accounts and their movements stay. */
    async remove(ref) {
      const c = ((d.conns && d.conns.connections) || []).find(x => x.ref === ref);
      if (!c) return;
      await submit(h.t('finance.conn.remove_wait', { name: c.bank }), () => client.post('connections/remove', { ref }), { reload: true });
    },
    async finishLink() {
      if (!d.ret) return;
      const r = d.ret;
      await submit(h.t('finance.data.return.wait'), () => client.post('link/complete', { ...r }));
      if (d.flow.outcome && d.flow.outcome.ok) { d.ret = null; if (typeof where.clear === 'function') where.clear(); draw(); }
    },
  };
}
