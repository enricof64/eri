// SPDX-License-Identifier: MPL-2.0
// Impostazioni → Chat → Cronologia: the pure rules (retention field, import file check, counts, file name).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { exportFileName, importCounts, normalizeSettings, parseRetention, readImport, MAX_DAYS } from '../js/settings/history-settings-model.js';

test('normalizeSettings: custom, default and garbage', () => {
  assert.deepEqual(normalizeSettings({ retention_days: 30, retention_days_default: 90, retention_days_custom: 30 }), { days: 30, defaultDays: 90, custom: true });
  assert.deepEqual(normalizeSettings({ retention_days: 90, retention_days_default: 90, retention_days_custom: null }), { days: 90, defaultDays: 90, custom: false });
  assert.deepEqual(normalizeSettings(null), { days: 0, defaultDays: 0, custom: false });
  assert.equal(normalizeSettings({ retention_days_custom: 0 }).custom, true);      // 0 = forever is a choice too
});

test('parseRetention: empty = default, 0 = forever, bounds, junk', () => {
  assert.deepEqual(parseRetention(''), { ok: true, value: null });
  assert.deepEqual(parseRetention('0'), { ok: true, value: 0 });
  assert.deepEqual(parseRetention(' 45 '), { ok: true, value: 45 });
  assert.deepEqual(parseRetention('1,5'), { ok: true, value: 1.5 });
  assert.equal(parseRetention(String(MAX_DAYS)).ok, true);
  assert.equal(parseRetention(String(MAX_DAYS + 1)).ok, false);
  for (const bad of ['-1', 'abc', '1e3', '12345678']) assert.equal(parseRetention(bad).ok, false, bad);
});

test('readImport: accepts an export and a single conversation, refuses the rest with a reason', () => {
  const doc = { format: 'brain-assist.history', version: 1, conversations: [{ conversation: {}, messages: [{ role: 'user', content: 'Hello Nova' }] }], projects: [] };
  const r = readImport(JSON.stringify(doc));
  assert.equal(r.ok, true); assert.equal(r.conversations, 1);
  assert.equal(readImport(JSON.stringify({ conversation: { id: 'c1' }, messages: [{ role: 'user', content: 'x' }] })).conversations, 1);
  assert.equal(readImport('not json').reason, 'json');
  assert.equal(readImport('[1]').reason, 'format');
  assert.equal(readImport('{"a":1}').reason, 'format');
  assert.equal(readImport(JSON.stringify({ ...doc, version: 2 })).reason, 'version');
  assert.equal(readImport(JSON.stringify({ ...doc, conversations: [] })).reason, 'empty');
  assert.equal(readImport(JSON.stringify({ conversation: {}, messages: [] })).reason, 'empty');
});

test('importCounts and exportFileName', () => {
  assert.deepEqual(importCounts({ projects: 2, conversations: 3.9, messages: -1 }), { projects: 2, conversations: 3, messages: 0 });
  assert.deepEqual(importCounts(null), { projects: 0, conversations: 0, messages: 0 });
  assert.equal(exportFileName(new Date('2026-12-28T10:00:00Z')), 'history-20261228.json');
});

test('the constants match the server (history/service.py) and every key the screen uses exists in both languages', () => {
  const svc = readFileSync(new URL('../../brain-assist/assist/history/service.py', import.meta.url), 'utf8');
  assert.match(svc, /EXPORT_FORMAT = "brain-assist\.history"/);
  assert.match(svc, /EXPORT_VERSION = 1/);
  const src = readFileSync(new URL('../js/settings/history-settings.js', import.meta.url), 'utf8');
  const used = new Set([...src.matchAll(/tab\.sistema\.history\.[a-z_]+/g)].map(m => m[0]));
  used.delete('tab.sistema.history.bad_');
  for (const r of ['json', 'format', 'version', 'empty']) used.add(`tab.sistema.history.bad_${r}`);
  for (const lang of ['en', 'it']) {
    const web = JSON.parse(readFileSync(new URL(`../../i18n/src/${lang}/web.json`, import.meta.url), 'utf8'));
    for (const k of used) assert.ok(k in web, `${lang}: ${k}`);
  }
});
