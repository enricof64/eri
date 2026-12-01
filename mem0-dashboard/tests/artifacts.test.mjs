// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the chat's artifacts (SPEC §18): `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import {
  ArtifactPanelState, IFRAME_SANDBOX, cleanRef, messageRefs, renderUrl, downloadUrl,
  contentPath, sourceLang, typeLabel, clampWidth,
} from '../js/chat/artifacts.js';
import { TurnState } from '../js/chat/stream.js';

const A = 'art_0123456789abcdef';
const B = 'art_fedcba9876543210';
const read = p => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');

test('the preview sandbox is allow-scripts and nothing else', () => {
  assert.equal(IFRAME_SANDBOX, 'allow-scripts');
  const panel = read('../js/chat/artifacts-panel.js');
  // the frame gets exactly that sandbox, set through the DOM API
  assert.match(panel, /setAttribute\('sandbox', IFRAME_SANDBOX\)/);
  for (const bad of ['allow-same-origin', 'allow-top-navigation', 'allow-popups', 'allow-forms',
    'allow-modals', 'srcdoc', 'postMessage', 'innerHTML = c.', 'contentWindow', 'contentDocument']) {
    assert.ok(!panel.includes(bad), bad);
  }
  // no <iframe in a string template either
  assert.ok(!/<iframe/i.test(panel));
});

