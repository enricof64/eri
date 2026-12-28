// SPDX-License-Identifier: MPL-2.0
// Video calls in the Messages tab: the pure part (messaggi-video-model.js).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createBody, errorKey, keyOf, recordAction, LinkMemory, DEFAULT_MINUTES } from '../js/tabs/messaggi-video-model.js';

test('the form becomes the agreed body: e2ee explicit, optional fields only when chosen', () => {
  assert.deepEqual(createBody({}), { ttl_s: DEFAULT_MINUTES * 60, e2ee: true, lobby: false, recording: 'off' });
  const b = createBody({ title: '  Standup ', minutes: '30', password: 'open-sesame', lobby: true, e2ee: false, recording: true });
  assert.deepEqual(b, { ttl_s: 1800, e2ee: false, lobby: true, recording: 'host', title: 'Standup', password: 'open-sesame' });
  assert.equal(createBody({ minutes: 99999 }).ttl_s, 24 * 3600);
  assert.equal(createBody({ minutes: -5 }).ttl_s, 60);
});

test('error codes map to catalogue keys', () => {
  assert.equal(errorKey('video.off'), 'tab.messaggi.video.not_ready');
  assert.equal(errorKey('video.rate_limited'), 'tab.messaggi.video.e_rate');
  assert.equal(errorKey('video.too_many_active'), 'tab.messaggi.video.e_active');
  assert.equal(errorKey('x'), 'tab.messaggi.video.error');
});

test('the key is read from the fragment and kept only in memory', () => {
  assert.equal(keyOf('https://calls.example.org/c/vc_x?t=abc#KEY123'), 'KEY123');
  assert.equal(keyOf('https://calls.example.org/c/vc_x?t=abc'), '');
  const m = new LinkMemory();
  m.remember({ call_id: 'vc_1', guest_url: 'https://calls.example.org/c/vc_1?t=g#K', host_url: 'https://calls.example.org/c/vc_1?t=h#K' });
  assert.equal(m.key('vc_1'), 'K');
  m.setGuest('vc_1', 'https://calls.example.org/c/vc_1?t=g2#K');
  assert.match(m.guest('vc_1'), /t=g2/);
  m.forget('vc_1');
  assert.equal(m.guest('vc_1'), '');
  assert.equal(m.key('vc_9'), '');
});

test('the record button exists only for a call made for recording, and flips with its state', () => {
  assert.equal(recordAction({ features: { recording: 'off' }, recording_state: 'idle' }), null);
  assert.equal(recordAction({ features: { recording: 'host' }, recording_state: 'idle' }), 'start');
  assert.equal(recordAction({ features: { recording: 'host' }, recording_state: 'recording' }), 'stop');
  assert.equal(errorKey('video.recorder_unavailable'), 'tab.messaggi.video.e_recorder');
});
