// SPDX-License-Identifier: AGPL-3.0-only
// Chat composer dictation (js/chat/dictation.js). Same mic-permission trap as
// voice-chat.test.mjs: stopping while getUserMedia is still pending must not
// leave the microphone open.
import test from 'node:test';
import assert from 'node:assert/strict';

const setNavigator = v => Object.defineProperty(globalThis, 'navigator', { value: v, configurable: true, writable: true });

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
  const mic = pendingMic();
  const { DictationRecorder } = await import('../js/chat/dictation.js');
  const states = [];
  const rec = new DictationRecorder({ onState: s => states.push(s) });
  const started = rec.start();
  await new Promise(r => setTimeout(r, 0));   // now waiting on the permission
  rec.destroy();                              // the composer is torn down
  mic.grant();                                // ...and only then the permission arrives
  await started;
  assert.deepEqual(mic.stopped, ['mic'], 'the late stream must be stopped');
  assert.ok(!states.includes('recording'), 'a destroyed recorder never starts recording');
});

test('stop() tapped while still awaiting the permission cancels once it resolves', async () => {
  const mic = pendingMic();
  const { DictationRecorder } = await import('../js/chat/dictation.js');
  const states = [];
  const rec = new DictationRecorder({ onState: s => states.push(s) });
  const started = rec.start();
  await new Promise(r => setTimeout(r, 0));
  rec.stop();                                 // tapped again before the prompt was answered
  mic.grant();
  await started;
  assert.deepEqual(mic.stopped, ['mic']);
  assert.ok(!states.includes('recording'));
});

test('a recorder destroyed before start() never asks for the mic', async () => {
  let asked = false;
  setNavigator({ mediaDevices: { getUserMedia: async () => { asked = true; return { getTracks: () => [] }; } } });
  const { DictationRecorder } = await import('../js/chat/dictation.js');
  const rec = new DictationRecorder({});
  rec.destroy();
  await rec.start();
  assert.equal(asked, false);
});

test('getUserMedia rejecting (permission denied) reports an error, not a throw', async () => {
  setNavigator({ mediaDevices: { getUserMedia: async () => { throw new Error('denied'); } } });
  const { DictationRecorder } = await import('../js/chat/dictation.js');
  let err = null;
  const rec = new DictationRecorder({ onError: e => { err = e; } });
  await rec.start();
  assert.equal(err?.message, 'denied');
  assert.equal(rec.state, 'idle');
});
