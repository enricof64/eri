// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the controller: routing, the unified list, selection, the actions with Undo, the reading
 * pane, keyboard, palette. `mount(root, deps)` is used by the page (mail.html) and by the Brain's Posta section (`embed`):
 * same code, one parameter. Nothing is read from the browser at import time, so the controller can be driven by tests.
 *
 * Request discipline: a sequence number and an AbortController per navigation, so a slow answer of an old click never
 * lands on a newer screen. Privacy: search text, filters and senders live in memory only (never in the hash or storage).
 */
import { parseRoute, routeHref } from './router.js';
import { createMover } from './move-ui.js';
import { createComposer, writable } from './compose-ui.js';
import { loadPrefs, savePref, nextTheme } from './prefs.js';
import { toRows, filterRows, groupByDay, emptySel, selToggle, selRange, selAll, step, bulkOps, whyNot, applyLocal, rowKey } from './model.js';
import { keyAction, WRITE_ACTIONS } from './keys.js';
import { shellHtml, toolsHtml, mountPalette } from './shell.js';
import { accountBarHtml, viewStripHtml, groupsHtml, bulkHtml, auditFilterHtml } from './list.js';
import { auditMatches } from '../mail/agents-model.js';
import { healthBarHtml } from './health.js';
import { syncTargets, syncIds, worst, lastSyncOf, syncBarHtml, syncStatusHtml, indexBannerHtml, indexProgress, pullDistance, pullState } from './sync.js';
import { emptyReadingHtml, readingHtml, linkPopHtml } from './reading.js';
import { createAgents } from './agents.js';
import { createAgentBoxes, agentBannerHtml } from './agent-boxes.js';
import { linkInfo, siteOf, addrHost } from './links.js';
import { parse, setOp, removeOp, serialize } from './query.js';
import { searchPageHtml } from './search.js';
import { createSettings } from './settings-ui.js';
import { createFiling } from './filing-ui.js';
import { hasInvite } from './invite.js';
import { createAnswers } from './invite-answer.js';
import { createUnsubs } from './unsub-ui.js';
import { createCards } from './sender-card.js';
import { createSignals } from './signals.js';
import { hashNav } from './nav.js';
import { skeletonHtml, errorHtml, errorKind, messageHtml, soonHtml } from './states.js';
import { FOLDERS } from './router.js';
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';

const safe = fn => { try { return fn(); } catch { return null; } };
const UNDO_MS = 10000;

