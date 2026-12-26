// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import * as L from '../js/files/share-model.js';
import * as M from '../js/files/model.js';
import { installDomStub } from './_instance-dom.mjs';

const NOW = 1_800_000_000;
const link = (over = {}) => ({ id: 'abc_DEF-123', producer: 'files', title: 'Tax papers', state: 'active', created: NOW - 2 * L.DAY, expires: NOW + 5 * L.DAY, ...over });

test('days left round up and an ended link has none', () => {
  assert.equal(L.daysLeft(NOW + 5 * L.DAY, NOW), 5);
  assert.equal(L.daysLeft(NOW + 5 * L.DAY - 1, NOW), 5);
  assert.equal(L.daysLeft(NOW + 1, NOW), 1);
  assert.equal(L.daysLeft(NOW, NOW), 0);
  assert.equal(L.daysLeft('x', NOW), 0);
});

test('an active link past its date is shown as expired', () => {
  assert.equal(L.stateOf(link(), NOW), 'active');
  assert.equal(L.stateOf(link({ expires: NOW - 1 }), NOW), 'expired');
  assert.equal(L.stateOf(link({ state: 'revoked' }), NOW), 'revoked');
  assert.equal(L.stateOf(link({ state: 'weird' }), NOW), 'expired');
});

test('an extension never offers a date that shortens the link', () => {
  assert.equal(L.minExtendDays(link(), NOW), 6);                      // 5 days left: the least is 6
  assert.equal(L.minExtendDays(link({ expires: NOW + 1 }), NOW), 2);
  assert.equal(L.canExtend(link(), NOW), true);
  assert.equal(L.canExtend(link({ expires: NOW + L.MAX_DAYS * L.DAY }), NOW), false);   // nothing above the maximum to pick
  assert.equal(L.canExtend(link({ expires: NOW + 29 * L.DAY }), NOW), true);
  assert.equal(L.canExtend(link({ state: 'revoked' }), NOW), false);
  assert.equal(L.canExtend(link({ expires: NOW - 5 }), NOW), false);
});

test('what a person typed is checked before anything is sent', () => {
  const ok = { items: ['u1'], days: 7, password: null, note: '' };
  assert.equal(L.problem(ok), null);
  assert.equal(L.problem({ ...ok, items: [] }), 'items');
  assert.equal(L.problem({ ...ok, items: Array(51).fill('u') }), 'toomany');
  assert.equal(L.problem({ ...ok, days: 0 }), 'days');
  assert.equal(L.problem({ ...ok, days: 91 }), 'days');
  assert.equal(L.problem({ ...ok, days: 7.5 }), 'days');
  assert.equal(L.problem({ ...ok, password: 'short-pass' }), 'password');
  assert.equal(L.problem({ ...ok, password: 'twelve-chars' }), null);
  assert.equal(L.problem({ ...ok, note: 'x'.repeat(501) }), 'note');
});

test('the create body leaves out what has no value (a missing password is "generate one")', () => {
  assert.deepEqual(L.createBody({ space: 'alice', items: ['u1'] }), { space: 'alice', items: ['u1'], days: 7, mode: 'download' });
  assert.deepEqual(L.createBody({ space: 'alice', items: ['u1'], days: 30, password: 'a-long-password', note: 'hi', viewOnly: true, title: ' T ' }),
    { space: 'alice', items: ['u1'], days: 30, mode: 'view', password: 'a-long-password', note: 'hi', title: 'T' });
  assert.equal('password' in L.createBody({ space: 'a', items: ['u'], password: '' }), false);
});

test('the public base is a scheme and a host, nothing else', () => {
  assert.equal(L.cleanBase('https://share.example/'), 'https://share.example');
  assert.equal(L.cleanBase(' HTTP://share.example:8800 '), 'http://share.example:8800');
  for (const bad of ['share.example', 'https://share.example/path', 'https://u@share.example', 'https://share.example?x=1', 'javascript:alert(1)', '', null, 'https://a b']) assert.equal(L.cleanBase(bad), null, String(bad));
  assert.equal(L.deriveBase({ protocol: 'https:', hostname: 'files.example', port: '' }), 'https://share.example');
  assert.equal(L.deriveBase({ protocol: 'http:', hostname: 'files.example.test', port: '8080' }), 'http://share.example.test:8080');
  assert.equal(L.deriveBase({ protocol: 'https:', hostname: 'dash.example', port: '' }), null);   // never guessed
});

