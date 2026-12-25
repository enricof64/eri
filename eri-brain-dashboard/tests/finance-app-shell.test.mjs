// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { parseRoute, routeHref, navFor, NAV } from '../js/finance-app/router.js';
import { rank, score, move } from '../js/finance-app/palette.js';
import { loadPrefs, savePref, nextTheme } from '../js/finance-app/prefs.js';
import { makeFmt, MASK, axisLabel } from '../js/finance-app/fmt.js';
import { shellHtml } from '../js/finance-app/shell.js';
import { skeletonHtml, errorHtml, soonHtml, messageHtml } from '../js/finance-app/states.js';
import { makeApp, flatCatalog } from './_finance-app-h.mjs';

const store = (init = {}) => { const m = new Map(Object.entries(init)); return { getItem: k => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), m }; };

test('router: known sections, ids, unknown and hostile hashes fall back to the overview', () => {
  assert.deepEqual(parseRoute('#/accounts/c1'), { name: 'accounts', id: 'c1' });
  assert.deepEqual(parseRoute('#/holdings/ETFG'), { name: 'holdings', id: 'ETFG' });
  assert.deepEqual(parseRoute('#/legacy'), { name: 'legacy', id: '' });
  assert.deepEqual(parseRoute('#/overview/zzz'), { name: 'overview', id: '' });
  assert.equal(parseRoute('').name, 'overview');
  assert.equal(parseRoute('#/nope').name, 'overview');
  assert.equal(parseRoute('#/accounts/<script>').id, '');
  assert.equal(parseRoute('#/accounts/%E0%A4%A').id, '');
  assert.equal(parseRoute('#/accounts/c1?q=secret').id, 'c1');
});

test('router: href round trip; holdings lights up the accounts nav item', () => {
  assert.equal(routeHref('accounts', 'a b'), '#/accounts');          // a space is not a safe id: dropped, never encoded into the URL
  assert.equal(routeHref('accounts', 'c1'), '#/accounts/c1');
  assert.equal(routeHref('bogus'), '#/overview');
  assert.equal(navFor({ name: 'holdings' }), 'accounts');
  assert.equal(navFor({ name: 'legacy' }), 'legacy');
  assert.ok(NAV.every(n => /^[a-z_]+$/.test(n.icon)));
  assert.equal(NAV[NAV.length - 1].id, 'settings');
  assert.ok(NAV.some(n => n.id === 'settings' && n.icon === 'settings'));
});

test('palette: prefix beats substring beats letters in order; accents and case ignored; wrap-around move', () => {
  const items = [{ id: 'a', label: 'Accounts and holdings' }, { id: 'b', label: 'Overview' }, { id: 'c', label: 'Flussi e budget', keywords: 'cash flow' }];
  assert.deepEqual(rank(items, 'ov').map(i => i.id), ['b']);
  assert.deepEqual(rank(items, 'cash').map(i => i.id), ['c']);
  assert.deepEqual(rank(items, '').map(i => i.id), ['a', 'b', 'c']);
  assert.deepEqual(rank(items, 'zzzz'), []);
  assert.ok(score({ label: 'Overview' }, 'OVERVIEW') > score({ label: 'Overview' }, 'ovw'));
  assert.equal(score({ label: 'Più' }, 'piu') > 0, true);
  assert.equal(move(4, 5, 1), 0); assert.equal(move(0, 5, -1), 4); assert.equal(move(0, 0, 1), 0);
});

test('prefs: only the three words are stored; garbage and a throwing storage fall back to defaults', () => {
  const session = store(), local = store();
  savePref({ session, local }, 'hidden', true); savePref({ session, local }, 'person', 'family'); savePref({ session, local }, 'range', '6M');
  assert.deepEqual(loadPrefs({ session, local }), { hidden: true, person: 'family', range: '6M' });
  assert.deepEqual([...session.m.keys(), ...local.m.keys()].sort(), ['eri.fin.hidden', 'eri.fin.person', 'eri.fin.range']);
  savePref({ session, local }, 'range', '999Y');
  assert.equal(loadPrefs({ session, local }).range, '6M');
  const boom = { getItem() { throw new Error('blocked'); }, setItem() { throw new Error('blocked'); } };
  assert.deepEqual(loadPrefs({ session: boom, local: boom }), { hidden: false, person: 'me', range: '1Y' });
  assert.doesNotThrow(() => savePref({ session: boom, local: boom }, 'hidden', true));
  assert.deepEqual(loadPrefs({}), { hidden: false, person: 'me', range: '1Y' });
  assert.deepEqual(['auto', 'light', 'dark'].map(nextTheme), ['light', 'dark', 'auto']);
});

