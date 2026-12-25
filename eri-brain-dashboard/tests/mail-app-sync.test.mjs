// SPDX-License-Identifier: MPL-2.0
// ERI Mail new web client, «Sync now»: which accounts a click refreshes, the outcomes, the words (en and it), the shortcut, the
// search-index banner and the pull threshold; the demo source answers the call and moves the index on.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_mail-app-h.mjs';
import * as Y from '../js/mail-app/sync.js';
import { keyAction, KEY_SHEET } from '../js/mail-app/keys.js';
import { createSource } from '../js/mail-app/source.js';
import { createClient } from '../js/mail/client.js';
import { helpHtml } from '../js/mail-app/shell.js';

const acc = (id, over = {}) => ({ id, label: id, mode: 'index', kind: 'imap', state: 'ok', lastSync: 0, index: null, ...over });
const NOW = Date.UTC(2026, 11, 24, 12);
const ev = (key, extra = {}) => ({ key, target: { tagName: 'BODY' }, ...extra });

test('targets: the selected account, or every account of the person; only mailboxes with a copy are asked', () => {
  const list = [acc('a'), acc('b', { mode: 'live' }), acc('c', { mode: 'full' }), acc('ag', { owner_kind: 'agent' }), acc('f', { kind: 'file' })];
  assert.deepEqual(Y.syncTargets(list, '').map(a => a.id), ['a', 'b', 'c']);
  assert.deepEqual(Y.syncTargets(list, 'c').map(a => a.id), ['c']);
  assert.deepEqual(Y.syncIds(Y.syncTargets(list, '')), ['a', 'c']);
  assert.deepEqual(Y.syncIds(Y.syncTargets(list, 'b')), []);
});

test('outcomes: ok, error and sign-in-again; the worst one wins', () => {
  assert.equal(Y.outcomeOf({ state: 'idle', error: null }), 'ok');
  assert.equal(Y.outcomeOf({ state: 'error', error: 'mail.provider' }), 'error');
  assert.equal(Y.outcomeOf({ state: 'error', error: 'mail.needs_reauth' }), 'reauth');
  assert.equal(Y.outcomeOf({ error: 'mail.login_failed' }), 'reauth');
  assert.equal(Y.outcomeOf(null, { status: 409 }), 'reauth');
  assert.equal(Y.outcomeOf(null, { status: 500 }), 'error');
  assert.equal(Y.worst(['ok', 'error']), 'error');
  assert.equal(Y.worst(['error', 'reauth', 'ok']), 'reauth');
  assert.equal(Y.worst([]), 'ok');
  assert.equal(Y.needsReauth({ health: { code: 'reauth' } }), true);
  assert.equal(Y.needsReauth(acc('x')), false);
});

test('last sync is the stalest of the accounts that keep a copy; unknown when one has never synced', () => {
  assert.equal(Y.lastSyncOf([acc('a', { lastSync: 500 }), acc('b', { lastSync: 300 }), acc('c', { mode: 'live' })]), 300);
  assert.equal(Y.lastSyncOf([acc('a', { lastSync: 500 }), acc('b')]), null);
  assert.equal(Y.lastSyncOf([acc('c', { mode: 'live' })]), null);
});

test('words: ago in en and it with the plural forms, running, failed, sign in again, and the button is labelled and accessible', () => {
  for (const lang of ['en', 'it']) {
    const h = makeH(lang);
    assert.ok(Y.agoText(h, 10).length > 0);
    for (const s of [120, 3 * 60, 3600, 5 * 3600, 86400, 3 * 86400, 1e6 * 86400]) assert.ok(/\d/.test(Y.agoText(h, s)), `${lang} ${s}`);
    const bar = Y.syncBarHtml(h, { last: NOW / 1000 - 180, now: NOW });
    assert.ok(bar.includes('data-act="sync"') && bar.includes('aria-disabled="false"') && bar.includes('aria-keyshortcuts="G R"') && bar.includes('role="status"'));
    assert.ok(bar.includes(lang === 'it' ? '>Sincronizza<' : '>Sync<') && bar.includes(lang === 'it' ? 'Aggiornato 3 min fa' : 'Updated 3 min ago'));
    assert.ok(Y.syncBarHtml(h, { running: true }).includes('aria-disabled="true"'));
    assert.equal(Y.syncStatusHtml(h, { running: true }).state, 'running');
    assert.equal(Y.syncStatusHtml(h, { result: 'error', last: 5 }).state, 'error');
    const re = Y.syncStatusHtml(h, { result: 'reauth' });
    assert.ok(re.state === 'reauth' && re.html.includes('href='));
    assert.equal(Y.syncStatusHtml(h, {}).html, '');
  }
  assert.equal(Y.agoText(makeH('it'), 3 * 86400), '3 giorni fa');
  assert.equal(Y.agoText(makeH('en'), 86400), '1 day ago');
});