test('the link is the base plus the producer path, and nothing in it can break out', () => {
  assert.equal(L.linkUrl('https://share.example', link()), 'https://share.example/files/abc_DEF-123');
  assert.equal(L.linkUrl('nope', link()), null);
  assert.equal(L.linkUrl('https://share.example', link({ id: 'a/../b' })), 'https://share.example/files/a%2F..%2Fb');
  assert.equal(L.createdUrl('https://share.example/', { url_path: '/files/abc_DEF-123' }), 'https://share.example/files/abc_DEF-123');
  assert.equal(L.createdUrl('https://share.example', { url_path: '//evil.example/x' }), null);
  // the server's own base wins over the stored one
  assert.equal(L.linkUrl('https://old.example', link({ share_base: 'https://share.example' })), 'https://share.example/files/abc_DEF-123');
  assert.equal(L.createdUrl(null, { url_path: '/files/abc', share_base: 'https://share.example' }), 'https://share.example/files/abc');
  assert.equal(L.extendNoteKey({ mine: true }), 'tab.files.link_extend_note_untold');
  assert.equal(L.extendNoteKey({ mine: false }), 'tab.files.link_extend_note_told');
  assert.equal(L.extendNoteKey({}), 'tab.files.link_extend_note');
  assert.equal(L.createdUrl('https://share.example', { url_path: '/files/a?b' }), null);
});

test('every failure has its own words, and 403, 404 and quota mean what the rules say', () => {
  assert.equal(L.errorKey(0, ''), 'tab.files.link_err_network');
  assert.equal(L.errorKey(503, ''), 'tab.files.link_err_network');
  assert.equal(L.errorKey(403, 'forbidden'), 'tab.files.link_err_forbidden');
  assert.equal(L.errorKey(404, 'not_found'), 'tab.files.link_err_not_found');
  assert.equal(L.errorKey(409, 'lifetime_cap'), 'tab.files.link_err_lifetime_cap');
  assert.equal(L.errorKey(409, 'not_active'), 'tab.files.link_err_not_active');
  assert.equal(L.errorKey(409, 'quota'), 'tab.files.link_err_quota');
  assert.equal(L.errorKey(409, 'changed'), 'tab.files.link_err_changed');
  assert.equal(L.errorKey(422, 'blocked'), 'tab.files.link_err_blocked');
  assert.equal(L.errorKey(503, 'scan_unavailable'), 'tab.files.link_err_scan_unavailable');
  assert.equal(L.errorKey(422, 'unscanned'), 'tab.files.link_err_unscanned');
  assert.equal(L.MAX_DAYS, 90);
  assert.equal(L.errorKey(422, 'bad_name'), 'tab.files.link_err_bad_name');
  assert.equal(L.errorKey(413, 'too_many_files'), 'tab.files.link_err_too_big');
  assert.equal(L.errorKey(507, 'no_space'), 'tab.files.link_err_no_space');
  assert.equal(L.errorKey(401, ''), 'tab.files.denied');
  assert.equal(L.errorKey(418, 'teapot'), 'tab.files.link_err_unknown');
});

test('the sections gain "links" only where the server has public links on', () => {
  assert.deepEqual(M.sectionsFor(false), M.SECTIONS);
  assert.deepEqual(M.sectionsFor(false, true).slice(-1), ['links']);
  assert.deepEqual(M.sectionsFor(true, true).slice(-2), ['links', 'server']);
  assert.deepEqual(M.sectionsFor(true), [...M.SECTIONS, 'server']);
});

test('every text the module asks for exists in both languages', async () => {
  const { readFileSync } = await import('node:fs');
  const src = ['share.js', 'share-model.js'].map(f => readFileSync(new URL(`../js/files/${f}`, import.meta.url), 'utf8')).join('\n');
  const used = new Set([...src.matchAll(/tab\.files\.([a-z_]+(?:\$\{[^}]*\})?[a-z_]*)/g)].map(m => m[1]));
  const cat = lang => JSON.parse(readFileSync(new URL(`../../i18n/src/${lang}/web.json`, import.meta.url), 'utf8'));
  for (const lang of ['en', 'it']) {
    const c = cat(lang);
    for (const k of used) {
      if (k.includes('${') || k.endsWith('_')) continue;                                  // composed keys are checked below
      const has = `tab.files.${k}` in c || `tab.files.${k}_other` in c;
      assert.ok(has, `${lang}: tab.files.${k}`);
    }
    for (const s of ['active', 'expired', 'revoked']) assert.ok(`tab.files.link_state_${s}` in c, `${lang}: state ${s}`);
    for (const p of ['items', 'toomany', 'days', 'password', 'note']) assert.ok(`tab.files.link_bad_${p}` in c, `${lang}: bad ${p}`);
    assert.ok('tab.files.link_days_one' in c && 'tab.files.link_days_other' in c, `${lang}: plural days`);
  }
});

