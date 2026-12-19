// SPDX-License-Identifier: MPL-2.0
// 19/12: an ERI Code session embedded in the chat never stays on the lock + «Opening the ERI Code session…»:
// every way out of `openSession` ends in the session, or in «could not open» with Retry. Fictional data only.
import { afterEach, test } from 'node:test';
import assert from 'node:assert/strict';
import { installDomStub } from './_instance-dom.mjs';

installDomStub();
globalThis.requestAnimationFrame = globalThis.requestAnimationFrame || (f => setTimeout(f, 0));
const O = await import('../js/chat/code-ui-open.js');
const S = await import('../js/chat/code-ui-state.js');

const SID = 'c0ffee00c0ffee00c0ffee00c0ffee00';

// every test leaves no timer or stream behind (the watchdog, the stream's back-off)
afterEach(() => { O.detach(); S.M.open = null; S.M.access = 'unknown'; });

function embedOn(assist) {
  S.set_cfg({ assist, toast() {}, t: k => k, base: '/assist' });
  S.set_host({ isConnected: false, querySelector: () => null, querySelectorAll: () => [], classList: { add() {}, remove() {}, toggle() {} } });
  S.set_embed({ onChange() {}, onLeave() {}, gone: false, sid: SID });
}

test('embedded with nothing opening: «retry», not an endless «Opening…»', () => {
  embedOn(async () => ({}));
  S.M.open = null;
  const v = O.embedView();
  assert.equal(v.loading, undefined);
  assert.equal(v.failed, true);
  assert.equal(v.closedKey, 'tab.chat.code.chat.load_failed');
  assert.equal(v.canSend, false);
  O.detach();
});

test('«not configured» while embedded ends in «could not open», the embed kept for Retry', async () => {
  embedOn(async () => { throw Object.assign(new Error('x'), { status: 503, code: 'code.not_configured' }); });
  S.M.access = 'unknown';
  await O.openSession(SID);
  assert.ok(S.M.open, 'the open session is kept');
  assert.equal(S.M.open.loading, false);
  assert.equal(S.M.open.failed, true);
  assert.equal(O.embedView().closedKey, 'tab.chat.code.chat.load_failed');
  O.detach();
  S.M.open = null;
  S.M.access = 'unknown';
});

test('a session that opens normally is ready to write in', async () => {
  embedOn(async url => (url.includes('/events') ? { events: [] } : url.includes('/approvals') ? { results: [] }
    : { id: SID, status: 'idle', conversation_id: 'conv1', approvals: {} }));
  globalThis.fetch = async () => ({ ok: false });       // the live stream: not needed here
  await O.openSession(SID);
  assert.equal(S.M.open.loading, false);
  assert.equal(S.M.open.failed, undefined);
  assert.equal(O.embedView().canSend, true);
  O.detach();
  S.M.open = null;
});
