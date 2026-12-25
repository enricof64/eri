// SPDX-License-Identifier: MPL-2.0
// t() fills {assistantName}: default is byte-identical to the old literal 'ERI',
// a chosen name is cleaned and bidi-isolated, an explicit var wins, and the
// catalogs of the speaker-voice keys really carry the placeholder.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const cat = { 'x.listening': '{assistantName} is listening', 'x.plain': 'Open ERI Brain', 'x.mix': '{assistantName} and {n} things' };
const stub = (k, v) => Object.defineProperty(globalThis, k, { value: v, configurable: true, writable: true });
stub('document', { documentElement: {}, querySelectorAll: () => [] });
stub('navigator', { language: 'en', languages: ['en'] });
stub('localStorage', { getItem: () => null, setItem() {} });
stub('fetch', async () => ({ ok: true, json: async () => cat }));
const { t, setAssistantName, cleanAssistantName, DEFAULT_ASSISTANT_NAME } = await import('../js/i18n.js');

test('default: byte-identical to the old hand-written ERI', () => {
  assert.equal(DEFAULT_ASSISTANT_NAME, 'ERI');
  assert.equal(t('x.listening'), 'ERI is listening');
  assert.equal(t('x.mix', { n: 3 }), 'ERI and 3 things');
  assert.equal(t('x.plain'), 'Open ERI Brain');
});

test('a chosen name fills the placeholder, isolated for bidi', () => {
  setAssistantName('Nova');
  assert.equal(t('x.listening'), '⁨Nova⁩ is listening');
  assert.equal(t('x.mix', { n: 1 }), '⁨Nova⁩ and 1 things');
  assert.equal(t('x.plain'), 'Open ERI Brain'); // module names never change
});

test('an explicit var wins, and the name is not interpolated twice', () => {
  setAssistantName('Luna');
  assert.equal(t('x.listening', { assistantName: 'Mia' }), 'Mia is listening');
  setAssistantName('{n}'); // braces are not in the alphabet: dropped, never re-interpolated
  assert.equal(t('x.mix', { n: 7 }), '\u2068n\u2069 and 7 things');
  setAssistantName('{{}}');
  assert.equal(t('x.mix', { n: 7 }), 'ERI and 7 things'); // nothing valid left -> default
});

test('cleaning mirrors the server alphabet', () => {
  assert.equal(cleanAssistantName("  Dall'Ora-2 "), "Dall'Ora-2");
  assert.equal(cleanAssistantName('<b>Nova</b>'), 'bNovab');
  assert.equal(cleanAssistantName('‮evoN'), 'evoN');
  assert.equal(cleanAssistantName('123'), '');
  assert.equal(cleanAssistantName(null), '');
  setAssistantName('');
  assert.equal(t('x.listening'), 'ERI is listening');
});

test('real catalogs: every speaker key carries the placeholder in en and it', () => {
  const man = JSON.parse(readFileSync(join(here, '..', '..', 'i18n', 'assistant-name.json'), 'utf8'));
  for (const lang of ['en', 'it']) {
    const flat = {};
    (function walk(o, p) { for (const [k, v] of Object.entries(o)) { const key = p ? p + '.' + k : k; if (v && typeof v === 'object') walk(v, key); else flat[key] = v; } })(
      JSON.parse(readFileSync(join(here, '..', 'locales', lang + '.json'), 'utf8')), '');
    const have = new Set(Object.keys(flat));
    for (const k of man.speakerKeys) {
      // keys with a literal dot are stored escaped in the manifest
      const key = k.replace(/\\\./g, '.');
      if (!have.has(key)) continue;
      assert.match(flat[key], /\{assistantName\}/, `${lang} ${k}`);
    }
  }
});

test('first render: the name is asked in parallel with the catalog; failure keeps ERI', async () => {
  const isMe = (u) => String(u).includes('/assist/v1/me');
  stub('fetch', async (u) => (isMe(u) ? { ok: true, json: async () => ({ assistant_name: 'Luna' }) } : { ok: true, json: async () => cat }));
  const a = await import('../js/i18n.js?with-name');
  assert.equal(a.t('x.listening'), '⁨Luna⁩ is listening');
  stub('fetch', async (u) => { if (isMe(u)) throw new Error('offline'); return { ok: true, json: async () => cat }; });
  const b = await import('../js/i18n.js?offline');
  assert.equal(b.t('x.listening'), 'ERI is listening');
  stub('fetch', async (u) => (isMe(u) ? { ok: false, status: 401, json: async () => ({}) } : { ok: true, json: async () => cat }));
  const c = await import('../js/i18n.js?signed-out');
  assert.equal(c.t('x.listening'), 'ERI is listening');
});
