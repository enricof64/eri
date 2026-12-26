// SPDX-License-Identifier: MPL-2.0
// The composer's idle orb opens the voice chat; a microphone failure gets a clear message.
import './_i18n-stub.mjs';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';

const { micErrorKey } = await import('../js/voice-chat.js');

test('micErrorKey maps browser errors to a message key', () => {
  assert.equal(micErrorKey({ name: 'NotAllowedError' }), 'voice.err.denied');
  assert.equal(micErrorKey({ name: 'NotFoundError' }), 'voice.err.nomic');
  assert.equal(micErrorKey({ name: 'NotReadableError' }), 'voice.err.busy');
  assert.equal(micErrorKey(new Error('x')), 'voice.err.generic');
  assert.equal(micErrorKey(null), 'voice.err.generic');
});

test('voice strings exist in both languages and never say Tailscale', () => {
  for (const l of ['en', 'it']) {
    const j = JSON.parse(readFileSync(new URL(`../locales/${l}.json`, import.meta.url), 'utf8'));
    for (const k of ['tab.chat.voice.start', 'voice.err.denied', 'voice.err.nomic', 'voice.err.busy', 'voice.err.insecure', 'voice.err.generic'])
      { const v = k.split('.').reduce((o, p) => (o == null ? o : o[p]), j); assert.ok(typeof v === 'string' && !/tailscale/i.test(v), `${l}:${k}`); }
  }
});

test('the composer: empty submit via the orb opens voice, Enter on an empty field does not', () => {
  const src = readdirSync(new URL('../js/chat/page/', import.meta.url)).map(f => readFileSync(new URL(`../js/chat/page/${f}`, import.meta.url), 'utf8')).join('\n');
  assert.match(src, /e\.submitter && e\.submitter\.classList\.contains\('chat-send'\)[^\n]*openVoice\(\)/);
  assert.match(src, /import\('\.\.\/\.\.\/voice-chat\.js'\)/);
  assert.doesNotMatch(src, /<select class="chat-model-pick chat-reason-pick\$\{cur/);   // the chat's reasoning picker is the menu
});
