// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §253: the mirrored CLI sessions in the dashboard (js/chat/code-cli.js). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { isCli, cliMeta, cliBadge, transcriptHtml } from '../js/chat/code-cli.js';
import { queriSvg } from '../js/chat/queri.js';

const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
const t = (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k);

test('a row is a CLI row only by origin', () => {
  assert.equal(isCli({ origin: 'cli' }), true);
  assert.equal(isCli({ id: 'abc' }), false);
  assert.equal(isCli(null), false);
});

test('the meta line names the folder and the machine', () => {
  assert.match(cliMeta({ path: '~/proj', machine: 'mac' }, t, '5 min'), /~\/proj.*mac.*5 min/);
});

test('a transcript with hostile text comes out escaped, never as markup', () => {
  const evil = '<img src=x onerror=alert(1)>';
  const html = transcriptHtml([
    { kind: 'message', body: { role: 'user', text: evil } },
    { kind: 'tool_call', body: { tool: evil, args: { command: evil } } },
    { kind: 'tool_result', body: { tool: 'bash', ok: false, text: `</pre><script>alert(1)</script>${evil}` } },
    { kind: 'model', body: { model: evil } },
  ], t, esc);
  assert.ok(!/<img|<script/i.test(html));
  assert.match(html, /&lt;img/);
});

test('an empty transcript says so', () => {
  assert.match(transcriptHtml([], t, esc), /tab\.chat\.code\.cli\.empty/);
});

test('the badge is the one QuERI, labelled and titled «ERI CLI · machine», the machine escaped', () => {
  const html = cliBadge({ machine: 'mac' }, t, esc, queriSvg());
  assert.match(html, /class="code-cli-badge"/);
  assert.match(html, /aria-label="tab\.chat\.code\.cli\.badge:\{&quot;machine&quot;:&quot;mac&quot;\}"/);
  assert.ok(html.includes(queriSvg()), 'the dashboard\'s QuERI, not a copy');
  assert.match(cliBadge({}, t, esc, '<svg/>'), /title="tab\.chat\.code\.cli\.badge_nomachine"/);
  const evil = cliBadge({ machine: '"><img src=x onerror=alert(1)>' }, t, esc, '<svg/>');
  assert.ok(!/<img/i.test(evil));
});

// SPEC §580: the remote composer (viewer of a mirrored session). Fictional data only.
import { remoteView, remoteHtml, remoteStatus, newNonce, MODES, AUTO_MODES, stateKey, promptBody, interruptBody, modeBody, answerBody, requestsHtml, parseFrame } from '../js/chat/code-cli.js';

const SESSION = { id: 'cli-aaaaaaaaaaaaaaaaaaaaaaaa', machine: 'mac' };
const CONF = { enabled: true, web_sender: true };
const M = (o = {}) => ({ id: 'm_' + 'a'.repeat(20), name: 'mac', armed: true, revoked: false, online: true, session: SESSION.id, ...o });

test('no composer unless the server enables remote control and knows a machine for this session', () => {
  assert.equal(remoteView(null, [M()], SESSION).state, 'off');
  assert.equal(remoteView({ enabled: false }, [M()], SESSION).state, 'off');
  assert.equal(remoteView(CONF, [], SESSION).state, 'off');
  assert.equal(remoteHtml({ state: 'off' }, t, esc), '');
});

test('the composer shows only for an online, armed machine whose live session is this one, and a web login', () => {
  assert.equal(remoteView(CONF, [M()], SESSION).state, 'ready');
  assert.equal(remoteView(CONF, [M({ online: false })], SESSION).state, 'offline');
  assert.equal(remoteView(CONF, [M({ armed: false })], SESSION).state, 'not_enabled');
  assert.equal(remoteView(CONF, [M({ revoked: true })], SESSION).state, 'not_enabled');
  assert.equal(remoteView(CONF, [M({ session: 'cli-bbbbbbbbbbbbbbbbbbbbbbbb' })], SESSION).state, 'off');
  assert.equal(remoteView(CONF, [M({ session: '' })], SESSION).state, 'notlive');
  assert.equal(remoteView({ ...CONF, web_sender: false }, [M()], SESSION).state, 'login');
  for (const st of ['offline', 'not_enabled', 'login', 'notlive']) {
    const html = remoteHtml({ state: st, machine: M() }, t, esc);
    assert.ok(!/<textarea|<form/.test(html), st);
  }
});

test('a machine on the old protocol gets the read-only composer: no mode control, no Stop, and the machine name escaped', () => {
  const evil = '<img src=x onerror=alert(1)>';
  const html = remoteHtml({ state: 'ready', machine: M({ name: evil, read_only: true }) }, t, esc, { status: 'accepted' });
  assert.match(html, /data-code-form="cli-remote"/);
  assert.match(html, /remote\.banner/);
  assert.ok(!/data-code-cli-(mode|stop)/.test(html));
  assert.ok(!/<img/.test(html));
  assert.ok(!/name="(mode|command|tool|access)"/.test(html));
  assert.match(html, /status_accepted/);
});

