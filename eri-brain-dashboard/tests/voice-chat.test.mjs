// SPDX-License-Identifier: MPL-2.0
// Voice chat: closing the overlay while the mic permission prompt is still
// pending must not leave the microphone open (report-2 #8).
import './_i18n-stub.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';

const setNavigator = v => Object.defineProperty(globalThis, 'navigator', { value: v, configurable: true, writable: true });

function fakeAudio() {
  globalThis.window = globalThis.window || {};
  window.AudioContext = class {
    async resume() {}
    async close() { this.closed = true; }
    createMediaStreamSource() { return { connect() {} }; }
    createAnalyser() { return { fftSize: 0 }; }
  };
}

function pendingMic() {
  const stopped = [];
  let resolve;
  const track = { stop: () => stopped.push('mic') };
  setNavigator({ mediaDevices: {
    getUserMedia: () => new Promise(r => { resolve = () => r({ getTracks: () => [track] }); }),
  } });
  return { stopped, grant: () => resolve() };
}

test('destroy() while getUserMedia is pending stops the tracks once granted', async () => {
  fakeAudio();
  const mic = pendingMic();
  const { VoiceSession } = await import('../js/voice-chat.js');
  const s = new VoiceSession({ querySelector: () => null });
  let listened = false;
  s.listen = () => { listened = true; };
  const started = s.start();
  await new Promise(r => setTimeout(r, 0));   // now waiting on the permission
  s.destroy();                                // the user closes the overlay
  mic.grant();                                // ...and only then allows the mic
  await started.catch(() => {});
  assert.deepEqual(mic.stopped, ['mic'], 'the late stream must be stopped');
  assert.equal(listened, false, 'a destroyed session never starts listening');
});

test('a session destroyed before start() never asks for the mic', async () => {
  fakeAudio();
  let asked = false;
  setNavigator({ mediaDevices: { getUserMedia: async () => { asked = true; return { getTracks: () => [] }; } } });
  const { VoiceSession } = await import('../js/voice-chat.js');
  const s = new VoiceSession({ querySelector: () => null });
  s.destroy();
  await s.start().catch(() => {});
  assert.equal(asked, false);
});
