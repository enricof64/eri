// SPDX-License-Identifier: MPL-2.0
// ERI Mail new web client, search: operator parsing and writing, matching, highlighting, the page builders, the demo search and
// saved searches, and the privacy rule (search text never reaches the URL or the storage).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { makeH } from './_mail-app-h.mjs';
import { parse, serialize, setOp, removeOp, highlightTerms, matches, validDate, OPERATORS } from '../js/mail-app/query.js';
import { highlightHtml, searchPageHtml, filterChipsHtml, savedHtml, resultRowHtml } from '../js/mail-app/search.js';
import { createSource } from '../js/mail-app/source.js';
import { parseRoute, routeHref } from '../js/mail-app/router.js';
import { ACCOUNTS } from '../js/mail-app/fixtures.js';

const NOW = new Date('2026-12-23T12:00:00Z');

test('parse: operators, negation, quotes, dates and values validated, the rest are words', () => {
  const p = parse('from:bob -from:newsletter has:attachment is:UNREAD subject:"quarterly plan" after:2026-12-01 before:nope budget "big plan" in:Sent');
  assert.deepEqual(p.ops.map(o => [o.key, o.value, o.neg]), [['from', 'bob', false], ['from', 'newsletter', true], ['has', 'attachment', false], ['is', 'unread', false], ['subject', 'quarterly plan', false], ['after', '2026-12-01', false], ['in', 'sent', false]]);
  assert.deepEqual(p.terms, ['budget', 'big plan']);
  assert.deepEqual(p.errors, [{ key: 'before', value: 'nope', why: 'date' }]);
  assert.deepEqual(parse('has:photo is:weird').errors.map(e => e.key), ['has', 'is']);
  assert.deepEqual(parse('foo:bar from:').terms, ['foo:bar', 'from:']);       // unknown operator or empty value: plain words
  assert.equal(validDate('2026-02-30') || validDate('2026-13-01'), false); assert.equal(validDate('2026-12-23'), true);
  assert.equal(OPERATORS.length, 9);
});

test('serialize and the chip helpers round-trip the text', () => {
  const t = 'from:bob has:attachment "big plan" budget';
  assert.equal(serialize(parse(t)), t);
  assert.equal(setOp('budget', 'from', 'bob smith'), 'from:"bob smith" budget');
  assert.equal(setOp('from:bob budget', 'from', 'ann'), 'from:ann budget');
  assert.equal(setOp('is:unread', 'is', 'starred', { repeat: true }), 'is:unread is:starred');
  assert.equal(setOp('from:bob budget', 'from', ''), 'budget');
  assert.equal(removeOp('is:unread is:starred x', 'is', 'unread'), 'is:starred x');
  assert.equal(removeOp('from:a from:b', 'from'), '');
  assert.deepEqual(highlightTerms(parse('from:bob after:2026-01-01 -subject:x "big plan"')), ['big plan', 'bob']);
});

test('matches: words, operators, negation, dates, flags', () => {
  const row = { from: { name: 'Bob Marlow', addr: 'bob@studio.example' }, subject: 'Quarterly plan', snippet: 'timeline in section 3', date: '2026-12-20T10:00:00Z', flags: [], has_att: true };
  const m = q => matches(row, parse(q));
  assert.ok(m('plan') && m('from:bob') && m('subject:quarterly') && m('has:attachment is:unread') && m('after:2026-12-01') && m('before:2026-12-21'));
  assert.ok(!m('from:carla') && !m('-from:bob') && !m('before:2026-12-01') && !m('is:starred') && !m('nothing'));
  assert.ok(m('-from:carla plan'));
});

test('highlight: terms are marked, everything else escaped first', () => {
  assert.equal(highlightHtml('The Big <b>plan</b>', ['big', 'plan']), 'The <mark>Big</mark> &lt;b&gt;<mark>plan</mark>&lt;/b&gt;');
  assert.equal(highlightHtml('a.b', ['.']), 'a<mark>.</mark>b');           // regex metacharacters are literal
  assert.equal(highlightHtml('<img onerror=1>', []), '&lt;img onerror=1&gt;');
});

