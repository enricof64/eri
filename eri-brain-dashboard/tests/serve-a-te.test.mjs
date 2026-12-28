// SPDX-License-Identifier: MPL-2.0
// SPEC §421: «Serve a te». The model (rows, badge, destinations, error classes), the shell entry that appears only
// when the server has the card on, the nginx allowlist entry, and the strings.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import * as M from '../js/tabs/serve-a-te-model.js';
import * as SM from '../js/shell-model.js';

const item = (o = {}) => ({ id: 'ap:1', kind: 'approval', title: 'Send the report', since: 100, severity: 'normal',
  action: { type: 'open', target: 'approvals', id: '1' }, ...o });

test('normalize: the contract JSON, an empty card, and junk', () => {
  const d = M.normalize({ generated_at: 1, count: 2, degraded: ['connectors'], items: [item(), item({ id: 'fr:2', kind: 'failed_run', severity: 'warning' })] });
  assert.equal(d.count, 2); assert.equal(d.items.length, 2); assert.equal(d.more, 0); assert.deepEqual(d.degraded, ['connectors']);
  assert.equal(d.items[1].severity, 'warning');
  const e = M.normalize({ count: 0, items: [], card: null });
  assert.deepEqual(e, { count: 0, items: [], more: 0, degraded: [] });
  for (const junk of [null, undefined, 'x', 7, [], { items: 'no' }]) assert.equal(M.normalize(junk).count, 0, String(junk));
});

test('normalize: the true count survives the cap, rows without id or title are dropped, unknown values are tamed', () => {
  const d = M.normalize({ count: 20, items: [item(), { id: '', title: 'x' }, { id: 'x:1' }, item({ id: 'zz:1', kind: 'future', severity: 'loud', since: 'soon' })] });
  assert.equal(d.count, 20); assert.equal(d.items.length, 2); assert.equal(d.more, 18);
  assert.deepEqual([d.items[1].kind, d.items[1].severity, d.items[1].since], ['other', 'normal', 0]);
  assert.equal(M.normalize({ count: 1, items: [item(), item({ id: 'b:1' })] }).count, 2);   // a count below the rows is never trusted
});

test('the new kinds (crew gate, Code session, bank consent) keep their kind and have their own icon', () => {
  for (const kind of ['crew_gate', 'code_waiting', 'bank_consent']) {
    assert.ok(M.KINDS.includes(kind), kind);
    assert.equal(M.normalize({ count: 1, items: [item({ id: 'x:1', kind })] }).items[0].kind, kind);
    assert.notEqual(M.iconFor(kind), 'notifications', kind);
  }
});

test('badgeCount and iconFor', () => {
  assert.equal(M.badgeCount({ count: 5, items: [item()] }), 5);
  assert.equal(M.badgeCount(undefined), 0);
  for (const k of M.KINDS) assert.match(M.iconFor(k), /^[a-z0-9_]+$/, k);
  assert.equal(M.iconFor('other'), 'notifications');
});

test('destination: one place per target, none for an unknown one', () => {
  assert.deepEqual(M.destination(item({ action: { target: 'conversation', id: 'c1' } })), { tab: 'chat', conversation: 'c1' });
  assert.deepEqual(M.destination(item()), { tab: 'chat' });
  // SPEC §428: an agent's proposal goes straight to the Studio's Proposals tab
  assert.deepEqual(M.destination(item({ action: { target: 'agent_proposals', id: 'p1' } })), { tab: 'chat', studio: 'proposals' });
  assert.deepEqual(M.destination(item({ action: { target: 'connector', id: 's' } })), { tab: 'sistema', section: 'servizi' });
  assert.deepEqual(M.destination(item({ action: { target: 'proactive', id: 'e' } })), { tab: 'sistema', section: 'proattivo' });
  assert.deepEqual(M.destination(item({ action: { target: 'schedule', id: 's1' } })), { tab: 'chat', view: 'auto-schedules' });
  assert.deepEqual(M.destination(item({ action: { target: 'crew_run', id: 'r1' } })), { tab: 'crews' });
  assert.deepEqual(M.destination(item({ action: { target: 'code_session', id: 's1' } })), { tab: 'chat' });
  assert.deepEqual(M.destination(item({ action: { target: 'finance', id: 'b1' } })), { tab: 'finanza' });
  assert.equal(M.destination(item({ action: { target: 'mystery', id: 'x' } })), null);
  assert.equal(M.destination(null), null);
});

