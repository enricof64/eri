// SPDX-License-Identifier: AGPL-3.0-only
// «Google Drive» block of «Connect Google» (SPEC §862): pure rules, strings in en and it, the card is wired.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import * as M from '../js/tabs/google-drive-model.js';

const DASH = join(dirname(fileURLToPath(import.meta.url)), '..');
const FID = 'FoLdEr1234567890abc';

test('mode: off until Drive is allowed, reconnect wins', () => {
  assert.equal(M.driveMode({ drive: { allowed: true } }), 'on');
  assert.equal(M.driveMode({ drive: { allowed: false, enabled: false } }), 'off');
  assert.equal(M.driveMode({}), 'off');
  assert.equal(M.driveMode({ needs_reauth: true, drive: { allowed: true } }), 'reconnect');
  assert.equal(M.driveMode(null), 'reconnect');
});

test('folder status is honest: never, ok, error, needs_reauth', () => {
  assert.deepEqual(M.folderStatus({}), { key: 'never', tone: '' });
  assert.equal(M.folderStatus({ state: 'ok' }).tone, 'ok');
  assert.equal(M.folderStatus({ state: 'error' }).tone, 'warn');
  assert.equal(M.folderStatus({ state: 'needs_reauth' }).key, 'needs_reauth');
});

test('a folder reference is an id or a Drive link, nothing else', () => {
  assert.equal(M.folderRef(FID), FID);
  assert.equal(M.folderRef(` https://drive.google.com/drive/folders/${FID}?usp=sharing `), `https://drive.google.com/drive/folders/${FID}?usp=sharing`);
  assert.equal(M.folderRef(`https://drive.google.com/open?id=${FID}`).length > 0, true);
  for (const bad of ['', 'x', 'https://evil.example/drive/folders/' + FID, 'http://drive.google.com/drive/folders/' + FID,
    "abc' or '1'='1", 'https://drive.google.com/drive/my-drive']) assert.equal(M.folderRef(bad), '', bad);
});

test('project slug: empty is fine, lower-cased, invalid is null', () => {
  assert.equal(M.projectSlug(''), '');
  assert.equal(M.projectSlug(' Launch '), 'launch');
  assert.equal(M.projectSlug('a b'), null);
  assert.equal(M.projectSlug('../x'), null);
});

test('every string of the block exists in en and it, and the account card mounts the block', () => {
  for (const lang of ['en', 'it']) {
    const d = JSON.parse(readFileSync(join(DASH, `locales/${lang}.json`), 'utf8')).tab.sistema.google.drive;
    const src = readFileSync(join(DASH, 'js/tabs/google-drive.js'), 'utf8');
    for (const m of src.matchAll(/k\('([a-z_.]+)'\)/g)) {
      const v = m[1].split('.').reduce((o, p) => (o || {})[p], d);
      assert.ok(typeof v === 'string' && v, `${lang}: ${m[1]}`);
    }
    for (const s of ['never', 'ok', 'error', 'needs_reauth']) assert.ok(d.status[s], `${lang} status ${s}`);
  }
  const gc = readFileSync(join(DASH, 'js/tabs/google-connect.js'), 'utf8');
  assert.ok(gc.includes('driveBlockHtml(acc)') && gc.includes('mountDrive('));
});
