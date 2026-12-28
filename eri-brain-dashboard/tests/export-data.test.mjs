// SPDX-License-Identifier: MPL-2.0
// Impostazioni → Memoria → Esporta i miei dati: the pure rules and the keys the screen uses.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { exportErrorKey, fileName, sizeText, KNOWN_CODES } from '../js/settings/export-data-model.js';

test('exportErrorKey: the server codes, a lost session, anything else', () => {
  assert.equal(exportErrorKey('export.not_self', 403), 'error.export.not_self');
  assert.equal(exportErrorKey('', 403), 'tab.sistema.mydata.signin');
  assert.equal(exportErrorKey('', 401), 'tab.sistema.mydata.signin');
  assert.equal(exportErrorKey('', 500), '');
  assert.equal(exportErrorKey('export.unknown', 500), '');
});

test('fileName: from the header when it is a plain zip name, never a path', () => {
  const d = new Date('2026-12-28T10:00:00Z');
  assert.equal(fileName('attachment; filename="eri-export-20261228.zip"', d), 'eri-export-20261228.zip');
  assert.equal(fileName('attachment; filename="../../x.zip"', d), 'eri-export-20261228.zip');
  assert.equal(fileName('attachment; filename="a.html"', d), 'eri-export-20261228.zip');
  assert.equal(fileName(null, d), 'eri-export-20261228.zip');
});

test('sizeText', () => {
  assert.equal(sizeText(0), ''); assert.equal(sizeText('x'), '');
  assert.equal(sizeText(900), '900 B'); assert.equal(sizeText(2048), '2 KB'); assert.equal(sizeText(1572864), '1.5 MB');
});

test('the codes match the server and every key exists in en and it', () => {
  const srv = readFileSync(new URL('../../eri-brain-api/brain_api/export.py', import.meta.url), 'utf8');
  for (const c of KNOWN_CODES) assert.ok(srv.includes(`"${c}"`), c);
  assert.match(srv, /@router\.get\("\/v1\/me\/export"\)/);
  const src = readFileSync(new URL('../js/settings/export-data.js', import.meta.url), 'utf8');
  const used = new Set([...src.matchAll(/tab\.sistema\.mydata\.[a-z_]+/g)].map(m => m[0]));
  used.add('tab.sistema.mydata.signin');   // named in the model
  for (const lang of ['en', 'it']) {
    const web = JSON.parse(readFileSync(new URL(`../../i18n/src/${lang}/web.json`, import.meta.url), 'utf8'));
    const err = JSON.parse(readFileSync(new URL(`../../i18n/src/${lang}/errors.json`, import.meta.url), 'utf8'));
    for (const k of used) assert.ok(k in web, `${lang}: ${k}`);
    for (const c of KNOWN_CODES) assert.ok(`error.${c}` in err, `${lang}: error.${c}`);
  }
});