test('an unknown status from the server shows nothing; a nonce is 8-40 safe characters', () => {
  assert.equal(remoteStatus({ status: '<script>' }, t), '');
  assert.equal(remoteStatus(null, t), '');
  const n = newNonce();
  assert.match(n, /^[A-Za-z0-9]{8,40}$/);
  assert.notEqual(newNonce(), newNonce());
});

// SPEC §771: the session is driven like an ERI Code chat.
const DRIVEN = M({ read_only: false, state: 'idle', mode: 'plan' });

test('an own app (can_drive) may send even when it is not the web login', () => {
  assert.equal(remoteView({ enabled: true, web_sender: false, can_drive: true }, [M()], SESSION).state, 'ready');
  assert.equal(remoteView({ enabled: true, web_sender: true, can_drive: false }, [M()], SESSION).state, 'login');
});

test('a driven machine shows the state chip, ERI Code\'s four modes with the current one, and Stop', () => {
  const html = remoteHtml({ state: 'ready', machine: DRIVEN }, t, esc, null, { state: 'running', mode: 'semi_auto', requests: [] });
  assert.match(html, /remote\.banner_driven/);
  assert.match(html, /code-cli-state--running/);
  for (const m of MODES) assert.match(html, new RegExp(`<option value="${m}"`));
  assert.match(html, /<option value="semi_auto" selected>/);
  assert.match(html, /data-code-cli-stop>/, 'Stop is enabled while running');
  const idle = remoteHtml({ state: 'ready', machine: DRIVEN }, t, esc, null, { state: 'idle', mode: 'plan', requests: [] });
  assert.match(idle, /data-code-cli-stop disabled>/);
  assert.match(idle, /<option value="plan" selected>/);
});

test('message bodies are closed shapes; Semi-auto and Full-auto carry the confirmation, nothing else does', () => {
  const s = 'cli-aaaaaaaaaaaaaaaaaaaaaaaa';
  assert.deepEqual(promptBody(s, 'hi', 'n1'), { kind: 'prompt', session: s, text: 'hi', nonce: 'n1' });
  assert.deepEqual(interruptBody(s, 'n2'), { kind: 'interrupt', session: s, nonce: 'n2' });
  assert.deepEqual(modeBody(s, 'plan', 'n3'), { kind: 'mode', session: s, mode: 'plan', nonce: 'n3' });
  assert.equal(modeBody(s, 'full_auto', 'n4').auto_confirmed, true);
  assert.equal(modeBody(s, 'semi_auto', 'n5').auto_confirmed, true);
  assert.ok(AUTO_MODES.has('full_auto') && !AUTO_MODES.has('classic'));
  const q = 'q_' + '0'.repeat(20);
  assert.deepEqual(answerBody(s, q, 'allow', true, 'n6'), { kind: 'answer', session: s, request_id: q, decision: 'allow', nonce: 'n6', remember: true });
  assert.equal(answerBody(s, q, 'deny', true, 'n7').remember, undefined, 'remember only goes with a yes');
});

test('approval cards: only open requests, the command escaped, three answers, the time left', () => {
  const evil = '<img src=x onerror=alert(1)>';
  const html = requestsHtml([{ id: 'q_a', status: 'open', command: evil, cwd: '/p', expires_in: 30 }, { id: 'q_b', status: 'allowed', command: 'ls' }], t, esc);
  assert.ok(!/<img/.test(html));
  assert.equal((html.match(/data-code-cli-request=/g) || []).length, 1);
  for (const a of ['allow', 'allow-remember', 'deny']) assert.match(html, new RegExp(`data-code-cli-answer="${a}"`));
  assert.match(html, /remote\.expires:\{&quot;s&quot;:30\}/);
  assert.equal(requestsHtml([], t, esc), '');
  assert.equal(requestsHtml(null, t, esc), '');
});

test('stream frames: known events parse, anything malformed or unknown is dropped', () => {
  assert.equal(parseFrame('mirror', JSON.stringify({ id: 'e1', seq: 3, kind: 'message', body: {} })).event.seq, 3);
  assert.equal(parseFrame('mirror', JSON.stringify({ seq: 'x', kind: 'message' })), null);
  const st = parseFrame('state', JSON.stringify({ state: 'waiting', mode: 'plan', machine: 'mac', can_drive: true }));
  assert.deepEqual([st.state, st.mode, st.canDrive], ['waiting', 'plan', true]);
  assert.equal(parseFrame('state', JSON.stringify({ state: 'weird', mode: 'bypass' })).state, 'offline');
  assert.equal(parseFrame('state', JSON.stringify({ state: 'idle', mode: 'bypass' })).mode, '');
  assert.equal(parseFrame('request', JSON.stringify({ id: 'q_x', status: 'open' })).request.id, 'q_x');
  assert.equal(parseFrame('request', JSON.stringify({ status: 'open' })), null);
  assert.equal(parseFrame('ack', JSON.stringify({ id: 'r_x', status: 'done' })).ack.status, 'done');
  assert.equal(parseFrame('nope', '{}'), null);
  assert.equal(parseFrame('mirror', 'not json'), null);
  assert.equal(stateKey('<b>'), 'offline');
});
