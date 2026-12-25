// SPDX-License-Identifier: MPL-2.0
import './_i18n-stub.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import { dockSystemPrompt, voiceSystemPrompt, voiceChatTts, DEFAULT_ASSISTANT_NAME } from '../js/assistant.js';

test('prompts carry the configured name, never a hard-coded one', () => {
  assert.match(dockSystemPrompt('Nova'), /^You are Nova, /);
  assert.match(voiceSystemPrompt('Nova'), /^You are Nova, /);
  assert.doesNotMatch(dockSystemPrompt('Nova') + voiceSystemPrompt('Nova'), /Jarvis/);
  assert.equal(DEFAULT_ASSISTANT_NAME, 'ERI');
});

test('voice chat TTS comes from runtime config with neutral fallbacks', () => {
  assert.deepEqual(voiceChatTts(undefined), { model: 'tts-1', voice: 'alloy' });
  assert.deepEqual(voiceChatTts({ voiceChatVoice: ' giovanni ', voiceChatModel: '' }),
    { model: 'tts-1', voice: 'giovanni' });
});

test('the answer language follows the locale, not the language of the prompt', () => {
  assert.match(voiceSystemPrompt('Nova', 'it'), /Reply in Italian/);
  assert.match(voiceSystemPrompt('Nova', 'en'), /Reply in English/);
  assert.match(voiceSystemPrompt('Nova'), /Reply in the user's language/);
  assert.match(dockSystemPrompt('Nova', 'it'), /use Italian/);
  assert.doesNotMatch(dockSystemPrompt('Nova', 'it') + voiceSystemPrompt('Nova', 'it'), /\b(Sei|Rispondi)\b/);
});

test('the name is cleaned on read and isolated for display (invented names)', async () => {
  const { cleanName, isolateName } = await import('../js/assistant.js');
  assert.equal(cleanName('  Luna  '), 'Luna');
  assert.equal(cleanName(undefined), 'ERI');
  assert.equal(cleanName('‮ ⁦'), 'ERI');
  assert.equal(cleanName('Lu‮na\n'), 'Luna');
  assert.equal(cleanName('x'.repeat(80)).length, 40);
  assert.equal(isolateName('Nova'), '⁨Nova⁩');
});