test('page builders on the real catalogs (en, it): states, chips, saved searches, ask slot, hide', async () => {
  const src = createSource({ demo: true });
  const { rows, ms } = await src.search('has:attachment', {});
  assert.ok(rows.length >= 4 && rows.every(r => r.has_att) && ms >= 1);
  for (const lang of ['en', 'it']) {
    const h = makeH(lang);
    const st = { text: 'has:attachment', rows, searched: true, loading: false, error: false, ms, scope: '', saved: [{ id: 's0', name: 'My <b>search</b>', text: 'x' }], errors: [], accounts: ACCOUNTS, caps: { savedSearches: true }, hidden: false, lang, now: NOW, more: false };
    const html = searchPageHtml(h, st);
    assert.ok(html.includes('ma-results') && html.includes('aria-pressed="true"') && html.includes('data-saved-run="s0"') && html.includes('ma-ask'));
    assert.ok(!html.includes('<b>search') && html.includes('&lt;b&gt;search'));
    assert.ok(searchPageHtml(h, { ...st, rows: [] }).includes('ma-msg-empty'));
    assert.ok(searchPageHtml(h, { ...st, searched: false }).includes('ma-pad'));
    assert.ok(searchPageHtml(h, { ...st, loading: true }).includes('aria-busy'));
    assert.ok(searchPageHtml(h, { ...st, error: true }).includes('role="alert"'));
    assert.ok(searchPageHtml(h, { ...st, errors: [{ key: 'before', value: 'x' }] }).includes('before:x'));
    const off = savedHtml(h, [], { canSave: false, hasText: true, hidden: false });
    assert.ok(off.includes('aria-disabled="true"') && off.includes('Nothing is stored') === (lang === 'en'));
    const masked = searchPageHtml(h, { ...st, hidden: true });
    for (const w of ['Bob Marlow', 'Quarterly', 'Northwind']) assert.ok(!masked.includes(w), w);
  }
  assert.ok(filterChipsHtml(makeH(), 'from:bob', ACCOUNTS, 'demo-work').includes('value="bob"'));
});

test('demo search: operators, scope, folder, saved searches', async () => {
  const s = createSource({ demo: true });
  assert.ok((await s.search('from:bob', {})).rows.every(r => r.from.addr.startsWith('bob@')));
  assert.ok((await s.search('', {})).rows.length > 10);
  assert.ok((await s.search('invoice', { scope: 'demo-work' })).rows.length === 0);
  assert.equal((await s.search('in:sent', {})).rows.length, 0);
  assert.ok((await s.search('is:starred', {})).rows.every(r => r.starred));
  assert.equal((await s.saved.list()).length, 1);
  const added = await s.saved.save('x', 'from:bob');
  assert.equal((await s.saved.list()).length, 2); await s.saved.remove(added.id); assert.equal((await s.saved.list()).length, 1);
  assert.equal(s.capabilities().savedSearches, true);
});

test('privacy: no search text in the route, the storage or the URL code', () => {
  assert.equal(routeHref('search'), '#/search'); assert.equal(parseRoute('#/search?q=secret&from=x').name, 'search');
  assert.equal(routeHref('search', 'a', 'b'), '#/search');
  for (const f of ['app.js', 'search.js', 'query.js', 'source.js']) {
    const code = readFileSync(new URL(`../js/mail-app/${f}`, import.meta.url), 'utf8').replace(/\/\/.*|\/\*[\s\S]*?\*\//g, '');
    assert.ok(!/localStorage|sessionStorage|history\.(push|replace)State/.test(code.replace(/stores\.(local|session)|win\.(local|session)Storage/g, '')), f);
    assert.ok(!/location\.(search|href)\s*=|hash\s*=\s*[^;]*S\.search/.test(code), f);
  }
});
