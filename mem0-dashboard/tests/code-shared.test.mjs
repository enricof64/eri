// SPDX-License-Identifier: AGPL-3.0-only
// Files ERI Code's agent shares with share_file (SPEC §137): the «File condiviso»
// card of the timeline and its download link. `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { applyStep, groupSteps, sharedFileUrl, fmtBytes } from '../js/chat/steps.js';

const read = p => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');
// the Chat page lives in js/chat/page/*.js (js/tabs/chat.js is only its entry)
const readPage = () => readdirSync(new URL('../js/chat/page/', import.meta.url)).map(f => read(`../js/chat/page/${f}`)).join('\n');
const SID = 'c0ffee00c0ffee00c0ffee00c0ffee00';
const card = { id: 'share-0123456789ab', kind: 'shared_file', name: 'app-foss-release.apk', file_id: '0123456789ab',
  session: SID, size: 12_900_000, mime: 'application/vnd.android.package-archive', note: 'release', status: 'ok' };

test('a shared_file step is kept live and becomes a «shared» row', () => {
  const l = applyStep([], card);
  assert.equal(l.length, 1);
  const rows = groupSteps([{ id: 't', kind: 'tool', name: 'share_file', status: 'ok' }, card]);
  assert.deepEqual(rows.map(r => r.type), ['tool', 'shared']);
  assert.deepEqual(rows[1], { type: 'shared', key: 'share-0123456789ab', name: 'app-foss-release.apk',
    size: 12_900_000, mime: 'application/vnd.android.package-archive', note: 'release', session: SID,
    fileId: '0123456789ab' });
  // a malformed id never becomes a link
  assert.deepEqual(groupSteps([{ ...card, file_id: '../x' }]), []);
});

test('the download link: session + file id, ?space= only for a work space', () => {
  const row = groupSteps([card])[0];
  assert.equal(sharedFileUrl('/assist', row), `/assist/v1/code/sessions/${SID}/shared/0123456789ab`);
  const ws = 'ws_01JABCDEFGHJKMNPQRSTVWXYZ0';
  assert.equal(sharedFileUrl('/assist', row, ws), `/assist/v1/code/sessions/${SID}/shared/0123456789ab?space=${ws}`);
  assert.equal(sharedFileUrl('/assist', row, 'personal:x'), `/assist/v1/code/sessions/${SID}/shared/0123456789ab`);
  assert.equal(sharedFileUrl('/assist', { ...row, session: '' }), '');
  assert.equal(sharedFileUrl('/assist', { ...row, session: '../x' }), '');
});

test('sizes people read', () => {
  assert.equal(fmtBytes(512), '512 B');
  assert.equal(fmtBytes(86_000), '84 KB');
  assert.equal(fmtBytes(12_900_000), '12.3 MB');
  assert.equal(fmtBytes(1.3 * 1024 ** 3), '1.30 GB');
  assert.equal(fmtBytes(null), '');
  assert.equal(fmtBytes(-1), '');
});

test('the chat renders the card with a Scarica link, in both languages', () => {
  const chat = readPage();
  assert.match(chat, /r\.type === 'shared'/);
  assert.match(chat, /tab\.chat\.code\.shared\.download/);
  for (const [lang, label, dl] of [['it', 'File condiviso: {what}', 'Scarica'], ['en', 'Shared file: {what}', 'Download']]) {
    const d = JSON.parse(read(`../locales/${lang}.json`));
    assert.deepEqual(d.tab.chat.code.shared, { label, download: dl });
  }
});

test('nginx proxies the shared-file routes of a session, nothing more', () => {
  const conf = read('../nginx.conf');
  const loc = conf.match(/location ~ "\^\/assist\/v1\/\((.*)\)\$" \{/);
  const re = new RegExp('^/assist/v1/(' + loc[1] + ')$');
  for (const ok of [`/assist/v1/code/sessions/${SID}/shared`, `/assist/v1/code/sessions/${SID}/shared/0123456789ab`]) {
    assert.ok(re.test(ok), ok);
  }
  for (const no of [`/assist/v1/code/sessions/${SID}/shared/`, `/assist/v1/code/sessions/${SID}/shared/../index`,
    `/assist/v1/code/sessions/${SID}/shared/0123456789abc`, `/assist/v1/code/sessions/${SID}/shared/x/y`]) {
    assert.ok(!re.test(no), no);
  }
});