/** deps: { source, t, lang, embed?, demo?, legacy?(el)→{destroy}, gotoDashboard? } */
export async function mount(root, deps, doc = root.ownerDocument, win = doc.defaultView) {
  const { source, t, lang = 'en', embed = false, demo = false } = deps;
  const nav = deps.nav || hashNav(win);
  const stores = { local: safe(() => win.localStorage), session: safe(() => win.sessionStorage) };
  const prefs = loadPrefs(stores);
  const h = { t, href: routeHref };
  const listeners = [];
  const on = (target, type, fn, opt) => { target.addEventListener(type, fn, opt); listeners.push(() => target.removeEventListener(type, fn, opt)); };
  const $ = id => root.querySelector('#' + id);
  doc.documentElement.lang = lang;

  let themeChoice = (() => { const v = safe(() => stores.local.getItem('sb-theme')); return v === 'light' || v === 'dark' ? v : 'auto'; })();
  const applyTheme = () => {
    if (embed) return;                       // the Brain owns the theme
    const eff = themeChoice === 'auto' ? (win.matchMedia && win.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark') : themeChoice;
    doc.documentElement.dataset.theme = eff;
    safe(() => (themeChoice === 'auto' ? stores.local.removeItem('sb-theme') : stores.local.setItem('sb-theme', themeChoice)));
  };

  const S = { accounts: [], rows: [], next: null, failed: [], route: parseRoute(nav.get()), account: '', view: 'all', unread: false,
    sel: emptySel(), active: '', thread: null, open: new Set(), viewMode: {}, remote: { once: new Set(), always: new Set() }, seen: new Set(), pendingLink: null, invites: {}, search: { text: '', rows: [], searched: false, loading: false, error: false, ms: null, scope: '', saved: [], errors: [], next: null }, loading: true, error: '', syncing: false, syncResult: null, bulkMenu: false, query: '', listSig: '', lastUndo: null, caps: source.capabilities() };
  let sseq = 0;
  S.audit = { list: {}, thread: null, filter: '' };
  let settingsCtl = null, agentsCtl = null, boxesCtl = null, filingCtl = null;
  S.explain = null;
  let seq = 0, abort = null, legacy = null, seqKeys = '', toastTimer = 0;

  root.innerHTML = shellHtml(h, S.route, prefs, { themeChoice, demo, embed });
  const main = $('ma-main');
  // the agents page and Explain are switched on per server (off by default): ask once, keep the «coming soon» state until the answer says yes
  const featuresP = (source.features ? source.features() : Promise.resolve({})).catch(() => ({})).then(f => {
    S.caps = { ...S.caps, agentsPage: !!f.agentsPage, explain: !!f.explain, filing: !!f.filing };
    if (f.explain || f.filing) paintReading();
    return f;
  });
  (source.flags ? source.flags() : Promise.resolve({})).catch(() => ({})).then(f => {
    if (f.unsubscribe && source.unsubscribe) S.caps = { ...S.caps, unsubscribe: true };
    if (f.contacts) { S.caps = { ...S.caps, contacts: true }; if (S.thread && S.thread.messages) cards.load(S.thread, true); }
    if (f.savedSearches && source.saved) { S.caps = { ...S.caps, savedSearches: true }; if (S.route.name === 'search') source.saved.list().then(l => { S.search.saved = l; paintSearch(); }).catch(() => {}); }
    if (f.signals) { S.caps = { ...S.caps, signals: true }; if (S.thread && S.thread.messages) sigs.load(S.thread, true); }
    if (!f.invites) return;
    S.caps = { ...S.caps, invites: true, inviteAnswers: !!f.inviteAnswers && !!source.inviteAnswer };
    if (S.thread && S.thread.messages) { loadInvites(S.thread); paintReading(); }
  });

  // ── helpers ────────────────────────────────────────────────────────────────────────────────────────────
  const answers = createAnswers({ source, repaint: () => paintReading(), toast, t, win });
  const unsubs = createUnsubs({ source, repaint: () => paintReading(), toast, t });
  const cards = createCards({ source, repaint: () => paintReading() });
  const sigs = createSignals({ source, repaint: () => paintReading() });
  const acct = id => S.accounts.find(a => a.id === id);
  const isAgentBox = () => { const a = acct(S.account); return !!(a && a.owner_kind === 'agent'); };
  const visible = () => filterRows(S.rows, { account: S.account, view: S.view, unread: S.unread }).filter(r => !isAgentBox() || auditMatches(S.audit.list[r.id], S.audit.filter));
  const order = () => visible().map(r => r.key);
  const isListRoute = () => !['search', 'settings', 'agents', 'new-senders', 'legacy', 'snoozed'].includes(S.route.name);
  const hidden = () => !!prefs.hidden;
  const mover = createMover({ doc, root, source, h, toast, apply: (kind, rows, { target }) => act(kind === 'label' ? 'label' : 'move', rows, { target }) });
  // writing (a card of the card store, mounted by the card UI): offered only when the page can mount cards and a mailbox of the person can send
  const composer = createComposer({ doc, root, source, h, toast, loadCards: deps.cards || null, accounts: () => S.accounts, hidden });
  function setCompose() {
    const on = !!(source.compose && deps.cards && writable(S.accounts).length);
    if (on === !!S.caps.compose) return;
    S.caps = { ...S.caps, compose: on };
    const b = $('ma-compose-btn');
    if (b) { b.removeAttribute('aria-disabled'); if (!on) b.setAttribute('aria-disabled', 'true'); b.title = t(on ? 'mail.app.compose' : 'mail.app.soon.compose.title'); }
    if (S.thread && S.thread.messages) paintReading();
  }
  const writeFrom = mode => {
    if (!S.caps.compose) { toast(t('mail.app.soon.compose.title')); return; }
    if (mode === 'new') { composer.open({ mode, mailbox: S.account || '' }); return; }
    const th = S.thread, last = th && th.messages && th.messages[th.messages.length - 1];
    if (!last) return;
    composer.open({ mode, mailbox: th.mailbox, messageId: last.id });
  };

  function toast(text, undo) {
    const el = $('ma-toast');
    win.clearTimeout(toastTimer);
    el.innerHTML = `<span>${escHtml(text)}</span>` + (undo ? `<button type="button" class="ma-btn" data-act="undo">${escHtml(t('mail.app.undo'))}</button>` : '');
    el.dataset.on = '1';
    toastTimer = win.setTimeout(() => { el.dataset.on = ''; el.innerHTML = ''; S.lastUndo = null; }, undo ? UNDO_MS : 4000);
  }

  function paintTools() {
    const a = doc.activeElement;
    const key = a && $('ma-tools').contains(a) ? (a.dataset.act ? `[data-act="${a.dataset.act}"]` : a.dataset.pref ? `[data-pref="${a.dataset.pref}"][data-value="${a.dataset.value}"]` : '') : '';
    $('ma-tools').innerHTML = toolsHtml(h, prefs, themeChoice);
    main.dataset.split = prefs.split; main.dataset.density = prefs.density;
    if (key) { const again = $('ma-tools').querySelector(key); if (again) again.focus(); }
  }

  function paintNav() {
    const counts = { inbox: S.accounts.filter(a => a.owner_kind !== 'agent').reduce((n, a) => n + (a.unread || 0), 0) };
    const tmp = doc.createElement('div');
    tmp.innerHTML = shellHtml(h, S.route, prefs, { themeChoice, demo, embed, counts });
    $('ma-nav').innerHTML = tmp.querySelector('#ma-nav').innerHTML;
    const bar = root.querySelector('.ma-tabbar'), barNew = tmp.querySelector('.ma-tabbar');
    if (bar && barNew) { const keep = doc.activeElement && doc.activeElement.dataset && doc.activeElement.dataset.act === 'folders'; bar.innerHTML = barNew.innerHTML; if (keep) { const b = bar.querySelector('[data-act="folders"]'); if (b) b.focus(); } }
    const sheetNav = $('ma-folders-nav'), sheetNew = tmp.querySelector('#ma-folders-nav');
    if (sheetNav && sheetNew) sheetNav.innerHTML = sheetNew.innerHTML;
    const sync = $('ma-sync');
    if (sync) sync.innerHTML = `<h2>${escHtml(t('mail.app.sync.title'))}</h2><ul>` + S.accounts.map(a =>
      `<li class="${a.state === 'ok' ? '' : 'ma-warn'}"><span>${escHtml(a.label)}</span><small>${escHtml(a.state === 'ok' ? t(`mail.app.mode.${a.mode}`) : t('mail.app.sync.reauth'))}</small></li>`).join('') + `</ul>`;
    doc.title = `${t(`mail.app.nav.${S.route.name === 'settings' ? 'settings' : S.route.name}`)} · ${t('mail.app.brand')}`;
  }

  // ── sync now ───────────────────────────────────────────────────────────────────────────────────────────
  const syncView = () => ({ running: S.syncing, result: S.syncResult, last: lastSyncOf(syncTargets(S.accounts, S.account)), now: Date.now() });
  /** Update the button, the words and the index banner in place (no list repaint: the focus stays on the button). */
  function paintSync() {
    const btn = root.querySelector('[data-act="sync"]'), txt = $('ma-synctext'), ib = $('ma-indexbar');
    if (btn) { btn.setAttribute('aria-disabled', String(S.syncing)); btn.classList.toggle('ma-syncing', S.syncing); }
    if (txt) { const v = syncStatusHtml(h, syncView()); txt.dataset.state = v.state; txt.innerHTML = v.html; }
    if (ib) ib.innerHTML = indexBannerHtml(h, syncTargets(S.accounts, S.account), lang);
  }
  async function syncNow() {
    if (S.syncing || !source.sync) return;
    const ids = syncIds(syncTargets(S.accounts, S.account));
    S.syncing = true; S.syncResult = null; paintSync();
    let outcomes = [];
    try { if (ids.length) outcomes = (await source.sync(ids)).map(r => r.outcome); } catch { outcomes = ['error']; }
    S.syncing = false; S.syncResult = worst(outcomes);
    try { await loadAccounts(abort && abort.signal); } catch { /* keep the accounts we had */ }
    paintNav();
    if (isListRoute()) { const ok = await loadList({ signal: abort && abort.signal }); if (ok) paintList(); }
    paintSync();
    if (S.syncResult === 'ok') toast(t('mail.app.sync.done'));
  }
  // «Updated 3 min ago» ages by itself; while a search index is being rebuilt the numbers are fetched again
  const syncTick = win.setInterval(() => {
    if (!root.isConnected || S.syncing) return;
    if (indexProgress(syncTargets(S.accounts, S.account))) loadAccounts().then(paintSync, () => {}); else paintSync();
  }, 30000);

  // ── list ───────────────────────────────────────────────────────────────────────────────────────────────
  function listHtml() {
    const rows = visible();
    const why = whyNot(S.accounts, S.rows.filter(r => S.sel.keys.has(r.key)));
    let bodyHtml;
    if (S.error) bodyHtml = errorHtml(h, S.error);
    else if (S.loading && !S.rows.length) bodyHtml = skeletonHtml(h);
    else if (!rows.length) {
      const first = !S.rows.length;
      bodyHtml = messageHtml(h, { kind: 'empty', title: t(first ? 'mail.app.empty.title' : 'mail.app.empty.filtered.title'), body: t(first ? 'mail.app.empty.body' : 'mail.app.empty.filtered.body'),
        action: first ? null : { act: 'reset-filters', label: t('mail.app.reset_filters') } });
    } else {
      const now = new Date();
      bodyHtml = groupsHtml(h, groupByDay(rows, now), { of: r => ({ account: acct(r.mailbox), active: r.key === S.active, open: S.route.id && r.key === `${S.route.mailbox}/${S.route.id}`,
        selected: S.sel.keys.has(r.key), hidden: hidden(), why: whyNot(S.accounts, [r]), lang, now, audit: isAgentBox() ? S.audit.list[r.id] : null }) });
    }
    const failedNote = S.failed.length ? `<p class="ma-note" role="status">${escHtml(t('mail.app.partial', { n: S.failed.length }))}</p>` : '';
    const moreHtml = S.next ? `<button type="button" class="ma-btn ma-more" data-act="more">${escHtml(t('mail.app.more'))}</button>` : '';
    const agentBox = acct(S.account), bannerHtml = agentBox && agentBox.owner_kind === 'agent' ? agentBannerHtml(h, agentBox) : '';
    return `<div class="ma-pullhint" id="ma-pullhint" aria-hidden="true">${String(icon('sync'))}<span class="ma-pulltxt"></span></div>` + syncBarHtml(h, syncView()) +
      bannerHtml + accountBarHtml(h, S.accounts, S.account) + healthBarHtml(h, S.accounts, { hidden: hidden() }) +
      `<div id="ma-indexbar">${String(indexBannerHtml(h, syncTargets(S.accounts, S.account), lang))}</div>` + viewStripHtml(h, S.view, S.accounts) +
      (isAgentBox() ? auditFilterHtml(h, S.audit.filter) : '') + `<div class="ma-listtools"><button type="button" class="ma-pill" data-act="unread" aria-pressed="${String(S.unread)}">${escHtml(t('mail.app.unread_only'))}</button></div>` +
      (S.sel.keys.size ? bulkHtml(h, S.sel.keys.size, why, { snooze: !!S.caps.snooze, menu: S.bulkMenu }) : '') + failedNote + `<div class="ma-listbody" aria-busy="${String(S.loading)}">${bodyHtml}</div>${moreHtml}`;
  }

  function paintList() {
    const list = $('ma-list');
    if (!list) return;
    const keep = doc.activeElement && list.contains(doc.activeElement) ? doc.activeElement : null;
    const row = keep && keep.closest('[data-key]');
    const scroll = list.scrollTop;
    list.innerHTML = listHtml();
    list.scrollTop = scroll;
    if (keep) {
      const sel = row ? `[data-key="${CSS.escape(row.dataset.key)}"] ${keep.matches('[data-open]') ? '[data-open]' : keep.matches('[data-select]') ? '[data-select]' : keep.matches('.ma-star') ? '.ma-star' : '[data-open]'}`
        : (keep.dataset.view ? `[data-view="${keep.dataset.view}"]` : keep.dataset.account !== undefined && keep.matches('[data-account]') ? `[data-account="${CSS.escape(keep.dataset.account)}"]` : keep.dataset.act ? `[data-act="${keep.dataset.act}"]` : '');
      const again = sel && list.querySelector(sel);
      if (again) again.focus({ preventScroll: true });
    }
    paintNav();
  }

  function paintReading() {
    const read = $('ma-read');
    if (!read) return;
    main.dataset.reading = S.route.id ? '1' : '';
    if (!S.route.id) { read.innerHTML = emptyReadingHtml(h); return; }
    if (S.thread === 'loading') { read.innerHTML = skeletonHtml(h, 5); return; }
    if (S.thread && S.thread.error) { read.innerHTML = errorHtml(h, S.thread.error); return; }
    if (S.thread) {
      const keep = read.scrollTop;
      read.innerHTML = readingHtml(h, S.thread, { explain: S.explain, open: S.open, hidden: hidden(), lang, now: new Date(), viewMode: S.viewMode, remote: S.remote, caps: S.caps, invites: S.invites, answers: answers.state, signals: sigs.found, unsubs: unsubs.state, cards: cards.cards, audit: S.audit.thread, htmlUrl: (m, id) => source.htmlUrl(m, id) });
      read.scrollTop = keep;
      if (S.caps.filing && source.filing) { if (!filingCtl) filingCtl = createFiling(read, { source, h, toast, hidden, auto: true }); filingCtl.mount(); }
    }
  }

  function paintMain() {
    if (!isListRoute()) return;
    if (!$('ma-list')) main.innerHTML = `<div class="ma-list" id="ma-list"></div><section class="ma-read" id="ma-read" aria-live="polite"></section>`;
    paintList(); paintReading();
  }

  // ── data ───────────────────────────────────────────────────────────────────────────────────────────────
  async function loadAccounts(signal) {
    S.accounts = await source.accounts({ signal });
    setCompose();
  }

  async function loadList({ append = false, signal } = {}) {
    S.loading = true; S.error = '';
    if (!append) paintList();
    try {
      const d = await source.list({ folder: S.route.name, account: S.account, unread: S.unread, cursor: append ? S.next : null, accounts: S.accounts }, { signal });
      const fresh = toRows(d.items);
      if (append) { const have = new Set(S.rows.map(r => r.key)); S.rows = [...S.rows, ...fresh.filter(r => !have.has(r.key))].sort((a, b) => Date.parse(b.date) - Date.parse(a.date)); }
      else S.rows = fresh;
      S.next = d.next || null; S.failed = d.failed || [];
      for (const r of S.rows) { const s = siteOf(addrHost(r.from && r.from.addr)); if (s) S.seen.add(s); }
      if (!append) loadAudit(signal);
    } catch (e) {
      if (e && e.name === 'AbortError') return false;
      S.error = errorKind(e);
    }
    S.loading = false;
    S.listSig = `${S.route.name}|${S.account}|${S.unread}`;
    return true;
  }

  /** What the agent did with each received message of an agent's mailbox (the chip and the filter of the list). Best effort: an older server has no such route. */
  async function loadAudit(signal) {
    S.audit.list = {};
    if (!isAgentBox() || !source.agentAudit) return;
    try { const d = await source.agentAudit.list(S.account, { signal }); S.audit.list = (d && d.audit) || {}; paintList(); } catch { /* the list stays as it is */ }
  }

  async function loadThreadAudit(mailbox, tid, mine) {
    S.audit.thread = null;
    const a = acct(mailbox);
    if (!a || a.owner_kind !== 'agent' || !source.agentAudit || !tid) return;
    try { const d = await source.agentAudit.thread(mailbox, tid, { signal: abort && abort.signal }); if (mine === seq) { S.audit.thread = (d && d.audit) || null; paintReading(); } } catch { /* no panel */ }
  }

  async function setAllOpen(open) {
    const th = S.thread;
    if (!th || th === 'loading' || th.error || !th.messages) return;
    if (!open) { S.open = new Set(); paintReading(); return; }
    S.open = new Set(th.messages.map(m => m.id));
    paintReading();
    await Promise.all(th.messages.filter(m => typeof m.text !== 'string').map(async m => {
      try { Object.assign(m, await source.message(th.mailbox, m.id, {}, { signal: abort && abort.signal })); } catch { m.text = ''; }
    }));
    paintReading();
  }

  async function explainMessage() {
    const th = S.thread;
    if (!th || th === 'loading' || th.error || !source.ai || !th.messages || !th.messages.length) return;
    const m = th.messages[th.messages.length - 1];
    const key = `${th.mailbox}/${m.id}`;
    if (S.explain && S.explain.key === key) { S.explain = null; paintReading(); return; }
    S.explain = { key, loading: true }; paintReading();
    try { const data = await source.ai.explain(th.mailbox, { kind: 'message', id: m.id }); if (S.explain && S.explain.key === key) S.explain = { key, data }; }
    catch { if (S.explain && S.explain.key === key) S.explain = { key, error: true }; }
    paintReading();
  }

  // calendar invitations (M9): asked per message, only when the server says it has them on; a failure just means no card
  function loadInvites(th) {
    if (!S.caps.invites || !source.invite) return;
    for (const m of th.messages || []) {
      if (!hasInvite(m) || m.id in S.invites) continue;
      S.invites[m.id] = null;
      Promise.resolve(source.invite(m.mailbox || th.mailbox, m.id, { signal: abort && abort.signal })).then(inv => { S.invites[m.id] = inv || null; if (S.thread === th) paintReading(); }).catch(() => { /* no card */ });
    }
  }

  async function loadThread(mailbox, id, mine, { quotes = false } = {}) {
    S.explain = null;
    S.thread = 'loading'; paintReading();
    try {
      const th = await source.thread(mailbox, id, { quotes }, { signal: abort && abort.signal });
      if (mine !== seq) return;
      S.thread = th;
      S.open = new Set();
      loadThreadAudit(mailbox, id, mine);
      loadInvites(th);
      cards.load(th, !!S.caps.contacts);
      sigs.load(th, !!S.caps.signals);
      // opening marks the conversation read (when the account allows it); the row follows at once
      const row = S.rows.find(r => r.key === `${mailbox}/${id}`);
      if (row && row.unread && !whyNot(S.accounts, [row])) act('read', [row], { silent: true });
    } catch (e) {
      if (mine !== seq || (e && e.name === 'AbortError')) return;
      S.thread = { error: errorKind(e) };
    }
    paintReading(); paintList();
  }

  function paintSearch({ focus = '' } = {}) {
    const host = $('ma-searchhost');
    if (!host) return;
    const st = S.search;
    st.errors = parse(st.text).errors;
    host.innerHTML = searchPageHtml(h, { ...st, accounts: S.accounts, caps: S.caps, hidden: hidden(), lang, now: new Date(), more: !!st.next });
    if (focus) { const el = host.querySelector(focus); if (el) { el.focus(); if (el.setSelectionRange && el.type === 'search') el.setSelectionRange(el.value.length, el.value.length); } }
  }

  async function runSearch({ append = false } = {}) {
    const st = S.search;
    if (!st.text.trim()) { st.rows = []; st.searched = false; st.next = null; paintSearch(); return; }
    st.loading = !append; st.error = false; paintSearch({ focus: doc.activeElement && doc.activeElement.id === 'ma-sq' ? '#ma-sq' : '' });
    const sm = ++sseq;
    try {
      const d = await source.search(st.text, { cursor: append ? st.next : null, accounts: S.accounts, scope: st.scope }, { signal: abort && abort.signal });
      if (sm !== sseq || S.route.name !== 'search') return;
      st.rows = append ? [...st.rows, ...d.rows.filter(r => !st.rows.some(x => x.key === r.key))] : d.rows;
      st.next = d.next || null; st.ms = d.ms; st.searched = true;
    } catch (e) { if (e && e.name === 'AbortError') return; st.error = true; st.searched = true; }
    st.loading = false;
    if (S.route.name === 'search') paintSearch({ focus: doc.activeElement && doc.activeElement.id === 'ma-sq' ? '#ma-sq' : '' });
  }

  async function expand(mid) {
    S.open = new Set(S.open); S.open.add(mid);
    const m = S.thread && S.thread.messages && S.thread.messages.find(x => x.id === mid);
    if (m && typeof m.text !== 'string') {
      try { Object.assign(m, await source.message(S.thread.mailbox, mid, {}, { signal: abort && abort.signal })); } catch { m.text = ''; }
    }
    paintReading();
  }

  async function showQuotes(mid) {
    if (!S.thread || S.thread.error || S.thread === 'loading') return;
    const m = S.thread.messages.find(x => x.id === mid);
    if (!m) return;
    try { Object.assign(m, await source.message(S.thread.mailbox, mid, { quotes: true }, { signal: abort && abort.signal })); paintReading(); }
    catch { toast(t('mail.app.act_failed')); }
  }

  function openLinkPop(url, from) {
    const info = linkInfo(url, from, S.seen);
    if (!info) return;
    S.pendingLink = info;
    const pop = $('ma-linkpop');
    pop._opener = doc.activeElement;
    pop.innerHTML = linkPopHtml(h, info);
    pop.hidden = false;
    pop.querySelector('[role=dialog]').focus();
  }
  function closeLinkPop() { const pop = $('ma-linkpop'); if (pop.hidden) return false; pop.hidden = true; pop.innerHTML = ''; S.pendingLink = null; if (pop._opener && pop._opener.focus) pop._opener.focus(); return true; }

  async function show({ focus = true } = {}) {
    const mine = ++seq;
    if (abort) abort.abort();
    abort = new AbortController();
    if (legacy) { legacy.destroy(); legacy = null; }
    if (settingsCtl) { settingsCtl.destroy(); settingsCtl = null; }
    if (agentsCtl) { agentsCtl.destroy(); agentsCtl = null; }
    if (boxesCtl) { boxesCtl.destroy(); boxesCtl = null; }
    S.route = parseRoute(nav.get());
    paintNav();
    main.dataset.page = isListRoute() ? '' : '1';
    if (!isListRoute()) { main.dataset.reading = ''; await showPage(mine); return; }
    S.thread = null; S.open = new Set();
    if (!S.accounts.length && !S.error) {
      main.innerHTML = skeletonHtml(h, 8);
      try { await loadAccounts(abort.signal); } catch (e) { if (mine !== seq) return; main.innerHTML = errorHtml(h, errorKind(e)); return; }
      if (mine !== seq) return;
      if (!S.accounts.length) { main.innerHTML = messageHtml(h, { kind: 'empty', title: t('mail.app.noaccounts.title'), body: t('mail.app.noaccounts.body'), action: { href: h.href('settings', 'accounts'), label: t('mail.app.open_accounts') } }); return; }
    }
    paintMain();
    if (S.listSig !== `${S.route.name}|${S.account}|${S.unread}`) { S.sel = emptySel(); const ok = await loadList({ signal: abort.signal }); if (mine !== seq || !ok) return; }
    paintMain();
    if (S.route.id) { S.active = `${S.route.mailbox}/${S.route.id}`; await loadThread(S.route.mailbox, S.route.id, mine); }
    else if (focus) main.focus({ preventScroll: true });
    doc.documentElement.dataset.maReady = '1';
  }

  async function showPage(mine) {
    const r = S.route.name;
    if (r === 'legacy') {
      main.innerHTML = '';
      if (deps.legacy) { const el = doc.createElement('div'); el.className = 'ma-legacy'; main.appendChild(el); legacy = await deps.legacy(el); }
      else main.innerHTML = messageHtml(h, { kind: 'info', title: t('mail.app.nav.legacy'), body: t('mail.app.soon.legacy.body') });
    } else if (r === 'search') {
      main.innerHTML = '<div class="ma-page ma-page-wide" id="ma-searchhost"></div>';
      if (!S.accounts.length) { try { await loadAccounts(abort.signal); } catch (e) { if (mine !== seq) return; main.innerHTML = errorHtml(h, errorKind(e)); return; } }
      if (source.saved) { try { S.search.saved = await source.saved.list(); } catch { S.search.saved = []; } }
      if (S.query) { S.search.text = S.query; S.query = ''; await runSearch(); }
      else paintSearch();
    } else if (r === 'settings') {
      main.innerHTML = '<div class="ma-page ma-page-wide" id="ma-settingshost"></div>';
      settingsCtl = createSettings($('ma-settingshost'), { source, h, win, accounts: () => S.accounts, prefs, hidden, getTheme: () => themeChoice,
        setTheme: v => { themeChoice = v; applyTheme(); paintTools(); }, setPref, toast,
        reloadAccounts: async () => { S.accounts = await source.accounts(); paintNav(); } });
      if (!S.accounts.length) { try { await loadAccounts(abort.signal); } catch { /* the page shows its own error */ } }
      await settingsCtl.show(S.route.id || 'accounts');
    } else if (r === 'agents') {
      // the agents' mailboxes need no switch (they read the existing agent routes); only the suggestions for the person's own mailboxes do
      main.innerHTML = '<div class="ma-page ma-page-wide"><div id="ma-agentboxeshost"></div><div id="ma-agentshost"></div></div>';
      if (!S.accounts.length) { try { await loadAccounts(abort.signal); } catch { /* the page shows its own state */ } }
      if (mine !== seq) return;
      const proposals = !!(await featuresP).agentsPage;
      if (mine !== seq) return;
      boxesCtl = createAgentBoxes($('ma-agentboxeshost'), { source, h, win, lang, accounts: () => S.accounts, hidden, toast,
        openMailbox: id => { S.account = id; S.view = 'all'; S.unread = false; nav.set(routeHref('inbox')); reload(); } });
      const boxesDone = boxesCtl.show();
      if (proposals) {
        agentsCtl = createAgents($('ma-agentshost'), { source, h, win, lang, accounts: () => S.accounts, hidden, toast, noDrafts: true });
        await Promise.all([boxesDone, agentsCtl.show()]);
      } else {
        $('ma-agentshost').innerHTML = `<p class="ma-muted">${escHtml(t('mail.app.ag.proposals_off'))}</p>`;
        await boxesDone;
      }
    } else if (r === 'new-senders' || r === 'snoozed') {
      const key = r === 'new-senders' ? 'senders' : 'snooze';
      const soonBlockHtml = soonHtml(h, key);
      main.innerHTML = `<div class="ma-page">${soonBlockHtml}</div>`;
    }
    if (mine === seq) doc.documentElement.dataset.maReady = '1';
  }

  // ── actions ────────────────────────────────────────────────────────────────────────────────────────────
  async function act(action, rows, { silent = false, force = '', target = '' } = {}) {
    if (!rows.length) return;
    const why = whyNot(S.accounts, rows);
    if (why) { toast(t(`mail.app.off.${why}`)); return; }
    if (action === 'move' && !target) { mover.open(rows); return; }          // the picker comes first; its choice calls act again with a target
    const keys = rows.map(r => r.key);
    const groups = bulkOps(force || action, rows, target);
    const before = S.rows;
    if (!silent) { S.rows = applyLocal(S.rows, force || action, keys); if (['archive', 'trash', 'spam'].includes(action)) { S.sel = emptySel(); if (S.route.id && keys.includes(`${S.route.mailbox}/${S.route.id}`)) nav.set(routeHref(S.route.name)); } paintList(); }
    const undos = [];
    let appliedAny = false;
    try {
      for (const g of groups) {
        const r = await source.act(g.mailbox, g.ops, `${Date.now()}-${g.mailbox}`);
        appliedAny = true;
        if (r.undo) undos.push({ mailbox: g.mailbox, id: r.undo });
        if (r.failed && r.failed.length) throw new Error('partial');
      }
      if (!silent) { S.lastUndo = undos.length ? undos : null; toast(t(`mail.app.done.${action}`, { n: rows.length }), undos.length > 0); }
    } catch {
      if (!silent && undos.length) S.lastUndo = undos;                   // what the server did apply can still be undone
      if (!appliedAny) { S.rows = before; paintList(); }                 // nothing happened: put the rows back
      else { S.listSig = ''; await loadList({ signal: abort && abort.signal }); paintList(); }       // some groups were applied: show the truth
      toast(t('mail.app.act_failed'), !silent && undos.length > 0);
    }
    if (silent) { S.rows = applyLocal(S.rows, 'read', keys); paintList(); }
  }

  async function undo() {
    const u = S.lastUndo;
    if (!u) { toast(t('mail.app.nothing_to_undo')); return; }
    S.lastUndo = null;
    try { for (const x of u) await source.undo(x.mailbox, x.id); toast(t('mail.app.undone')); S.listSig = ''; await loadList({ signal: abort.signal }); paintList(); }
    catch { toast(t('mail.app.act_failed')); }
  }

  const targetRows = () => {
    if (S.sel.keys.size) return S.rows.filter(r => S.sel.keys.has(r.key));
    const k = S.route.id ? `${S.route.mailbox}/${S.route.id}` : S.active;
    return S.rows.filter(r => r.key === k);
  };

  function setPref(key, value) { prefs[key] = value; savePref(stores, key, value); paintTools(); if (key === 'hidden') { paintList(); paintReading(); } if (key === 'keys') { /* sheet checkbox already shows it */ } }

  // ── palette ────────────────────────────────────────────────────────────────────────────────────────────
  const palette = mountPalette(doc, {
    emptyText: t('mail.app.palette.none'),
    getItems: () => [
      ...FOLDERS.map(f => ({ id: `go:${f.id}`, label: t(`mail.app.nav.${f.id}`), hint: t('mail.app.palette.go'), keywords: f.id })),
      { id: 'go:search', label: t('mail.app.nav.search'), hint: t('mail.app.palette.go'), keywords: 'find cerca' },
      { id: 'go:settings', label: t('mail.app.nav.settings'), hint: t('mail.app.palette.go'), keywords: 'accounts rules impostazioni' },
      { id: 'go:agents', label: t('mail.app.nav.agents'), hint: t('mail.app.palette.go'), keywords: 'agent assistant' },
      { id: 'go:legacy', label: t('mail.app.nav.legacy'), hint: t('mail.app.palette.go'), keywords: 'old classic' },
      ...(S.sel.keys.size || S.route.id ? WRITE_ACTIONS.filter(a => a !== 'snooze').map(a => ({ id: `act:${a}`, label: t(`mail.app.act.${a}`), hint: t('mail.app.palette.selection'), keywords: a })) : []),
      { id: 'act:hide', label: t('mail.app.hide'), hint: t('mail.app.palette.switch'), keywords: 'privacy' },
      { id: 'act:theme', label: t('mail.app.theme_label', { mode: t(`mail.app.theme_mode.${nextTheme(themeChoice)}`) }), hint: t('mail.app.palette.switch'), keywords: 'dark light' },
      { id: 'act:sync', label: t('mail.app.sync.now'), hint: t('mail.app.palette.action'), keywords: 'refresh sync aggiorna sincronizza fetch' },
      { id: 'act:help', label: t('mail.app.keys.title'), hint: t('mail.app.palette.switch'), keywords: 'shortcuts tasti' },
      ...S.accounts.filter(a => a.owner_kind !== 'agent').map(a => ({ id: `acc:${a.id}`, label: t('mail.app.palette.only', { name: a.label }), hint: t('mail.app.palette.filter'), keywords: a.address })),
    ],
    onRun: id => command(id),
  });

  function command(id) {
    if (id.startsWith('go:')) nav.set(id === 'go:settings' ? routeHref('settings', 'accounts') : routeHref(id.slice(3)));
    else if (id.startsWith('acc:')) { S.account = id.slice(4); nav.set(routeHref('inbox')); reload(); }
    else if (id === 'act:hide') setPref('hidden', !prefs.hidden);
    else if (id === 'act:theme') { themeChoice = nextTheme(themeChoice); applyTheme(); paintTools(); }
    else if (id === 'act:help') openHelp();
    else if (id === 'act:sync') syncNow();
    else if (id.startsWith('act:')) act(id.slice(4), targetRows());
  }

  async function reload() { S.syncResult = null; S.sel = emptySel(); S.listSig = ''; S.rows = []; await show({ focus: false }); }

  function openFolders() { const m = $('ma-folders'); if (!m) return; m._opener = doc.activeElement; m.hidden = false; m.querySelector('[role=dialog]').focus(); }
  function closeFolders() { const m = $('ma-folders'); if (!m || m.hidden) return false; m.hidden = true; if (m._opener && m._opener.isConnected && m._opener.focus) m._opener.focus(); return true; }
  function openHelp() { const m = $('ma-help'); m._opener = doc.activeElement; m.hidden = false; m.querySelector('[role=dialog]').focus(); }
  function closeHelp() { const m = $('ma-help'); if (m.hidden) return false; m.hidden = true; if (m._opener && m._opener.focus) m._opener.focus(); return true; }

  // ── events ─────────────────────────────────────────────────────────────────────────────────────────────
  on(root, 'click', e => {
    const el = e.target.closest('button, a, input');
    if (!el) return;
    const rowEl = el.closest('[data-key]');
    const key = rowEl && rowEl.dataset.key;
    const lk = e.target.closest('[data-link]');
    if (lk) { e.preventDefault(); openLinkPop(lk.dataset.link, lk.dataset.from); return; }
    if (el.dataset.linkDo) {
      const info = S.pendingLink;
      if (el.dataset.linkDo === 'open' && info) { S.seen.add(siteOf(info.host)); win.open(info.url, '_blank', 'noopener,noreferrer'); }
      else if (el.dataset.linkDo === 'copy' && info) { safe(() => win.navigator.clipboard.writeText(info.url)); toast(t('mail.app.link.copied')); }
      closeLinkPop(); return;
    }
    const risky = el.closest('[data-risky]');
    if (risky) { if (!win.confirm(t('mail.app.read.risky_confirm', { name: risky.dataset.risky }))) { e.preventDefault(); return; } risky.setAttribute('href', `${risky.getAttribute('href')}${risky.getAttribute('href').includes('?') ? '&' : '?'}confirm=true`); return; }
    if (el.dataset.auditFilter !== undefined) { S.audit.filter = el.dataset.auditFilter; paintList(); return; }
    if (el.dataset.auditOpen) { expand(el.dataset.auditOpen); return; }
    if (el.dataset.expand) { if (S.open.has(el.dataset.expand) && el.getAttribute('aria-expanded') === 'true') { S.open = new Set([...S.open].filter(x => x !== el.dataset.expand)); paintReading(); } else expand(el.dataset.expand); return; }
    if (answers.click(el, S.thread)) return;
    if (unsubs.click(el, S.thread)) return;
    if (el.dataset.quotes) { showQuotes(el.dataset.quotes); return; }
    if (el.dataset.viewmode) { S.viewMode = { ...S.viewMode, [el.dataset.mid]: el.dataset.viewmode }; paintReading(); return; }
    if (el.dataset.remote) {
      if (el.getAttribute('aria-disabled') === 'true') { toast(t('mail.app.remote.no_proxy')); return; }
      const m = S.thread && S.thread.messages.find(x => x.id === el.dataset.mid);
      const site = siteOf(addrHost(m && m.from && m.from.addr));
      if (el.dataset.remote === 'once') S.remote.once.add(el.dataset.mid);
      else if (el.dataset.remote === 'always') S.remote.always.add(site);
      else { S.remote.once.delete(el.dataset.mid); S.remote.always.delete(site); }
      paintReading(); return;
    }
    if (el.dataset.ex === 'close' && el.closest('.ma-read')) { S.explain = null; paintReading(); return; }
    if (el.dataset.readAct) {
      const a = el.dataset.readAct;
      if (a === 'explain') { explainMessage(); return; }
      if (a === 'reply' || a === 'reply_all' || a === 'forward') { writeFrom(a); return; }
      if (el.getAttribute('aria-disabled') === 'true') { toast(t(a === 'ask' ? 'mail.app.read.ask_soon' : 'mail.app.soon.compose.title')); return; }
      act(a, targetRows()); return;
    }
    if (el.dataset.extract) { toast(t('mail.app.read.extract_soon')); return; }
    const res = el.closest('.ma-result');
    if (res && el.matches('[data-open]')) { const r = S.search.rows.find(x => x.key === res.dataset.key); if (r) nav.set(routeHref('inbox', r.mailbox, r.thread_id || r.id)); return; }
    if (el.dataset.op) {
      const k = el.dataset.op, v = el.dataset.value;
      if (k === 'in-account') { S.search.scope = S.search.scope === v ? '' : v; runSearch(); return; }
      const on = parse(S.search.text).ops.some(o => o.key === k && o.value === v);
      S.search.text = on ? removeOp(S.search.text, k, v) : setOp(S.search.text, k, v, { repeat: k === 'is' });
      runSearch(); return;
    }
    if (el.dataset.insert) { const sep = S.search.text && !S.search.text.endsWith(' ') ? ' ' : ''; S.search.text += sep + el.dataset.insert; paintSearch({ focus: '#ma-sq' }); return; }
    if (el.dataset.savedRun) { const s = S.search.saved.find(x => x.id === el.dataset.savedRun); if (s) { S.search.text = s.text; runSearch(); } return; }
    if (el.dataset.savedDel && source.saved) { source.saved.remove(el.dataset.savedDel).then(async () => { S.search.saved = await source.saved.list(); paintSearch(); }); return; }
    if (el.hasAttribute('data-saved-save')) {
      if (el.getAttribute('aria-disabled') === 'true') { toast(t(S.caps.savedSearches ? 'mail.app.search.save_empty' : 'mail.app.search.saved_off')); return; }
      const name = S.search.text.slice(0, 40);
      source.saved.save(name, S.search.text).then(async () => { S.search.saved = await source.saved.list(); paintSearch(); toast(t('mail.app.search.saved_ok')); });
      return;
    }
    if (el.matches('[data-open]') && key) { const r = S.rows.find(x => x.key === key); if (r) { S.active = key; nav.set(routeHref(S.route.name, r.mailbox, r.thread_id || r.id)); } return; }
    if (el.matches('[data-select]') && key) { S.sel = e.shiftKey ? selRange(S.sel, order(), key) : selToggle(S.sel, key); paintList(); return; }
    if (el.dataset.rowAct && key) { const r = S.rows.find(x => x.key === key); if (el.dataset.rowAct === 'snooze') toast(t('mail.app.soon.snooze.title')); else if (r) act(el.dataset.rowAct, [r]); return; }
    if (el.dataset.account !== undefined && el.matches('.ma-pill')) { S.account = el.dataset.account; reload(); return; }
    if (el.dataset.view) { if (el.getAttribute('aria-disabled') === 'true') { toast(t('mail.app.view_needs_index')); return; } S.view = el.dataset.view; S.active = ''; paintList(); return; }
    if (el.dataset.bulk) {
      if (el.dataset.bulk === 'more') { S.bulkMenu = !S.bulkMenu; paintList(); return; }
      S.bulkMenu = false;
      if (el.dataset.bulk === 'clear') { S.sel = emptySel(); paintList(); } else act(el.dataset.bulk, targetRows());
      return;
    }
    if (el.dataset.pref) { setPref(el.dataset.pref, el.dataset.value); return; }
    const a = el.dataset.act;
    if (!a) return;
    if (a === 'hide') command('act:hide'); else if (a === 'theme') command('act:theme'); else if (a === 'palette') palette.open();
    else if (a === 'help') openHelp(); else if (a === 'help-close') closeHelp();
    else if (a === 'folders') openFolders(); else if (a === 'folders-close') closeFolders();
    else if (a === 'undo') undo(); else if (a === 'retry') reload(); else if (a === 'sync') syncNow();
    else if (a === 'more') loadList({ append: true, signal: abort.signal }).then(paintList);
    else if (a === 'search-more') runSearch({ append: true });
    else if (a === 'retry-search') runSearch();
    else if (a === 'unread') { S.unread = !S.unread; reload(); }
    else if (a === 'thread-expand') { const th = S.thread; const last = th && th.messages ? th.messages.length - 1 : -1; const all = !!th && !!th.messages && th.messages.every((m, i) => i === last || S.open.has(m.id)); setAllOpen(!all); }
    else if (a === 'reset-filters') { S.account = ''; S.view = 'all'; S.unread = false; reload(); }
    else if (a === 'back') nav.set(routeHref(S.route.name));
    else if (a === 'compose') writeFrom('new');
  });
  on($('ma-linkpop'), 'keydown', e => { if (e.key === 'Escape') { e.preventDefault(); closeLinkPop(); } });
  on($('ma-linkpop'), 'mousedown', e => { if (e.target === $('ma-linkpop')) closeLinkPop(); });
  if ($('ma-folders')) {
    on($('ma-folders'), 'keydown', e => { if (e.key === 'Escape') { e.preventDefault(); closeFolders(); } });
    on($('ma-folders'), 'mousedown', e => { if (e.target === $('ma-folders')) closeFolders(); });
    on($('ma-folders'), 'click', e => { if (e.target.closest('a[href]')) { const m = $('ma-folders'); m._opener = null; closeFolders(); } });
  }
  on($('ma-help'), 'keydown', e => { if (e.key === 'Escape') { e.preventDefault(); closeHelp(); } });
  on(root, 'change', e => {
    if (e.target.matches('[data-pref-keys]')) setPref('keys', e.target.checked);
    else if (e.target.matches('[data-op-text]') || e.target.matches('[data-op-date]')) {
      const k = e.target.dataset.opText || e.target.dataset.opDate;
      S.search.text = setOp(S.search.text, k, String(e.target.value || '').trim());
      runSearch();
    }
  });
  on(root, 'submit', e => {
    if (e.target.matches('[data-search-page]')) { e.preventDefault(); S.search.text = String(e.target.querySelector('input').value || '').trim(); runSearch(); return; }
    if (!e.target.matches('[data-search-form]')) return;
    e.preventDefault();
    S.query = String(e.target.querySelector('input').value || '').trim();     // memory only, never the URL
    if (S.route.name === 'search') { S.search.text = S.query; S.query = ''; runSearch(); } else nav.set(routeHref('search'));
  });

  let gseq = '';
  on(doc, 'keydown', e => {
    if (!root.isConnected || (embed && root.getClientRects().length === 0)) return;     // embedded in a hidden tab: keys belong to the Brain
    if (e.defaultPrevented) return;
    if (embed && (e.ctrlKey || e.metaKey) && !root.contains(doc.activeElement)) return;
    const { action, seq: s2 } = keyAction(e, gseq, prefs.keys);
    gseq = s2;
    if (!action) return;
    if (action === 'palette') { e.preventDefault(); palette.isOpen() ? palette.close() : palette.open(); return; }
    if (palette.isOpen() || !$('ma-linkpop').hidden) return;
    if ($('ma-folders') && !$('ma-folders').hidden) return;
    if ($('ma-composer') || $('ma-mover')) return;                 // typing in a message, or the picker, owns the keyboard
    if (!$('ma-help').hidden) { if (action === 'back' || action === 'help') { e.preventDefault(); closeHelp(); } return; }
    const rows = visible();
    const ord = rows.map(r => r.key);
    switch (action) {
      case 'next': case 'prev': { const i = step(ord, S.active, action === 'next' ? 1 : -1); if (i >= 0) { S.active = ord[i]; const el = root.querySelector(`[data-key="${CSS.escape(S.active)}"]`); root.querySelectorAll('.ma-active').forEach(x => x.classList.remove('ma-active')); if (el) { el.classList.add('ma-active'); const b = el.querySelector('[data-open]'); b.focus({ preventScroll: true }); el.scrollIntoView({ block: 'nearest' }); } } e.preventDefault(); break; }
      case 'open': { if (doc.activeElement && doc.activeElement.matches('button, a, input')) return; const r = rows.find(x => x.key === S.active); if (r) nav.set(routeHref(S.route.name, r.mailbox, r.thread_id || r.id)); break; }
      case 'back': if (S.sel.keys.size) { S.sel = emptySel(); paintList(); } else if (S.route.id) nav.set(routeHref(S.route.name)); break;
      case 'list': if (S.route.id) nav.set(routeHref(S.route.name)); break;
      case 'search': e.preventDefault(); ($('ma-sq') || $('ma-q')).focus(); break;
      case 'help': e.preventDefault(); openHelp(); break;
      case 'select': if (S.active) { S.sel = selToggle(S.sel, S.active); paintList(); } break;
      case 'archive': case 'trash': case 'spam': case 'star': case 'read': act(action, targetRows()); break;
      case 'undo': undo(); break;
      case 'sync': e.preventDefault(); syncNow(); break;
      case 'go_inbox': nav.set(routeHref('inbox')); break;
      case 'go_new': nav.set(routeHref('new-senders')); break;
      case 'go_agents': nav.set(routeHref('agents')); break;
      case 'move_to': case 'label': e.preventDefault(); act('move', targetRows()); break;
      case 'reply': case 'reply_all': case 'forward': case 'compose': e.preventDefault(); writeFrom(action === 'compose' ? 'new' : action); break;
      case 'snooze': toast(t('mail.app.soon.snooze.title')); break;
      default: break;
    }
  });
  // pull-to-refresh (touch only: these events do not exist for a mouse); the button above is the same thing for everyone else
  let pull = null;
  const pullEnd = () => { pull = null; const p = $('ma-pullhint'); if (p) { p.style.height = ''; p.dataset.state = ''; } };
  on(root, 'touchstart', e => { const l = e.target.closest && e.target.closest('#ma-list'); pull = l && l.scrollTop <= 0 && !S.syncing && e.touches.length === 1 ? { y: e.touches[0].clientY, d: 0 } : null; }, { passive: true });
  on(root, 'touchmove', e => {
    if (!pull) return;
    const l = $('ma-list'), p = $('ma-pullhint');
    if (!l || !p || l.scrollTop > 0) { pullEnd(); return; }
    pull.d = pullDistance(e.touches[0].clientY - pull.y);
    const st = pullState(pull.d);
    p.style.height = `${Math.round(pull.d)}px`; p.dataset.state = st;
    p.querySelector('.ma-pulltxt').textContent = st === 'none' ? '' : t(st === 'release' ? 'mail.app.sync.release' : 'mail.app.sync.pull');
  }, { passive: true });
  on(root, 'touchend', () => { const go = pull && pullState(pull.d) === 'release'; pullEnd(); if (go) syncNow(); });
  on(root, 'touchcancel', pullEnd);
  on(doc, 'click', e => { const sel = e.target.closest('[data-skip]'); if (sel) { e.preventDefault(); main.focus(); } });
  listeners.push(nav.listen(() => { show({ focus: false }); }));
  if (nav.memory) on(root, 'click', e => { const a = e.target.closest('a[href^="#/"]'); if (a) { e.preventDefault(); nav.set(a.getAttribute('href')); } });
  on(win, 'online', () => { $('ma-offline').hidden = true; });
  on(win, 'offline', () => { $('ma-offline').hidden = false; });
  if (win.navigator && win.navigator.onLine === false) $('ma-offline').hidden = false;
  if (win.matchMedia) { const mq = win.matchMedia('(prefers-color-scheme: light)'); on(mq, 'change', () => { if (themeChoice === 'auto') applyTheme(); }); }

  applyTheme();
  win.__maReady = show();
  return { show, refresh: () => { S.listSig = ''; return show({ focus: false }); }, palette, destroy() { win.clearInterval(syncTick); listeners.forEach(f => f()); if (settingsCtl) settingsCtl.destroy(); if (agentsCtl) agentsCtl.destroy(); if (boxesCtl) boxesCtl.destroy(); if (legacy) legacy.destroy(); if (abort) abort.abort(); win.clearTimeout(toastTimer); root.innerHTML = ''; }, state: S };
}