test('fmt: hidden masks every amount and quantity, keeps percentages and dates, a missing number is the dash never zero', () => {
  const on = makeFmt({ loc: 'en', hidden: false }), off = makeFmt({ loc: 'en', hidden: true });
  assert.match(on.money(1234.5), /1,2(34|35)/);
  assert.equal(off.money(1234.5), MASK);
  assert.equal(off.money(-5, { signed: true }), MASK);
  assert.equal(off.qty(66), MASK);
  assert.equal(on.qty(66), '66');
  assert.equal(on.money(null), '—'); assert.equal(off.money(NaN), '—');
  assert.equal(off.pct(0.0536), on.pct(0.0536));
  assert.equal(off.day('2026-12-11'), on.day('2026-12-11'));
  assert.equal(axisLabel(off, 5000), ''); assert.notEqual(axisLabel(on, 5000), '');
});

test('shell: Settings is the last entry of the side nav and the tab bar, current on #/settings', () => {
  for (const [lang, label] of [['en', 'Settings'], ['it', 'Impostazioni']]) {
    const html = shellHtml(makeApp(lang), { name: 'settings', id: '' }, { hidden: false, person: 'me' });
    assert.equal((html.match(/href="#\/settings" aria-current="page"/g) || []).length, 2, 'current in both navs');
    assert.equal((html.match(new RegExp(`<span>${label}</span></a></li></ul>`, 'g')) || []).length, 2, 'last item in both navs');
    assert.doesNotMatch(html, /href="#\/flows" aria-current/);
  }
});

test('shell: nav, toolbar pressed states, palette dialog; every label comes from the catalog in both languages', () => {
  for (const lang of ['en', 'it']) {
    const h = makeApp(lang);
    const html = shellHtml(h, { name: 'accounts', id: '' }, { hidden: true, person: 'family', range: '1Y' }, { themeChoice: 'dark', demo: true });
    assert.equal((html.match(/aria-current="page"/g) || []).length, 2, 'one current item in the side nav and one in the tab bar');
    assert.match(html, /data-person="family" aria-pressed="true"/);
    assert.match(html, /data-person="me" aria-pressed="false"/);
    assert.match(html, /data-act="hide" aria-pressed="true"/);
    assert.match(html, /role="dialog" aria-modal="true"/);
    assert.match(html, /role="note"/);
    assert.ok(!/undefined|\[object/.test(html));
  }
  const html = shellHtml(makeApp('en'), { name: 'overview' }, { hidden: false, person: 'me' });
  assert.ok(!/class="fa-demo"/.test(html));
});

test('states: skeleton is busy-announced; every contract error class has a message and an action; soon has the legacy link', () => {
  const h = makeApp('en');
  assert.match(skeletonHtml(h), /aria-busy="true"/);
  for (const k of ['disabled', 'not_linked', 'no_bank', 'unavailable', 'not_found', 'provider', 'timeout', 'error']) {
    const s = errorHtml(h, k);
    assert.match(s, /<h2>/, k);
    assert.ok(!/undefined/.test(s), k);
  }
  assert.match(errorHtml(h, 'error'), /role="alert"/);
  assert.match(errorHtml(h, 'provider'), /data-act="retry"/);
  assert.match(soonHtml(h, 'goals'), /href="#\/legacy"/);
  assert.match(messageHtml(h, { title: '<b>x</b>' }), /&lt;b&gt;/);
});

test('i18n: the Italian catalog has every finance.app key of the English one', () => {
  const en = Object.keys(flatCatalog('en')).filter(k => k.startsWith('finance.app.'));
  const it = new Set(Object.keys(flatCatalog('it')));
  assert.ok(en.length > 40);
  assert.deepEqual(en.filter(k => !it.has(k)), []);
});

test('palette button on a phone: the label is hidden but the icon (span.ms) stays, so the button is not blank', async () => {
  const { readFileSync } = await import('node:fs');
  const css = readFileSync(new URL('../css/finance-app.css', import.meta.url), 'utf8');
  const mobile = css.slice(css.indexOf('@media (max-width: 860px)'));
  assert.ok(/\.fa-pal-open span:not\(\.ms\)/.test(mobile));
  assert.ok(!/\.fa-pal-open span,/.test(mobile));
});
