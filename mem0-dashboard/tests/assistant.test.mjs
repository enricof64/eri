import test from 'node:test';
import assert from 'node:assert/strict';
import { dockSystemPrompt, voiceSystemPrompt, voiceChatTts, DEFAULT_ASSISTANT_NAME } from '../js/assistant.js';

test('prompts carry the configured name, never a hard-coded one', () => {
  assert.match(dockSystemPrompt('Nova'), /^Sei Nova, /);
  assert.match(voiceSystemPrompt('Nova'), /^Sei Nova, /);
  assert.doesNotMatch(dockSystemPrompt('Nova') + voiceSystemPrompt('Nova'), /Jarvis/);
  assert.equal(DEFAULT_ASSISTANT_NAME, 'ERI');
});

test('voice chat TTS comes from runtime config with neutral fallbacks', () => {
  assert.deepEqual(voiceChatTts(undefined), { model: 'tts-1', voice: 'alloy' });
  assert.deepEqual(voiceChatTts({ voiceChatVoice: ' giovanni ', voiceChatModel: '' }),
    { model: 'tts-1', voice: 'giovanni' });
});