test('the module imports cleanly in a bare environment and reads its base without storage', async () => {
  installDomStub();
  globalThis.location = { hostname: 'files.example', protocol: 'https:', port: '' };
  const S = await import('../js/files/share.js');
  assert.equal(S.shareBase(), 'https://share.example');
});

test('a call to the share routes never throws: a lost network is status 0, a refusal keeps its code', async () => {
  installDomStub();
  const S = await import('../js/files/share.js');
  const real = globalThis.fetch;
  try {
    globalThis.fetch = async () => { throw new TypeError('down'); };
    assert.deepEqual(await S.api(''), { ok: false, status: 0, body: null, code: '' });
    assert.equal(await S.probe(), false);
    globalThis.fetch = async () => new Response(JSON.stringify({ error: { code: 'lifetime_cap', message: 'x' } }), { status: 409 });
    const r = await S.api('/abc', { method: 'PATCH', body: '{"days":30}' });
    assert.equal(r.status, 409); assert.equal(r.code, 'lifetime_cap');
    let seen;
    globalThis.fetch = async (u, o) => { seen = [u, o]; return new Response(JSON.stringify({ shares: [] }), { status: 200 }); };
    assert.equal(await S.probe(), true);
    assert.equal(seen[0], '/files-api/v1/share-links');
  } finally { globalThis.fetch = real; }
});

test('the day range and the limits come from the server, and a missing or odd answer gives the built-in range', () => {
  assert.deepEqual(L.readConfig(null), { minDays: 1, defaultDays: 7, maxDays: 90, maxBytes: null, maxActive: null, quotaBytes: null, blocksUnscanned: false, known: false });
  const c = L.readConfig({ min_days: 1, default_days: 3, max_days: 14, over_limit: 'block', limits: { max_bytes: 5 * 1024 * 1024, max_active: 2, quota_bytes: null } });
  assert.deepEqual([c.defaultDays, c.maxDays, c.maxBytes, c.maxActive, c.quotaBytes, c.blocksUnscanned, c.known], [3, 14, 5242880, 2, null, true, true]);
  // a default above the maximum is cut; a maximum above the hard ceiling or not a number is ignored
  assert.equal(L.readConfig({ max_days: 5, default_days: 9 }).defaultDays, 5);
  for (const bad of [0, 91, 2.5, '30', null, -3]) assert.equal(L.readConfig({ max_days: bad }).maxDays, 90, String(bad));
  assert.equal(L.readConfig({ max_days: 3 }).defaultDays, 3, 'the usual 7 is cut to a lower maximum');
  assert.equal(L.readConfig({ limits: { max_bytes: 0, max_active: -1 } }).maxBytes, null, '0 and below is no limit');
});

test('a person is told the limits that apply to them, and the slider follows the server maximum', () => {
  const c = L.readConfig({ max_days: 10, limits: { max_bytes: 3 * 1024 * 1024, max_active: 4, quota_bytes: 2 * 1024 ** 3 } });
  assert.deepEqual(L.limitNotes(c, { active: 1 }).map(([k]) => k), ['tab.files.link_limit_size', 'tab.files.link_limit_active', 'tab.files.link_limit_quota']);
  assert.deepEqual(L.limitNotes(c, { active: 1 })[1][1], { count: 4, n: 4, used: 1 });
  assert.deepEqual(L.limitNotes(L.readConfig(null), null), []);
  assert.equal(L.humanBytes(3 * 1024 * 1024), '3 MB');
  assert.equal(L.humanBytes(1536), '1.5 KB');
  const base = { items: ['a'], days: 11, password: null, note: '' };
  assert.equal(L.problem(base, 10), 'days');
  assert.equal(L.problem({ ...base, days: 10 }, 10), null);
  assert.equal(L.problem({ ...base, days: 11 }), null, 'without a config the built-in ceiling applies');
  const link = { state: 'active', expires: 1000 + 8 * L.DAY };
  assert.equal(L.canExtend(link, 1000, 90), true);
  assert.equal(L.canExtend(link, 1000, 8), false, 'nothing to offer above the server maximum');
});
