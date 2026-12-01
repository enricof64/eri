// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the app settings model (js/tabs/app-settings-model.js, SPEC §182). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as M from '../js/tabs/app-settings-model.js';

const DASH = new URL('..', import.meta.url).pathname;

test('normalizeSettings: defaults and tolerance', () => {
  for (const raw of [null, {}, { settings: null }]) {
    const v = M.normalizeSettings(raw);
    assert.deepEqual(v.settings, { wake_phrase: 'jarvis', earcon_volume: 0.35, earcon_mute_in_dnd: true,
      calls_wifi_only: true, screen_excluded_apps: [], theme: 'system', voice_offline_mode: 'auto',
      voice_offline_lang: 'auto', voice_offline_wifi_only: true, chat_focus_portrait: false,
      chat_focus_landscape: false, chat_gallery_resume_last: false, notes_text_size: 'normal',
      notes_eri_reads: true, notes_list_hidden: false });
    assert.deepEqual(v.stored, []);
    assert.deepEqual(v.choices.wake_phrase, ['jarvis', 'ehi-eri']);
    assert.equal(v.maxApps, 100);
  }
  const v = M.normalizeSettings({
    settings: { wake_phrase: 'ehi-eri', earcon_volume: 0.6, earcon_mute_in_dnd: false, calls_wifi_only: false,
      screen_excluded_apps: ['fr.lcl.*'] },
    stored: ['wake_phrase'], choices: { wake_phrase: ['jarvis', 'ehi-eri'] }, limits: { screen_excluded_apps: 50 },
    devices: [{ id: 'dev-1' }, null, { label: 'no id' }],
  });
  assert.equal(v.settings.wake_phrase, 'ehi-eri');
  assert.equal(v.settings.earcon_volume, 0.6);
  assert.equal(v.settings.earcon_mute_in_dnd, false);
  assert.equal(v.settings.calls_wifi_only, false);
  assert.deepEqual(v.settings.screen_excluded_apps, ['fr.lcl.*']);
  assert.equal(v.maxApps, 50);
  assert.equal(v.devices.length, 1);
  // unknown phrase / out-of-range volume → defaults
  const bad = M.normalizeSettings({ settings: { wake_phrase: 'computer', earcon_volume: 7 } });
  assert.equal(bad.settings.wake_phrase, 'jarvis');
  assert.equal(bad.settings.earcon_volume, 0.35);
});

test('volumePercent clamps and rounds', () => {
  assert.equal(M.volumePercent(0.35), 35);
  assert.equal(M.volumePercent(2), 100);
  assert.equal(M.volumePercent(-1), 0);
  assert.equal(M.volumePercent('x'), 0);
});

test('normalizePattern follows the phone (ExcludedApps.normalizePattern)', () => {
  assert.equal(M.normalizePattern(' FR.LCL.* '), 'fr.lcl.*');
  assert.equal(M.normalizePattern('*keepass*'), '*keepass*');
  assert.equal(M.normalizePattern('com.example app'), 'com.exampleapp');
  assert.equal(M.normalizePattern('*'), null);
  assert.equal(M.normalizePattern(''), null);
  assert.equal(M.normalizePattern('fr.lcl/../x'), null);
  assert.equal(M.normalizePattern('a'.repeat(121)), null);
});

test('parseApps: lines and commas, duplicates dropped, invalid reported, limit', () => {
  assert.deepEqual(M.parseApps('fr.lcl.*\n*keepass*, fr.lcl.*\n\n'), { apps: ['fr.lcl.*', '*keepass*'], invalid: [] });
  assert.deepEqual(M.parseApps('ok.app\n*\nbad/x'), { apps: ['ok.app'], invalid: ['*', 'bad/x'] });
  const many = Array.from({ length: 3 }, (_, i) => `com.example.a${i}`).join('\n');
  assert.deepEqual(M.parseApps(many, 2).invalid, ['> 2']);
});

