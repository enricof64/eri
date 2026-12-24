// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { demoGet, demoPost, demoPut } from '../js/finance/demo.js';
import { flows } from '../js/finance-app/view-budget.js';
import { loadCash, cashHtml, cashAfter, forecastCardHtml, DAYS } from '../js/finance-app/view-cash.js';
import { bandChart, bandLegendHtml, yearBars } from '../js/finance-app/chart-cash.js';
import { forecastModel, tableRows, reservesModel, reviewModel, yearModel, alertsModel, isHHMM } from '../js/finance-app/cash-model.js';
import { makeApp } from './_finance-app-h.mjs';

const clone = x => JSON.parse(JSON.stringify(x));
const mk = (over = {}, calls = []) => ({
  get: async (name, params) => { calls.push(['get', name, params]); if (over[name]) return over[name](params); return clone(demoGet(name, params)); },
  post: async (name, body) => { calls.push(['post', name, body]); return clone(demoPost(name, body)); },
  put: async (name, body) => { calls.push(['put', name, body]); return clone(demoPut(name, body)); },
});
const rej = (kind, status = 404) => async () => { throw Object.assign(new Error(kind), { kind, status }); };
const ctxFor = (lang, hidden = false, extra = {}) => ({ h: makeApp(lang, { hidden }), width: 1000, ...extra });
const loadCtx = (client) => ({ client, prefs: { hidden: false, person: 'me', range: '1Y' }, route: { name: 'flows', id: 'cash' }, caps: { cashflow: true }, signal: undefined });
const text = html => html.replace(/<[^>]+>/g, ' ');

test('the forecast model is the personal pool in cents with the lowest day, the bands flag and the calendar', () => {
  const m = forecastModel(demoGet('cashflow/forecast', { days: 60 }));
  assert.equal(m.rows.length, 61);
  assert.ok(m.rows.every(r => r.low <= r.mid && r.mid <= r.high));
  const min = m.rows.reduce((a, r) => (r.mid < a.mid ? r : a));
  assert.equal(m.lowest.date, min.date); assert.equal(m.lowest.mid, min.mid);
  assert.equal(m.bands, true);
  assert.ok(m.weeks.length > 3 && m.weeks[0].items.length);
  const flat = forecastModel({ ...demoGet('cashflow/forecast'), bands: false, assumptions: { paths: 0 } });
  assert.equal(flat.bands, false);
  assert.deepEqual(forecastModel({ pools: [{ id: 'personal', series: [] }] }), { asOf: '', empty: true });
  assert.equal(forecastModel(null), null);
});

test('the table keeps every 7th day, the ends and ALWAYS the lowest day', () => {
  const m = forecastModel(demoGet('cashflow/forecast', { days: 60 }));
  const rows = tableRows(m, 7);
  assert.ok(rows.length < m.rows.length && rows.length >= 9);
  assert.ok(rows.some(r => r.date === m.lowest.date));
  assert.equal(rows[0].date, m.rows[0].date); assert.equal(rows[rows.length - 1].date, m.rows[m.rows.length - 1].date);
});

