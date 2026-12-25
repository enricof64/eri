// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (web), the page controller: state, fetching, events. The screens themselves are in `screens.js` (pure).
 *
 * Mounted by `tabs/finanza.js` once the contract answers (`status`). Every request carries a sequence number and an
 * AbortController: a slow answer of an old click can never land on a newer screen (the same reason `finanza.js` and
 * `mappa.js` keep a counter). The contract is read only (SPEC §900) except the person's own sharing switch (§911) and the Data tab (§919),
 * whose writes wait for an approval on the phone.
 */
import { escHtml, spinner, orb } from '../ui.js';
import { t, has, lang } from '../i18n.js';
import { fmtMoney, fmtPct, fmtDay, monthRange, shiftMonth } from './format.js';
import { classifyError } from './contract.js';
import { createDataTab } from './data-tab.js';
import { renderSplit, createSplit } from './split-tab.js';
import { isRich as assetsRich, renderList as renderAssetList, renderDetail as renderAssetDetail, renderHouseholdAssets, createAssetsTab } from './assets-tab.js';
import { hasEntities, renderEntities, renderEntity, renderStakeBlocks, createEntitiesTab } from './entities-tab.js';
import { planViews, MONTH_VIEWS } from './plan-screens.js';
import { renderShell, renderToday, renderPortfolio, renderInvestment, renderBank, renderBankList, renderBudget, renderHousehold, renderAssets, renderState } from './screens.js';

export function createState() {
  return {
    view: 'today', nw: 'total', period: '1M', dim: 'asset', detail: null, invTab: 'positions', invPeriod: 'ALL',
    bank: { q: '', dir: 'all', cat: '' },
    bd: 'overview', month: '', cat: '',
  };
}

/** The helper object the screens receive: translation, formatting in the active language, the escape. */
export function makeHelpers(getCurrency) {
  const cur = () => getCurrency() || 'EUR';
  return {
    t, has, loc: lang, esc: escHtml, orb,
    cur: meta => (meta && meta.currency) || 'EUR',
    money: (v, o = {}) => fmtMoney(v, o.currency || cur(), o, lang),
    pct: (r, o = {}) => fmtPct(r, o, lang),
    day: (iso, style) => fmtDay(iso, style, lang),
  };
}

/**
 * `mount(el, { client, gotoSettings })`: draws the page in `el` and returns `{ refresh, destroy }`.
 * `client` = `createClient()` of `client.js`; `gotoSettings()` opens Impostazioni (the «link it» state).
 */
