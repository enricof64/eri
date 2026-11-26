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
import { remoteView, remoteHtml, remoteStatus, newNonce } from '../js/chat/code-cli.js';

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

test('the composer says it is read-only, has no mode control, and escapes the machine name', () => {
  const evil = '<img src=x onerror=alert(1)>';
  const html = remoteHtml({ state: 'ready', machine: M({ name: evil }) }, t, esc, { status: 'accepted' });
  assert.match(html, /data-code-form="cli-remote"/);
  assert.match(html, /remote\.banner/);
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
