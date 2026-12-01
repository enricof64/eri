// SPDX-License-Identifier: AGPL-3.0-only
// «Configure as» UI (SPEC 321): banner state, error handling, the hard limits
// shown in plain language, i18n parity, and the banner being a keyboard-reachable landmark.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import * as M from '../js/impersonation-model.js';
import { settingsSource } from './_settings-src.mjs';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');
const it = JSON.parse(read('../locales/it.json'));
const en = JSON.parse(read('../locales/en.json'));
const get = (o, path) => path.split('.').reduce((a, k) => a && a[k], o);

test('banner state comes from the server status only', () => {
  assert.deepEqual(M.bannerModel(null), { visible: false });
  assert.deepEqual(M.bannerModel({ active: false }), { visible: false });
  assert.deepEqual(M.bannerModel({ active: true }), { visible: false });
  assert.deepEqual(M.bannerModel({ active: true, target: 'chiara', display_name: 'Chiara' }),
    { visible: true, name: 'Chiara', target: 'chiara' });
  assert.equal(M.bannerModel({ active: true, target: 'chiara' }).name, 'chiara');
});

test('error codes: expired reloads, refusals explain, others are ignored', () => {
  assert.equal(M.errorKind('impersonation.expired'), 'expired');
  assert.equal(M.errorKind('impersonation.hard_limit.mail'), 'refused');
  assert.equal(M.errorKind('mail.owner_only'), '');
  assert.equal(M.errorKind(''), '');
  assert.equal(M.refusalKey('impersonation.hard_limit.mail'), 'impersonation.err.hard_limit_mail');
  assert.equal(M.refusalKey('impersonation.read_only'), 'impersonation.err.read_only');
});

test('every refusal code the server can send has a message, in both languages, telling to sit with her', () => {
  const codes = ['hard_limit.mail', 'hard_limit.oauth', 'hard_limit.secrets', 'read_only', 'nested'];
  for (const c of codes) {
    const k = M.refusalKey('impersonation.' + c);
    for (const [lang, loc] of [['it', it], ['en', en]]) {
      assert.ok(get(loc, k), `${lang} ${k}`);
    }
    if (c !== 'nested') {
      assert.match(get(it, k), /sua sessione/);
      assert.match(get(en, k), /her own session/);
    }
  }
});

test('the hard limits are listed in plain language before starting, it and en', () => {
  assert.deepEqual(M.HARD_LIMIT_KEYS, ['mail', 'oauth', 'secrets', 'send', 'delete', 'readonly']);
  for (const k of M.HARD_LIMIT_KEYS) {
    assert.ok(get(it, `tab.gestisci.limits.${k}`), k);
    assert.ok(get(en, `tab.gestisci.limits.${k}`), k);
  }
  for (const loc of [it, en]) {
    assert.match(get(loc, 'impersonation.banner.text'), /\{name\}/);
    assert.ok(get(loc, 'impersonation.banner.exit') && get(loc, 'impersonation.chat_unavailable'));
    for (const a of ['start', 'end', 'action', 'denied']) assert.ok(get(loc, `tab.gestisci.action.impersonation_${a}`), a);
  }
});

test('the banner is a labelled landmark with a real button, drawn on both pages', () => {
  const src = read('../js/impersonation.js');
  assert.match(src, /setAttribute\('role', 'region'\)/);
  assert.match(src, /setAttribute\('aria-label'/);
  assert.match(src, /<button type="button" class="imp-banner-exit"/);
  assert.match(read('../js/app.js'), /impersonation\.js/);
  assert.match(read('../js/chat-page.js'), /impersonation\.js/);
  assert.match(read('../css/components.css'), /imp-banner-exit:focus-visible/);
});

test('exit returns to the Users page and clears the remembered profile', () => {
  assert.deepEqual(M.EXIT_TARGET, { tab: 'sistema', section: 'gestisci' });
  const src = read('../js/impersonation.js');
  assert.match(src, /\/v1\/impersonation\/end/);
  assert.match(src, /sb-set-section/);
});

test('Gestisci starts a real session and has no other path to another person', () => {
  const src = settingsSource();
  assert.match(src, /startSession\(uid, isAdminTarget\)/);
  assert.ok(!/drawManage\(body, uid\)\s*;\s*\n}\s*\n\s*\/\/ «Configure as/.test(src));
  // the admin service editor lists the signed-in person and the agents only
  assert.match(src, /users = users\.filter\(u => u\.user_id === selfId \|\| u\.kind === 'agent'\)/);
  for (const a of ['impersonation.start', 'impersonation.end', 'impersonation.action', 'impersonation.denied']) {
    assert.ok(src.includes(`'${a}'`), a);
  }
});