test('nginx proxies only the artifact routes the panel uses', () => {
  const conf = read('../nginx.conf');
  const loc = conf.match(/location ~ "\^\/assist\/v1\/\((.*)\)\$" \{/);
  assert.ok(loc, 'assist location');
  const re = new RegExp('^/assist/v1/(' + loc[1] + ')$');
  for (const ok of [`/assist/v1/artifacts/${A}`, `/assist/v1/artifacts/${A}/render`, `/assist/v1/artifacts/${A}/download`,
    `/assist/v1/artifacts/${A}/action`,
    `/assist/v1/history/conversations/x/artifacts`,
    '/assist/v1/artifacts',                                  // the list across conversations (Artifacts page)
    '/assist/v1/code/sessions', `/assist/v1/code/sessions/${'a'.repeat(32)}/events`, '/assist/v1/code/projects',
    '/assist/v1/code/capabilities']) assert.ok(re.test(ok), ok);
  for (const no of ['/assist/v1/artifacts/', `/assist/v1/artifacts/${A}/other`, `/assist/v1/artifacts/${A}/render/x`,
    '/assist/v1/app/x', '/assist/v1/internal/jobs/x', '/assist/v1/code/internal/priority',
    `/assist/v1/code/sessions/${'a'.repeat(32)}/approvals/r1`]) assert.ok(!re.test(no), no);
});

test('cleanRef rejects malformed refs from the network', () => {
  assert.deepEqual(cleanRef({ id: A, version: 2, type: 'chart', title: 'T' }),
    { id: A, version: 2, type: 'chart', title: 'T', language: null });
  for (const bad of [null, {}, { id: '../x', version: 1 }, { id: A, version: 0 }, { id: A, version: 1.5 },
    { id: 'art_<img>', version: 1 }]) assert.equal(cleanRef(bad), null);
  assert.equal(cleanRef({ id: A, version: 1, type: 'exe' }).type, 'code');   // unknown type → plain code
});

test('messageRefs keeps the latest version per artifact', () => {
  const m = { artifacts: [{ id: A, version: 1, type: 'html', title: 'a' }, { id: A, version: 3, type: 'html', title: 'a3' },
    { id: B, version: 1, type: 'svg', title: 'b' }, { id: 'nope', version: 1 }] };
  const refs = messageRefs(m);
  assert.equal(refs.length, 2);
  assert.equal(refs.find(r => r.id === A).version, 3);
  assert.deepEqual(messageRefs({}), []);
});

test('URLs are encoded and theme/lang are whitelisted', () => {
  assert.equal(renderUrl('/assist', A, 2, { theme: 'dark', lang: 'it' }),
    `/assist/v1/artifacts/${A}/render?version=2&theme=dark&lang=it`);
  assert.equal(renderUrl('/assist', A, 1, { theme: 'x"', lang: '../' }),
    `/assist/v1/artifacts/${A}/render?version=1&theme=light&lang=en`);
  assert.equal(downloadUrl('/assist', 'a/b', 1), '/assist/v1/artifacts/a%2Fb/download?version=1');
  assert.equal(contentPath(A, 3), `/v1/artifacts/${A}?version=3`);
});

test('panel state: tabs, show, versions, follow, conversation switch', () => {
  const s = new ArtifactPanelState();
  s.setConversation('c1');
  s.add({ id: A, version: 1, type: 'html', title: 'Page' });
  s.add({ id: B, version: 1, type: 'chart', title: 'Temps' });
  assert.deepEqual(s.tabs().map(x => x.id), [A, B]);
  assert.equal(s.current(), null);
  assert.ok(s.show(A));
  assert.equal(s.current().version, 1);
  // a new version of the shown artifact is followed
  assert.ok(s.follow({ id: A, version: 2, type: 'html', title: 'Page 2' }));
  assert.equal(s.current().version, 2);
  assert.equal(s.current().title, 'Page 2');
  assert.deepEqual(s.versionsOf(A), [1, 2]);
  assert.ok(s.step(-1));
  assert.equal(s.current().version, 1);
  assert.ok(!s.step(-1));
  assert.ok(!s.setVersion(7));
  // a new version of ANOTHER artifact does not steal the panel
  assert.ok(!s.follow({ id: B, version: 2, type: 'chart', title: 'Temps' }));
  assert.equal(s.current().id, A);
  // closed panel: the next live artifact opens it
  s.close();
  assert.ok(s.follow({ id: B, version: 3, type: 'chart', title: 'Temps' }));
  assert.equal(s.current().id, B);
  assert.ok(s.open);
  // the authoritative list fills the versions
  s.load([{ id: A, latest_version: 4, type: 'html', title: 'Page', versions: [1, 2, 3, 4].map(v => ({ version: v, title: 'Page' })) }]);
  assert.deepEqual(s.versionsOf(A), [1, 2, 3, 4]);
  // another conversation starts empty; the same one keeps its state
  s.setConversation('c1');
  assert.equal(s.order.length, 2);
  s.setConversation('c2');
  assert.equal(s.order.length, 0);
  assert.ok(!s.open);
});

test('turn state collects artifact events and done.artifacts', () => {
  const tr = new TurnState('t1');
  assert.ok(tr.apply({ type: 'artifact', turn_id: 't1', artifact: { id: A, version: 1, type: 'chart', title: 'T' } }));
  assert.ok(!tr.apply({ type: 'artifact', turn_id: 'other', artifact: { id: B, version: 1 } }));
  assert.ok(!tr.apply({ type: 'artifact', turn_id: 't1' }));
  tr.apply({ type: 'done', turn_id: 't1', artifacts: [{ id: A, version: 2, type: 'chart', title: 'T' }] });
  assert.equal(tr.artifacts.length, 1);
  assert.equal(tr.artifacts[0].version, 2);
});

test('helpers', () => {
  assert.equal(sourceLang('code', 'python'), 'python');
  assert.equal(sourceLang('chart'), 'json');
  assert.equal(typeLabel('mermaid', k => k), 'tab.chat.artifacts.type.mermaid');
  assert.equal(typeLabel('weird', k => k), 'tab.chat.artifacts.type.other');
  assert.equal(typeLabel('pdf', k => k), 'tab.chat.artifacts.type.pdf');
  assert.equal(typeLabel('ui', k => k), 'tab.chat.artifacts.type.ui');
  assert.equal(cleanRef({ id: A, version: 1, type: 'ui' }).type, 'ui');
  assert.equal(clampWidth(100, 1600), 320);
  assert.equal(clampWidth(5000, 1600), 1180);
  assert.equal(clampWidth(600, 1600), 600);
});