test('classifyError: off and refused are silent, everything else is an error', () => {
  assert.equal(M.classifyError({ status: 404, code: 'needs_you.disabled' }), 'off');
  assert.equal(M.classifyError({ status: 403 }), 'refused');
  for (const e of [{ status: 500 }, { status: 0, code: 'network' }, new Error('x'), null]) assert.equal(M.classifyError(e), 'error');
});

test('shell: flag off = the personal shell exactly as before; on = one entry right after Oggi, in the menu and the sheet', () => {
  const ids = g => g.flatMap(x => x.items.map(i => i.id));
  assert.equal(SM.navGroups(false), SM.NAV);                       // the same array: nothing changed
  assert.equal(ids(SM.navGroups(false)).includes('serve-a-te'), false);
  const on = SM.navGroups(false, { needs_you: true });
  assert.deepEqual(ids(on).slice(0, 3), ['oggi', 'serve-a-te', 'chat']);
  assert.equal(ids(on).filter(x => x === 'serve-a-te').length, 1);
  assert.equal(ids(SM.navGroups(true, { needs_you: true })).filter(x => x === 'serve-a-te').length, 1);
  assert.equal(SM.NAV[0].items.some(i => i.id === 'serve-a-te'), false);           // the static list never gains it
  assert.equal(SM.sheetItems(false).some(x => x.id === 'serve-a-te'), false);
  assert.equal(SM.sheetItems(false, { needs_you: true })[0].id, 'serve-a-te');
  assert.equal(SM.sheetItems(true, { needs_you: true })[0].id, 'serve-a-te');
  assert.equal(SM.tabAllowed('serve-a-te'), true);
  assert.equal(SM.tabDef('serve-a-te').icon, 'notifications');
  assert.match(SM.OPTIONAL_ITEMS.find(x => x.id === 'serve-a-te').icon, /^[a-z0-9_]+$/);
});

test('nginx: app/needs-you passes the assist allowlist, lookalikes do not', () => {
  const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
  const loc = conf.match(/location ~ "\^\/assist\/v1\/\((.*)\)\$" \{/);
  assert.ok(loc, 'allowlist location missing');
  const re = new RegExp('^/assist/v1/(' + loc[1] + ')$');
  assert.ok(re.test('/assist/v1/app/needs-you'));
  for (const no of ['/assist/v1/app/needs-you/', '/assist/v1/app/needs-you/x', '/assist/v1/app/needs-yous', '/assist/v1/app/needs-you/../approvals',
    '/assist/v1/hooks/agent/x', '/assist/v1/hooks/agent']) assert.ok(!re.test(no), no);
});

test('strings: every key the section uses exists in en and it, and the kinds and sources are all named', () => {
  const read = l => JSON.parse(readFileSync(new URL(`../locales/${l}.json`, import.meta.url), 'utf8'));
  for (const l of ['en', 'it']) {
    const j = read(l); const tab = j.tab['serve-a-te'];
    for (const k of ['title', 'empty', 'open', 'more', 'degraded', 'error', 'off']) assert.ok(tab[k], `${l} ${k}`);
    for (const k of M.KINDS) assert.ok(tab.kind[k], `${l} kind ${k}`);
    for (const s of M.SOURCES) assert.ok(tab.source[s], `${l} source ${s}`);
    assert.ok(j.nav.tab['serve-a-te'], `${l} nav`);
    assert.match(tab.more, /\{n\}/); assert.match(tab.degraded, /\{sources\}/); assert.match(tab.error, /\{message\}/);
  }
});