test('index banner: shown with the Italian thousands separator while rebuilding, summed, and gone when complete', () => {
  const h = makeH('it');
  const one = [acc('a', { index: { state: 'rebuilding', done: 12000, total: 41649 } })];
  const html = Y.indexBannerHtml(h, one, 'it');
  assert.ok(html.includes('Sto preparando la ricerca: 12.000 di 41.649') && html.includes('role="status"'));
  assert.deepEqual(Y.indexProgress([...one, acc('b', { index: { state: 'rebuilding', done: 1, total: 9 } })]), { done: 12001, total: 41658 });
  assert.equal(Y.indexBannerHtml(h, [acc('a', { index: { state: 'ready' } })], 'it'), '');
  assert.equal(Y.indexBannerHtml(h, [acc('a', { index: { state: 'rebuilding' } }), acc('b')], 'it'), '', 'no counts: nothing to say');
  assert.ok(Y.indexBannerHtml(makeH('en'), one, 'en').includes('12,000 of 41,649'));
});

test('pull to refresh: damped distance, armed at the threshold, never negative', () => {
  assert.equal(Y.pullDistance(-40), 0);
  assert.equal(Y.pullState(Y.pullDistance(4)), 'none');
  assert.equal(Y.pullState(Y.pullDistance(60)), 'pull');
  assert.equal(Y.pullState(Y.pullDistance(Y.PULL_AT * 2)), 'release');
  assert.ok(Y.pullDistance(10000) <= Y.PULL_AT * 1.6);
});

test('keyboard: g r and R sync, listed in the shortcut help; typing in a field never syncs', () => {
  assert.deepEqual(keyAction(ev('g')), { action: null, seq: 'g' });
  assert.equal(keyAction(ev('r'), 'g').action, 'sync');
  assert.equal(keyAction(ev('R')).action, 'sync');
  assert.equal(keyAction(ev('r')).action, 'reply');
  assert.equal(keyAction({ key: 'R', target: { tagName: 'INPUT' } }).action, null);
  assert.equal(keyAction(ev('R'), '', false).action, null);
  assert.ok(KEY_SHEET.some(c => c.rows.some(([k, a]) => a === 'sync' && /g r/.test(k))));
  for (const lang of ['en', 'it']) assert.ok(helpHtml(makeH(lang), { keys: true }).includes('g r / R'));
});

test('demo source: sync answers one outcome per id, refreshes the time and moves the search index on to ready', async () => {
  const src = createSource({ demo: true });
  let list = await src.accounts();
  const work = list.find(a => a.id === 'demo-work');
  assert.equal(work.index.state, 'rebuilding');
  const before = work.lastSync;
  const ids = Y.syncIds(Y.syncTargets(list, ''));
  assert.ok(ids.includes('demo-work') && !ids.includes('demo-gmail'));
  const r = await src.sync(ids);
  assert.deepEqual(r.map(x => x.outcome), ids.map(() => 'ok'));
  list = await src.accounts();
  assert.ok(list.find(a => a.id === 'demo-work').lastSync >= before);
  assert.equal(list.find(a => a.id === 'demo-work').index.done, 26000);
  await src.sync(ids); await src.sync(ids);
  assert.equal((await src.accounts()).find(a => a.id === 'demo-work').index.state, 'ready');
});

test('live source: one call per mailbox, a provider failure or a 409 becomes an outcome and never throws', async () => {
  const calls = [];
  const transport = async (path, o) => { calls.push([path, o && o.method]); if (path.includes('/bad/')) { const e = new Error('x'); e.status = 409; throw e; } if (path.includes('/sad/')) return { status: { state: 'error', error: 'mail.provider' } }; return { status: { state: 'idle', error: null } }; };
  const src = createSource({ demo: false, client: createClient({ transport }) });
  const r = await src.sync(['good', 'bad', 'sad']);
  assert.deepEqual(r.map(x => x.outcome), ['ok', 'reauth', 'error']);
  assert.ok(calls.every(([p, m]) => p.endsWith('/sync') && m === 'POST'));
});

test('selection toolbar: one row of named icon buttons, a «…» menu for narrow screens, writes off say why up front', async () => {
  const { bulkHtml } = await import('../js/mail-app/list.js');
  for (const lang of ['en', 'it']) {
    const h = makeH(lang);
    const on = bulkHtml(h, 3, '', { snooze: true });
    assert.ok(on.includes('role="toolbar"') && on.includes('data-bulk="archive"') && on.includes('data-bulk="snooze"') && on.includes('data-bulk="more"') && on.includes('data-bulk="clear"'));
    assert.ok(!on.includes('aria-disabled="true"') && !on.includes('ma-bulk-menu'));
    assert.ok(!bulkHtml(h, 3, '').includes('data-bulk="snooze"'));
    assert.ok((on.match(/<button[^>]*ma-icon-btn[^>]*aria-label="[^"]+"/g) || []).length >= 6, 'every icon button has a name');
    const off = bulkHtml(h, 3, 'operator');
    assert.ok(off.includes('aria-disabled="true"') && off.includes(lang === 'it' ? 'title="Le modifiche alla posta non sono attive."' : 'title="Changes to mail are not switched on."'));
    assert.ok(bulkHtml(h, 3, '', { menu: true }).includes('ma-bulk-menu') && bulkHtml(h, 3, '', { menu: true }).includes('aria-expanded="true"'));
  }
});