export function mount(el, { client, gotoSettings = () => {}, status = null, setContext = () => {} }) {
  const st = createState();
  st.caps = (status && status.capabilities) || {};
  let currency = 'EUR';
  let seq = 0;
  let abort = null;
  let data = {};
  let timer = 0;
  let drillSeq = 0;
  const h = makeHelpers(() => currency);

  // the Data tab's flow (SPEC §919): its writes wait for a phone approval, so it keeps its own small state
  const dataTab = createDataTab({
    client, st, h, paint: html => paint(html),
    navigate: url => { try { location.assign(url); } catch { /* the link stays on the screen */ } },
    where: {
      get search() { return typeof location !== 'undefined' ? location.search : ''; },
      get hash() { return typeof location !== 'undefined' ? location.hash : ''; },
      clear: () => { try { history.replaceState(null, '', location.pathname); } catch { /* cosmetic */ } },
    },
  });

  // the household's shared expenses (SPEC §920): under the household totals, only when the server answered them
  const todayIso = () => { const n = new Date(); return `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, '0')}-${String(n.getDate()).padStart(2, '0')}`; };
  const split = createSplit({ client, st, h, setData: d => { data.split = d; }, repaint: () => paintHousehold() });
  const assetsTab = createAssetsTab({ client, st, h, get: (n, p) => get(n, p), reload: () => load() });
  const entitiesTab = createEntitiesTab({ client, st, h, get: (n, p) => get(n, p), reload: () => load() });     // SPEC 926: participations and companies, behind `capabilities.entities`
  function paintHousehold() {
    if (st.view !== 'household' || !data.household) return;
    paint(renderHousehold(data.household, st, h) + renderHouseholdAssets(data.hhAssets && data.hhAssets.assets, h) + (data.split ? renderSplit(data.split, st, h, todayIso()) : ''));
  }

  el.innerHTML = '<section class="fx" aria-label="' + escHtml(t('finance.region')) + '"><div class="fx-body" id="fx-body"></div></section>';
  const body = el.querySelector('#fx-body');

  const get = (name, params) => {
    if (abort) abort.abort();
    abort = new AbortController();
    return client.get(name, params, { signal: abort.signal });
  };

  function shellData() { return data.overview || data.accounts || data.status || null; }

  /** Tell the advisor (the dock) which screen the person is looking at, so «explain this» needs no context typed in. */
  function announce() {
    const where = st.view === 'budget' && st.month ? `${t('finance.nav.budget')} ${st.month}` : t(`finance.nav.${st.view}`);
    try { setContext(`${t('finance.region')} · ${where}`); } catch { /* the dock is optional */ }
  }

  function paint(inner, { keep = '' } = {}) {
    announce();
    const hadFocus = keep || focusKey();
    const d = shellData();
    body.innerHTML = renderShell(st, d, h) + inner;
    restoreFocus(hadFocus);
  }

  function focusKey() {
    const a = document.activeElement;
    if (!a || !body.contains(a) || !a.dataset) return '';
    const k = Object.keys(a.dataset).find(x => x.startsWith('fx'));
    return k ? `[data-${k.replace(/[A-Z]/g, c => '-' + c.toLowerCase())}="${CSS.escape(a.dataset[k])}"]` : (a.id ? '#' + a.id : '');
  }
  function restoreFocus(sel) {
    if (!sel) return;
    const n = body.querySelector(sel);
    if (n && typeof n.focus === 'function') n.focus({ preventScroll: true });
  }

  function failure(e) {
    if (e && e.name === 'AbortError') return;
    paint(renderState(classifyError(e), h, e && e.message && classifyError(e) === 'error' ? e.message : ''));
  }

  async function load() {
    const mine = ++seq;
    body.innerHTML = renderShell(st, shellData(), h) + spinner();
    try {
      if (st.detail && st.detail.kind === 'investment') {
        data.investment = await get(`accounts/${st.detail.id}/investment`, { period: st.invPeriod });
        if (mine !== seq) return;
        currency = data.investment.meta.currency;
        paint(renderInvestment(data.investment, st, h));
      } else if (st.detail && st.detail.kind === 'bank') {
        data.bank = await get(`accounts/${st.detail.id}/bank`, { q: st.bank.q, category: st.bank.cat, direction: st.bank.dir });
        if (mine !== seq) return;
        currency = data.bank.meta.currency;
        paint(renderBank(data.bank, st, h));
      } else if (st.view === 'budget') {
        await loadBudget(mine);
      } else if (st.view === 'data') {
        announce();
        body.innerHTML = renderShell(st, shellData(), h);
        await dataTab.load();
      } else if (st.view === 'assets') {
        data.assets = await get('assets');
        if (mine !== seq) return;
        currency = data.assets.meta.currency;
        try { data.liabilities = await get('liabilities'); } catch (e) { if (e && e.name === 'AbortError') throw e; data.liabilities = null; }
        if (mine !== seq) return;
        if (assetsRich(data.assets)) {                      // SPEC 922: the ERI store answers (valuations, debt, links): the rich screens
          if (st.as && st.as.open) {
            data.asset = await assetsTab.loadExtra(st.as.open);
            if (data.asset.asset.stake) Object.assign(data.asset, await entitiesTab.loadStake(data.asset.asset, todayIso()));      // SPEC 926: the returns and the loans of a stake
            if (mine !== seq) return;
            paint(renderAssetDetail(data.asset, st, h) + renderStakeBlocks(data.asset, st, h));
          } else if (hasEntities(data.assets) && st.en && st.en.open) {
            data.entity = await entitiesTab.loadEntity(st.en.open);
            if (mine !== seq) return;
            paint(renderEntity(data.entity.detail, st, h));
          } else {
            data.entities = hasEntities(data.assets) ? await entitiesTab.loadEntities() : null;
            if (mine !== seq) return;
            paint(renderAssetList(data, st, h) + renderEntities(data.entities, st, h));
          }
        } else paint(renderAssets(data.assets, data.liabilities, st, h));
      } else if (st.view === 'household') {
        data.household = await get('household');
        if (mine !== seq) return;
        currency = data.household.meta.currency;
        data.hhAssets = null;                                // SPEC 922.3: the co-owned assets, a read of their own (the §917 body is untouched)
        if (st.caps && st.caps.assets === true) { try { data.hhAssets = await get('assets/household'); } catch (e) { if (e && e.name === 'AbortError') throw e; } }
        try { data.split = await get('household/split'); } catch (e) { if (e && e.name === 'AbortError') throw e; data.split = null; }
        if (mine !== seq) return;
        paintHousehold();
      } else if (st.view === 'portfolio') {
        const [accounts, allocation, overview] = [await get('accounts'), await get('allocation', { dimension: st.dim }), data.overview || await get('overview', { period: st.period })];
        if (mine !== seq) return;
        data.accounts = accounts; data.allocation = allocation; data.overview = overview;
        currency = accounts.meta.currency;
        paint(renderPortfolio({ accounts, allocation, net_worth: overview.net_worth }, st, h));
      } else {
        data.overview = await get('overview', { period: st.period });
        if (mine !== seq) return;
        currency = data.overview.meta.currency;
        paint(renderToday(data.overview, st, h));
      }
    } catch (e) { if (mine === seq) failure(e); }
  }

  /** The Budget: the month's numbers first (the server says which month is «current»), then what the chosen view needs. */
  async function loadBudget(mine) {
    if (st.bd === 'recurring') {
      data.recurring = await get('recurring');
      if (mine !== seq) return;
      currency = data.recurring.meta.currency;
      paint(renderBudget({ recurring: data.recurring }, st, h));
      return;
    }
    if (planViews(st.caps).includes(st.bd)) { await loadPlan(mine); return; }
    const budget = await get('budget', { month: st.month });
    if (mine !== seq) return;
    st.month = budget.month; currency = budget.meta.currency; data.budget = budget;
    const range = monthRange(budget.month);
    if (st.bd === 'overview') {
      data.cashflow = await get('cashflow', { dal: monthRange(shiftMonth(budget.month, -5)).dal, al: range.al });
    } else if (st.bd === 'flows') {
      data.sankey = await get('sankey', { dal: range.dal, al: range.al });
    }
    if (mine !== seq) return;
    paint(renderBudget({ budget, cashflow: data.cashflow, sankey: data.sankey, drill: data.drill }, st, h));
    if (st.bd === 'categories' && st.cat) loadDrill();
  }

  const paintPlan = () => paint(renderBudget({ budget: data.budget, plan: data.plan }, st, h));
  const sectionError = e => { if (e && e.name === 'AbortError') throw e; return { __error: classifyError(e) }; };

  /** The plan's views (SPEC 943, behind their capabilities). Each section reads on its own and fails on its own: one broken chart never blanks the screen. */
  async function loadPlan(mine) {
    const plan = data.plan || (data.plan = {});
    if (MONTH_VIEWS.has(st.bd)) {
      const budget = await get('budget', { month: st.month });
      if (mine !== seq) return;
      st.month = budget.month; currency = budget.meta.currency; data.budget = budget;
    }
    const read = async (key, name, params) => {
      plan[key] = undefined;
      try { plan[key] = await get(name, params); } catch (e) { plan[key] = sectionError(e); }
      if (mine === seq) paintPlan();
    };
    if (st.bd === 'limits') {
      // CF8: the Allocation is the one editor of the CURRENT month's amounts; where its read answers 404 (flags off) or the month is another one, the amounts stay editable here
      st.allocReadonly = false;
      if (st.caps && st.caps.cashflow === true) try { const a = await get('cashflow/allocation', {}); st.allocReadonly = !!(a && a.current === true && a.month === st.month); } catch (e) { if (e && e.name === 'AbortError') throw e; }
      if (mine !== seq) return;
      await read('envelopes', 'envelopes', { month: st.month });
    }
    else if (st.bd === 'month') { st.day = ''; plan.daily = undefined; plan.waterfall = undefined; paintPlan(); await read('daily', 'daily-spend', { month: st.month }); if (mine === seq) await read('waterfall', 'waterfall', { month: st.month }); }
    else if (st.bd === 'transfers') await read('transfers', 'transfers', {});
    else if (st.bd === 'subscriptions') await read('subs', 'subscriptions', {});
    else paintPlan();
  }

  let dayToken = 0;
  /** The movements behind one heatmap cell: its own request, its own loading and error state; an older answer never lands on a newer day. */
  async function readDay(day) {
    const mine = ++dayToken, plan = data.plan || (data.plan = {});
    plan.dayMov = undefined; paintPlan();
    try { plan.dayMov = await get('daily-spend/day', { day }); } catch (e) { if (e && e.name === 'AbortError') return; plan.dayMov = sectionError(e); }
    if (mine === dayToken && st.day === day) paintPlan();
  }

  /** The person's own auto-link switch (SPEC 943.5.7): ERI links the sure pairs by itself, each one listed with one-tap undo. */
  async function setAutoLink(on) {
    ++seq;
    try { await client.put('plan/setting', { transfers_auto: on }); st.planMsg = { text: '' }; } catch (e) { st.planMsg = { error: true, text: e && e.status === 403 ? t('finance.plan.needs_card') : '' }; }
    load();
  }

  /** «Can I afford it?»: arithmetic with its basis, read only. */
  async function askAfford(amount, date) {
    const clean = String(amount || '').trim().replace(',', '.');
    st.afAmount = clean; st.afDate = date || '';
    const plan = data.plan || (data.plan = {});
    if (!/^\d{1,9}(\.\d{1,2})?$/.test(clean) || Number(clean) <= 0) { plan.afford = { __error: 'error' }; paintPlan(); return; }
    const mine = ++seq;
    st.afBusy = true; paintPlan();
    try { plan.afford = await get('affordability', { amount: clean, date: st.afDate }); } catch (e) { if (e && e.name === 'AbortError') { st.afBusy = false; return; } plan.afford = sectionError(e); }
    if (mine !== seq) return;
    st.afBusy = false; paintPlan();
  }

  /** A direct edit of the person's own plan data from their own screen (SPEC 943.11): prepare freezes a revision, write applies it; audited and undoable by the domain. */
  async function planWrite(operation, args) {
    ++seq;
    try {
      const prep = await client.post('plan/prepare', { operation, args });
      await client.post('plan/write', { operation, args: { ...args, rev: prep && prep.rev } });
      st.planMsg = { text: '' };
    } catch (e) {
      st.planMsg = { error: true, text: e && e.status === 403 ? t('finance.plan.needs_card') : e && e.status === 409 ? t('finance.plan.stale') : '' };
    }
    load();
  }

  /** The movements of a category: read from each bank account of the person (the contract's bank read takes a category and a range). */
  async function loadDrill() {
    const cat = st.cat, month = st.month, token = ++drillSeq;
    data.drill = null;
    try {
      const accounts = data.accounts || (data.accounts = await client.get('accounts', {}, {}));
      const range = monthRange(month);
      const banks = (accounts.accounts || []).filter(a => a.kind === 'bank' && a.active !== false).slice(0, 8);
      const lists = await Promise.all(banks.map(a => client.get(`accounts/${a.id}/bank`, { category: cat, dal: range.dal, al: range.al, direction: 'out' }, {})));
      if (token !== drillSeq || st.cat !== cat || st.month !== month) return;
      data.drill = lists.flatMap(l => l.days.flatMap(g => g.items)).sort((x, y) => (x.date < y.date ? 1 : x.date > y.date ? -1 : 0));
    } catch (e) {
      if (token !== drillSeq) return;
      data.drill = [];
    }
    paint(renderBudget({ budget: data.budget, drill: data.drill }, st, h));
  }

  /** The person's own sharing switch (SPEC §911): the server answers with the new household, which is what is drawn. */
  async function setSharing(include) {
    const mine = ++seq;
    try {
      data.household = await client.put('household/consent', { include });
      if (mine !== seq) return;
      paintHousehold();
    } catch (e) { if (mine === seq) failure(e); }
  }

  /** Redraw from what is already loaded (a switch that needs no new request). */
  function redraw() {
    if (st.detail && st.detail.kind === 'investment' && data.investment) paint(renderInvestment(data.investment, st, h));
    else if (st.view === 'today' && data.overview) paint(renderToday(data.overview, st, h));
    else load();
  }

  async function reloadBankList() {
    const mine = ++seq;
    try {
      data.bank = await get(`accounts/${st.detail.id}/bank`, { q: st.bank.q, category: st.bank.cat, direction: st.bank.dir });
      if (mine !== seq) return;
      const list = body.querySelector('#fx-txlist');
      if (list) list.innerHTML = renderBankList(data.bank, h);
      else paint(renderBank(data.bank, st, h));
    } catch (e) { if (mine === seq) failure(e); }
  }

  function ask(text) { import('../dock.js').then(m => (text ? m.askDock(text) : m.toggleDock(true))); }

  el.addEventListener('click', e => {
    const q = sel => e.target.closest(sel);
    let n;
    if (assetsTab.handle(e)) { /* SPEC 922: an action of the Assets tab */ }
    else if (entitiesTab.handle(e)) { /* SPEC 926: an action of the participations card */ }
    else if ((n = q('[data-fx-view]'))) { st.view = n.dataset.fxView; st.detail = null; load(); }
    else if ((n = q('[data-fx-period]'))) { st.period = n.dataset.fxPeriod; load(); }
    else if ((n = q('[data-fx-nw]'))) { st.nw = n.dataset.fxNw; redraw(); }
    else if ((n = q('[data-fx-dim]'))) { st.dim = n.dataset.fxDim; load(); }
    else if ((n = q('[data-fx-open]'))) { st.detail = { kind: n.dataset.fxOpen, id: n.dataset.fxId }; st.invTab = 'positions'; st.bank = { q: '', dir: 'all', cat: '' }; load(); }
    else if (q('[data-fx-back]')) { st.detail = null; load(); }
    else if ((n = q('[data-fx-inv]'))) { st.invTab = n.dataset.fxInv; redraw(); }
    else if ((n = q('[data-fx-invperiod]'))) { st.invPeriod = n.dataset.fxInvperiod; load(); }
    else if ((n = q('[data-fx-dir]'))) { st.bank.dir = n.dataset.fxDir; load(); }
    else if ((n = q('[data-fx-bd]'))) { st.bd = n.dataset.fxBd; st.cat = ''; st.planMsg = null; st.afBusy = false; load(); }
    else if ((n = q('[data-fx-month]'))) { st.month = shiftMonth(st.month, n.dataset.fxMonth === 'next' ? 1 : -1) || st.month; st.cat = ''; load(); }
    else if ((n = q('[data-fx-cat]'))) {
      st.cat = st.cat === n.dataset.fxCat ? '' : n.dataset.fxCat; data.drill = null;
      if (st.cat) { paint(renderBudget({ budget: data.budget, drill: null }, st, h)); loadDrill(); } else { drillSeq++; paint(renderBudget({ budget: data.budget }, st, h)); }
    }
    else if ((n = q('[data-fx-day]'))) { st.day = st.day === n.dataset.fxDay ? '' : n.dataset.fxDay; if (st.day) readDay(st.day); else { dayToken++; paintPlan(); } }
    else if ((n = q('[data-fx-autolink]'))) setAutoLink(n.dataset.fxAutolink === 'on');
    else if ((n = q('[data-fx-plan]'))) {
      const op = n.dataset.fxPlan, d = n.dataset;
      if (op === 'transfer_link' || op === 'transfer_reject') planWrite(op, { out_tx: d.fxOut, in_tx: d.fxIn });
      else if (op === 'transfer_unlink') planWrite(op, { link_id: Number(d.fxLink) });
      else if (op === 'transfer_rule_set') planWrite(op, { delete: true, rule_id: Number(d.fxRule) });
      else if (op === 'limit_set') {
        const inp = document.getElementById('fx-lim-' + d.fxEnvid), v = String((inp && inp.value) || '').trim().replace(',', '.');
        if (!/^\d{1,9}(\.\d{1,2})?$/.test(v) || Number(v) <= 0) { st.planMsg = { error: true, text: t('finance.plan.edit.bad') }; paintPlan(); }
        else planWrite(op, { id: d.fxEnvid, target: Number(v) });
      }
      else if (op === 'limits_apply_suggested') planWrite(op, { items: [{ category: d.fxSugcat, target: Number(d.fxSugtarget) }] });
    }
    else if (q('[data-fx-stmt-send]')) dataTab.sendStatement(document.getElementById('fx-stmt-acc') && document.getElementById('fx-stmt-acc').value);
    else if (q('[data-fx-acct-add]')) dataTab.addAccount();
    else if (q('[data-fx-banks-find]')) dataTab.findBanks();
    else if ((n = q('[data-fx-bank-pick]'))) dataTab.pickBank(n.dataset.fxBankPick);
    else if (q('[data-fx-link-finish]')) dataTab.finishLink();
    else if (q('[data-fx-conn-sync-all]')) dataTab.syncNow('');
    else if ((n = q('[data-fx-conn-sync]'))) { if (!n.disabled) dataTab.syncNow(n.dataset.fxConnSync); }
    else if ((n = q('[data-fx-conn-renew]'))) dataTab.renew(n.dataset.fxConnRenew);
    else if ((n = q('[data-fx-conn-remove]'))) dataTab.remove(n.dataset.fxConnRemove);
    else if (q('[data-fx-data-cancel]')) dataTab.cancel();
    else if (q('[data-fx-split-add]')) split.add();
    else if ((n = q('[data-fx-split-del]'))) split.remove(n.dataset.fxSplitDel);
    else if ((n = q('[data-fx-split-settle]'))) { if (!n.disabled) split.settle(n.dataset.fxSplitSettle); }
    else if ((n = q('[data-fx-split-reopen]'))) split.reopen(n.dataset.fxSplitReopen);
    else if ((n = q('[data-fx-split-agree]'))) split.agree(n.dataset.fxSplitAgree);
    else if ((n = q('[data-fx-split-income]'))) split.income(n.dataset.fxSplitIncome);
    else if (q('[data-fx-split-save]')) split.propose();
    else if ((n = q('[data-fx-share]'))) setSharing(n.dataset.fxShare === 'on');
    else if ((n = q('[data-ask]'))) ask(n.dataset.ask);
    else if (q('[data-ask-open]')) ask('');
    else if (q('[data-fx-retry]')) load();
    else if (q('[data-fx-settings]')) gotoSettings();
  });
  el.addEventListener('submit', e => {
    if (!e.target.matches || !e.target.matches('[data-fx-af-form]')) return;
    e.preventDefault();
    const v = id => { const n = document.getElementById(id); return n ? n.value : ''; };
    askAfford(v('fx-af-amount'), v('fx-af-date'));
  });
  el.addEventListener('change', e => {
    if (e.target.id === 'fx-cat') { st.bank.cat = e.target.value; load(); }
  });
  el.addEventListener('input', e => {
    if (e.target.id !== 'fx-q') return;
    st.bank.q = e.target.value;
    clearTimeout(timer);
    timer = setTimeout(reloadBankList, 250);
  });

  load();
  return {
    refresh: () => load(),
    destroy: () => { dataTab.destroy(); seq++; clearTimeout(timer); if (abort) abort.abort(); el.innerHTML = ''; },
  };
}