test('settingsPatch: one field, real JSON types', () => {
  assert.deepEqual(M.settingsPatch('earcon_volume', '60'), { earcon_volume: 0.6 });
  assert.deepEqual(M.settingsPatch('earcon_volume', '150'), { earcon_volume: 1 });
  assert.deepEqual(M.settingsPatch('earcon_mute_in_dnd', false), { earcon_mute_in_dnd: false });
  assert.deepEqual(M.settingsPatch('calls_wifi_only', true), { calls_wifi_only: true });
  assert.deepEqual(M.settingsPatch('wake_phrase', 'ehi-eri'), { wake_phrase: 'ehi-eri' });
  assert.deepEqual(M.settingsPatch('screen_excluded_apps', 'a.b\nc.d'), { screen_excluded_apps: ['a.b', 'c.d'] });
  assert.deepEqual(M.settingsPatch('screen_excluded_apps', []), { screen_excluded_apps: [] });
  assert.throws(() => M.settingsPatch('nope', 1));
});

test('deviceRows: newest first, known keys first in order, unknown keys after', () => {
  const rows = M.deviceRows([
    { id: 'old', label: 'Tablet', updated_at: 10, local: { zeta: 1, calls_import: false, wake_word_on: true } },
    { id: 'new', label: 'Phone', app: 'brain', updated_at: 20 },
  ]);
  assert.deepEqual(rows.map(r => r.id), ['new', 'old']);
  assert.deepEqual(rows[1].items.map(i => i.key), ['wake_word_on', 'calls_import', 'zeta']);
  assert.deepEqual(rows[0].items, []);
});

test('every label the page uses exists in both catalogues', () => {
  const it = JSON.parse(readFileSync(DASH + 'locales/it.json', 'utf8')).tab.sistema;
  const en = JSON.parse(readFileSync(DASH + 'locales/en.json', 'utf8')).tab.sistema;
  for (const cat of [it, en]) {
    assert.ok(cat.section.telefono);
    for (const k of M.DEVICE_KEYS) assert.ok(cat.appset.devices.key[k], k);
    for (const w of ['jarvis', 'ehi-eri']) assert.ok(cat.appset.wake[w], w);
  }
  const src = readFileSync(DASH + 'js/tabs/app-settings.js', 'utf8');
  const keys = [...src.matchAll(/t\('tab\.sistema\.appset\.([a-z_.]+)'/g)].map(m => m[1]);
  assert.ok(keys.length > 10);
  for (const cat of [it, en]) {
    for (const k of keys) assert.ok(k.split('.').reduce((o, p) => o?.[p], cat.appset) !== undefined, k);
  }
});

test('§182.5: the other apps\' fields normalized and patched', () => {
  const v = M.normalizeSettings({
    settings: { theme: 'dark', voice_offline_mode: 'private', voice_offline_lang: 'fr', voice_offline_wifi_only: false,
      chat_focus_portrait: true, chat_gallery_resume_last: true, notes_text_size: 'large', notes_eri_reads: false,
      notes_list_hidden: 'yes' },
    choices: { theme: ['system', 'light', 'dark'] },
  });
  assert.equal(v.settings.theme, 'dark');
  assert.equal(v.settings.voice_offline_mode, 'private');
  assert.equal(v.settings.voice_offline_lang, 'fr');
  assert.equal(v.settings.voice_offline_wifi_only, false);
  assert.equal(v.settings.chat_focus_portrait, true);
  assert.equal(v.settings.chat_focus_landscape, false);
  assert.equal(v.settings.chat_gallery_resume_last, true);
  assert.equal(v.settings.notes_text_size, 'large');
  assert.equal(v.settings.notes_eri_reads, false);
  assert.equal(v.settings.notes_list_hidden, false);         // not a boolean → default
  assert.deepEqual(v.choices.notes_text_size, ['normal', 'small', 'large']);
  assert.equal(M.normalizeSettings({ settings: { theme: 'neon' } }).settings.theme, 'system');
  assert.deepEqual(M.settingsPatch('theme', 'light'), { theme: 'light' });
  assert.deepEqual(M.settingsPatch('notes_list_hidden', true), { notes_list_hidden: true });
  assert.deepEqual(M.settingsPatch('voice_offline_wifi_only', 'on'), { voice_offline_wifi_only: false });
});
