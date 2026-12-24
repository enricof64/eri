// SPDX-License-Identifier: MPL-2.0
// Unit tests of «Share with a link» for an artifact (pure model): `node --test eri-brain-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import * as M from '../js/chat/artifact-share-model.js';

const raw = l => JSON.parse(readFileSync(fileURLToPath(new URL(`../locales/${l}.json`, import.meta.url)), 'utf8'));
// the catalogs are nested by dotted path; a lookup walks them
const locale = l => new Proxy(raw(l), { get: (o, k) => String(k).split('.').reduce((x, p) => (x == null ? x : x[p]), o) });

test('the action is offered only when the server says so, and never for a card or a map', () => {
  assert.equal(M.offered({ enabled: true }, { type: 'markdown' }), true);
  assert.equal(M.offered({ enabled: false, reason: 'links_off' }, { type: 'markdown' }), false);
  assert.equal(M.offered({ enabled: true }, { type: 'ui' }), false);
  assert.equal(M.offered({ enabled: true }, { type: 'map' }), false);
  assert.equal(M.offered(null, { type: 'html' }), false);
  assert.equal(M.offered(false, { type: 'html' }), false);
});

test('a hint only when links are off or not set up, none for a person who may not share', () => {
  assert.equal(M.hintKey({ enabled: false, reason: 'links_off' }), 'tab.chat.artifacts.share_off_links_off');
  assert.equal(M.hintKey({ enabled: false, reason: 'not_configured' }), 'tab.chat.artifacts.share_off_not_configured');
  assert.equal(M.hintKey({ enabled: false, reason: 'not_allowed' }), '');
  assert.equal(M.hintKey({ enabled: true }), '');
});

test('what a person types is checked before anything is sent', () => {
  assert.equal(M.problem({ days: 7, ownPassword: false }), null);
  assert.equal(M.problem({ days: 0, ownPassword: false }), 'days');
  assert.equal(M.problem({ days: 91, ownPassword: false }), 'days');
  assert.equal(M.problem({ days: 30, ownPassword: false }, { max_days: 14 }), 'days');
  assert.equal(M.problem({ days: 7, ownPassword: true, password: 'short' }), 'password');
  assert.equal(M.problem({ days: 7, ownPassword: true, password: 'long enough pass' }), null);
  assert.equal(M.problem({ days: 7, ownPassword: false, maxDownloads: 0 }), 'downloads');
  assert.equal(M.problem({ days: 7, ownPassword: false, maxDownloads: 5 }), null);
});

test('the request leaves out what has no value, and never sends a password the person did not choose', () => {
  assert.deepEqual(M.createBody({ version: 2 }), { days: 7, version: 2 });
  assert.deepEqual(M.createBody({ days: 3, ownPassword: true, password: 'a-long-chosen-pass', maxDownloads: 4 }),
    { days: 3, password: 'a-long-chosen-pass', max_downloads: 4 });
  assert.equal('password' in M.createBody({ ownPassword: false, password: 'ignored-ignored-ignored' }), false);
});

test('Files share errors map to their own text, anything else to the generic one', () => {
  for (const c of ['scan_unavailable', 'unscanned', 'blocked', 'disabled'])
    assert.equal(M.errorKey('share.' + c), 'tab.chat.artifacts.share_err_' + c);
  assert.equal(M.errorKey('share.surprise'), 'tab.chat.artifacts.share_err_generic');
  assert.equal(M.errorKey('auth.missing'), 'tab.chat.artifacts.share_err_generic');
  assert.equal(M.errorKey(''), 'tab.chat.artifacts.share_err_generic');
});

test('paths and link rows', () => {
  assert.equal(M.linksPath('art_1'), '/v1/artifacts/art_1/share-links');
  assert.equal(M.linksPath('art_1', 'S 1'), '/v1/artifacts/art_1/share-links/S%201');
  assert.equal(M.daysLeft(1000 + 3 * M.DAY - 1, 1000), 3);
  assert.equal(M.daysLeft(1000, 1000), 0);
  const r = M.linkRow({ id: 'S1', url: 'https://x/S1', expires: 1000 + M.DAY, downloads: 2, max_downloads: 5 }, 1000);
  assert.deepEqual(r, { id: 'S1', url: 'https://x/S1', days: 1, downloads: 2, limit: 5, version: null });
  assert.equal(M.linkRow({ id: 'S2', max_downloads: null }, 1000).limit, null);
});

test('every key the sheet uses exists in English and Italian, with the Italian plural forms', () => {
  const en = locale('en'), it = locale('it');
  const src = readFileSync(fileURLToPath(new URL('../js/chat/artifact-share.js', import.meta.url)), 'utf8')
    + readFileSync(fileURLToPath(new URL('../js/chat/artifacts-panel.js', import.meta.url)), 'utf8');
  const keys = new Set([...src.matchAll(/'(tab\.chat\.artifacts\.share_[a-z_]+)'/g)].map(m => m[1]));
  const plural = new Set(['share_days', 'share_days_left']);
  assert.ok(keys.size > 15);
  for (const k of keys) {
    if (k.endsWith('_')) continue;           // a prefix completed at run time (share_bad_<code>): its endings are checked below
    const base = k.replace('tab.chat.artifacts.', '');
    const forms = plural.has(base) ? ['_one', '_other'] : [''];
    for (const f of forms) { assert.ok(en[k + f], 'en ' + k + f); assert.ok(it[k + f], 'it ' + k + f); }
  }
  for (const k of ['share_days', 'share_days_left']) assert.ok(it[`tab.chat.artifacts.${k}_many`], 'it _many ' + k);
  for (const c of ['scan_unavailable', 'unscanned', 'blocked', 'quota', 'disabled', 'generic', 'ephemeral', 'not_shareable', 'days', 'password']) {
    assert.ok(en['tab.chat.artifacts.share_err_' + c] && it['tab.chat.artifacts.share_err_' + c]);
  }
});

test('the panel draws the action only through the model (hidden otherwise) and the dialog keeps the password to itself', () => {
  const panel = readFileSync(fileURLToPath(new URL('../js/chat/artifacts-panel.js', import.meta.url)), 'utf8');
  assert.ok(panel.includes("case 'share-link'") && panel.includes('shareOffered(shareCfg, c)'));
  assert.ok(!panel.includes('shareHint'), 'a hidden action leaves no disabled button behind');
  const dlg = readFileSync(fileURLToPath(new URL('../js/chat/artifact-share.js', import.meta.url)), 'utf8');
  assert.ok(dlg.includes('escHtml(m.password)') && !dlg.includes('localStorage'), 'the password goes nowhere but the dialog');
});