test('bandChart: a band, the median line, the lowest-day ring WITH its label, an axis in euros, and the crosshair hooks', () => {
  const pts = Array.from({ length: 30 }, (_, i) => ({ date: `2027-01-${String(i + 1).padStart(2, '0')}`, low: 900 - i * 10 - 80, mid: 900 - i * 10, high: 900 - i * 10 + 80 }));
  const { html, geom } = bandChart(pts, { label: 'Cash', fmtY: v => `${Math.round(v)} €`, fmtX: d => d, lowest: { date: '2027-01-30', label: 'lowest day' }, width: 600 });
  assert.match(html, /role="img" aria-label="Cash"/);
  assert.match(html, /class="fa-band"/); assert.match(html, /class="fa-line"/); assert.match(html, /class="fa-low"/);
  assert.match(html, />lowest day</);
  assert.match(html, /class="fa-cross"/); assert.match(html, /fa-dot-hover/);
  assert.match(html, /class="fa-axis"[^>]*>\d+ €/);
  assert.equal(geom.xs.length, 30); assert.equal(geom.lowestIndex, 29);
  assert.ok(!/stroke="#|fill="#|rgb\(/.test(html), 'no colour literal: classes only');
  const hid = bandChart(pts, { fmtY: () => '', lowest: null }).html;
  assert.equal((hid.match(/class="fa-axis"/g) || []).length, 3, 'amounts hidden: only the three date labels remain');
  assert.equal(bandChart(pts.slice(0, 1)).html, '');
  const neg = bandChart(pts.map(p => ({ ...p, low: p.low - 1200, mid: p.mid - 1000, high: p.high - 900 }))).html;
  assert.match(neg, /class="fa-zero"/);
  assert.match(bandLegendHtml({ median: 'median', band: 'range', lowest: 'lowest day' }), /fa-sw-ring/);
  assert.equal(yearBars([{ label: 'Jan', value: 0 }, { label: 'Feb', value: 0 }]), '');
});

test('the Cassa e anno tab renders the six cards from the demo data in both languages, with table alternatives and a legend', async () => {
  const data = { tab: 'cash', ...(await loadCash(loadCtx(mk()))) };
  assert.equal(data.off, false); assert.equal(data.days, 60); assert.equal(data.asOf, '2026-12-11');
  for (const lang of ['en', 'it']) {
    const html = flows.render(data, ctxFor(lang));
    for (const id of ['fa-cash-fc', 'fa-cash-occ', 'fa-cash-rev', 'fa-cash-res', 'fa-cash-year', 'fa-cash-alert']) assert.match(html, new RegExp(`id="${id}"`), `${lang} ${id}`);
    assert.match(html, /class="fa-band"/); assert.match(html, /fa-low-t/); assert.match(html, /fa-legend/);
    assert.ok((html.match(/<details class="fa-tbl">/g) || []).length >= 3, 'forecast, calendar and year have a text alternative');
    assert.match(html, /aria-current="page"[^>]*>(Cash and year|Cassa e anno)</);
    assert.match(html, /id="fa-cash-msg"[^>]*role="status"/);
    assert.ok(!/undefined|NaN|\[object/.test(html), lang);
  }
  const en = text(flows.render(data, ctxFor('en')));
  assert.match(en, /Lowest day:/); assert.match(en, /Mark as paid/); assert.match(en, /Car insurance/); assert.match(en, /Vehicle tax/);
  assert.match(en, /not a promise/);
});

test('every occurrence state and every action has a word; the late one is flagged with a warning chip, not colour alone', async () => {
  const data = { tab: 'cash', ...(await loadCash(loadCtx(mk()))) };
  const html = flows.render(data, ctxFor('en'));
  assert.match(html, /fa-chip-warn"><span class="ms"[^>]*>warning<\/span>late/);
  assert.match(html, /data-op="mark_paid"[^>]*data-sid="s-power"/);
  assert.match(html, /data-op="confirm"[^>]*data-tx="tx-demo-1"/);
  assert.match(html, /data-op="reject"/);
});

test('hidden amounts: not one figure in the cash tab (text, labels, tooltips alternatives)', async () => {
  const data = { tab: 'cash', ...(await loadCash(loadCtx(mk()))) };
  const html = flows.render(data, ctxFor('en', true));
  const plain = text(html.replace(/aria-label="[^"]*"/g, m => ' ' + m));
  assert.ok(!/\d[\d.,]*\s?€|€\s?\d/.test(plain), 'no money text: ' + (plain.match(/.{12}\d[\d.,]*\s?€.{4}/) || [''])[0]);
  assert.match(html, /••••/);
});

test('a part that is off or fails says so in place; with every part off the tab is the quiet «not turned on» message', async () => {
  const data = { tab: 'cash', ...(await loadCash(loadCtx(mk({ 'cashflow/reserves': rej('disabled'), 'cashflow/forecast': rej('provider', 502) })))) };
  const html = flows.render(data, ctxFor('en'));
  assert.match(html, /id="fa-cash-occ"/); assert.match(html, /not turned on for you yet/); assert.match(html, /could not be loaded/);
  const none = { tab: 'cash', ...(await loadCash(loadCtx(mk({ 'cashflow/forecast': rej('disabled'), 'cashflow/occurrences': rej('disabled'), 'cashflow/reserves': rej('disabled'), 'cashflow/recurring': rej('disabled') })))) };
  assert.equal(none.off, true);
  assert.match(flows.render(none, ctxFor('it')), /non è attivo qui/);
  assert.match(forecastCardHtml(ctxFor('en').h, { ok: { pools: [] } }, 60, ctxFor('en')), /not enough history/);
});

test('reserves, review and year models: euros become cents, accepted items join the year, a reserve is never duplicated', () => {
  const rm = reservesModel(demoGet('cashflow/reserves'));
  assert.equal(rm.rows.find(r => r.sid === 'a-insur').planned, 66000);
  assert.equal(rm.rows.find(r => r.sid === 'a-tax').status, 'ahead');
  assert.equal(rm.totals.cap, 12000);
  const rv = reviewModel(demoGet('cashflow/recurring'), rm);
  assert.deepEqual(rv.waiting.map(c => c.sid), ['a-dental']);
  assert.deepEqual(rv.accepted.map(c => c.sid).sort(), ['a-insur', 'a-tax', 'i-garage']);
  assert.ok(rv.accepted.every(c => c.hasReserve), 'a reserve exists only for an accepted item');
  assert.ok(rv.waiting.every(c => !c.accepted));
  const y = yearModel(rm, rv, '2026-12-11');
  assert.equal(y.months.length, 12); assert.equal(y.months[0].key, '2026-12'); assert.equal(y.months[11].key, '2027-11');
  assert.equal(y.items.filter(i => i.label === 'Car insurance').length, 1);
  assert.equal(y.total, y.months.reduce((a, m) => a + m.value, 0));
  assert.equal(yearModel(rm, rv, ''), null);
});

test('alerts: the setting becomes a switch and two HH:MM times; anything else falls back to the defaults', () => {
  assert.deepEqual(alertsModel({ notify_trend: true, quiet_from: '22:30', quiet_to: '06:45' }), { on: true, from: '22:30', to: '06:45' });
  assert.deepEqual(alertsModel({ quiet_from: '25:00', quiet_to: 'x' }), { on: false, from: '21:00', to: '07:00' });
  assert.equal(alertsModel(null), null);
  assert.ok(isHHMM('00:00') && isHHMM('23:59') && !isHHMM('24:00') && !isHHMM('7:00'));
});

/* a tiny fake of the DOM the wiring needs: the controls are found by selector, a click calls the handlers */
function fakeEl(controls) {
  const mkBtn = d => ({ dataset: d, handlers: [], disabled: false, addEventListener(t, f) { this.handlers.push(f); } });
  const byAct = {};
  const all = [];
  for (const [sel, dataset] of controls) { const b = mkBtn(dataset); (byAct[sel] ||= []).push(b); all.push(b); }
  return { all, byAct, querySelector: () => null, querySelectorAll(sel) { return sel.split(',').flatMap(s => byAct[s.trim()] || []); } };
}

test('an action: prepare, write with the frozen revision, read the tab again, say the result in the live line', async () => {
  const calls = [];
  const client = mk({}, calls);
  const data = { tab: 'cash', ...(await loadCash(loadCtx(client))) };
  let rerendered = 0;
  const ctx = { ...loadCtx(client), h: makeApp('en').h || makeApp('en'), main: { querySelector: () => null }, rerender: () => { rerendered++; }, width: 900 };
  const el = fakeEl([['[data-cash-act="occ"]', { sid: 's-power', due: '2026-12-18', op: 'mark_paid' }]]);
  cashAfter(el, data, ctx);
  calls.length = 0;
  await el.all[0].handlers[0]();
  assert.deepEqual(calls.filter(c => c[0] === 'post').map(c => c[1]), ['plan/prepare', 'plan/write']);
  assert.deepEqual(calls.find(c => c[1] === 'plan/prepare')[2], { operation: 'occurrence_set', args: { sid: 's-power', due: '2026-12-18', action: 'mark_paid' } });
  assert.equal(calls.find(c => c[1] === 'plan/write')[2].args.rev, 'demo-rev');
  assert.ok(calls.some(c => c[0] === 'get' && c[1] === 'cashflow/occurrences'), 'the tab is read again');
  assert.deepEqual(data.msg, { kind: 'ok', key: 'finance.cash.msg.done' });
  assert.equal(rerendered, 1);
  assert.equal(data.occurrences.ok.occurrences.find(o => o.sid === 's-power').state, 'manual_paid');
  const html = flows.render(data, ctxFor('en'));
  assert.match(html, />Done\.</); assert.match(html, /marked as paid/); assert.match(html, /data-op="undo"/);
});

test('a refused action says why in words and leaves the data as read; the horizon buttons read only the forecast', async () => {
  const calls = [];
  const client = { ...mk({}, calls), post: async () => { throw Object.assign(new Error('x'), { status: 403 }); } };
  const data = { tab: 'cash', ...(await loadCash(loadCtx(client))) };
  const ctx = { ...loadCtx(client), h: makeApp('en'), main: { querySelector: () => null }, rerender: () => {}, width: 900 };
  const el = fakeEl([['[data-cash-act="rec"]', { sid: 'a-dental', op: 'accept' }], ['[data-days]', { days: '90' }]]);
  cashAfter(el, data, ctx);
  await el.all[0].handlers[0]();
  assert.equal(data.msg.key, 'finance.cash.msg.fail.cards');
  assert.match(flows.render(data, ctxFor('it')), /ogni modifica dal telefono/);
  calls.length = 0;
  await el.all[1].handlers[0]();
  assert.deepEqual(calls, [['get', 'cashflow/forecast', { days: 90 }]]);
  assert.equal(data.days, 90);
  assert.deepEqual(DAYS, [30, 60, 90]);
});
