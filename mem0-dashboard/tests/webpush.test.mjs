// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §434: web notifications — the state the person sees, the payload link,
// the service worker's guarantees. Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { webPushState, errorKey, buildLabels, deviceLabel, isIos, safeChatLink, urlBase64ToBytes, bytesToUrlBase64, LABEL_KINDS }
  from '../js/webpush-model.js';

const OK = { secure: true, api: true, ios: false, standalone: false, serverOn: true, serverReason: '', permission: 'default', subscribed: false };
const st = (o) => webPushState({ ...OK, ...o });

test('off: the one action is to enable, and it is never taken without a click', () => {
  const s = st({});
  assert.deepEqual([s.state, s.action], ['off', 'enable']);
});
test('on: disable (and test); granted but not known to the server counts as off', () => {
  assert.deepEqual([st({ permission: 'granted', subscribed: true }).state, st({ permission: 'granted', subscribed: true }).action], ['on', 'disable']);
  assert.equal(st({ permission: 'granted', subscribed: true }).extra, true);
  assert.equal(st({ permission: 'granted', subscribed: false }).state, 'off');
});
test('blocked by the browser: precise text, the only action is to check again', () => {
  const s = st({ permission: 'denied', subscribed: true });
  assert.deepEqual([s.state, s.action, s.noteKey], ['blocked', 'recheck', 'webpush.state.blocked']);
});
test('server off or unreachable are told apart', () => {
  assert.equal(st({ serverOn: false }).state, 'server_off');
  assert.equal(st({ serverOn: false }).action, null);
  assert.deepEqual([st({ serverOn: null }).state, st({ serverOn: null }).action], ['server_unreachable', 'recheck']);
});
test('iOS outside the installed app asks to install; inside it works; no API on iOS says the version', () => {
  assert.equal(st({ ios: true, api: false }).state, 'ios_install');
  assert.equal(st({ ios: true, standalone: true }).state, 'off');
  assert.equal(st({ ios: true, standalone: true, api: false }).noteKey, 'webpush.state.unsupported_ios');
  assert.equal(st({ api: false }).state, 'unsupported');
});
test('an insecure page is named before anything else about the browser', () => {
  assert.equal(st({ secure: false, api: false }).state, 'insecure');
});
test('every text and every error key exists in both languages', () => {
  const read = l => JSON.parse(readFileSync(new URL(`../locales/${l}.json`, import.meta.url), 'utf8'));
  const flat = (o, p = '') => Object.entries(o).flatMap(([k, v]) => typeof v === 'object' ? flat(v, `${p}${k}.`) : [`${p}${k}`]);
  const states = ['on', 'off', 'blocked', 'server_off', 'server_unreachable', 'insecure', 'unsupported', 'ios_install'].map(s => st(
    { on: { permission: 'granted', subscribed: true }, off: {}, blocked: { permission: 'denied' }, server_off: { serverOn: false },
      server_unreachable: { serverOn: null }, insecure: { secure: false }, unsupported: { api: false }, ios_install: { ios: true } }[s]).noteKey);
  const errs = [{ code: 'webpush.endpoint_not_allowed' }, { code: 'webpush.no_subscription' }, { code: 'NotAllowedError' }, { code: 'dismissed' },
    { code: 'AbortError' }, { code: 'InvalidStateError' }, { code: 'sw_register' }, { status: 0 }, { status: 422 }, {}].map(errorKey);
  for (const l of ['en', 'it']) {
    const keys = new Set(flat(read(l)));
    for (const k of [...states, ...errs, ...LABEL_KINDS.map(x => `webpush.push.${x}`), 'webpush.title', 'webpush.privacy', 'webpush.test_sent',
      'webpush.action.enable', 'webpush.action.disable', 'webpush.action.recheck', 'webpush.action.test',
      'webpush.status.on', 'webpush.status.off', 'webpush.status.blocked', 'webpush.checking'])
      assert.ok(keys.has(k), `${l}: missing ${k}`);
  }
});
test('labels sent to the server come from the translations only', () => {
  const l = buildLabels(k => k.endsWith('.task') ? 'Done' : k);
  assert.deepEqual(l, { task: 'Done' });
});
test('device label names browser and system, nothing identifying', () => {
  assert.equal(deviceLabel({ userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/17.0 Safari/605.1.15', platform: 'MacIntel', maxTouchPoints: 0 }), 'Safari · Mac');
  assert.equal(deviceLabel({ userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Safari/604.1', platform: 'iPhone' }), 'Safari · iOS');
  assert.equal(isIos({ userAgent: 'Macintosh', platform: 'MacIntel', maxTouchPoints: 5 }), true);   // iPadOS
});
test('a link from a notification only ever opens the chat page of this origin', () => {
  const o = 'https://chat.example.test';
  assert.equal(safeChatLink('/chat.html?c=abc_1', o), '/chat.html?c=abc_1');
  assert.equal(safeChatLink('https://evil.example/chat.html', o), '/chat.html');
  assert.equal(safeChatLink('/other', o), '/chat.html');
});
test('VAPID key round trip', () => {
  const b = new Uint8Array([4, 250, 251, 252, 1, 2, 3]);
  assert.deepEqual([...urlBase64ToBytes(bytesToUrlBase64(b))], [...b]);
});

test('service worker: no fetch handler, no caches, links filtered, always shows a notification', () => {
  const sw = readFileSync(new URL('../push-sw.js', import.meta.url), 'utf8');
  assert.ok(!/addEventListener\(\s*['"]fetch['"]/.test(sw));
  assert.ok(!/\bcaches\./.test(sw));
  assert.ok(/pathname === '\/chat\.html'/.test(sw));
  assert.ok(/showNotification/.test(sw) && /catch \{ \/\* keep the generic one \*\/ \}/.test(sw));
});
test('service worker: the invitation link stays on the same origin chat page (SPEC §832)', () => {
  const sw = readFileSync(new URL('../push-sw.js', import.meta.url), 'utf8');
  const src = sw.slice(sw.indexOf('function chatLink'), sw.indexOf('// The tag only groups'));
  const chatLink = new Function('self', `${src}; return chatLink;`)({ location: { origin: 'https://chat.example.org' } });
  assert.equal(chatLink('/chat.html?projects=invites&folder=pr_1'), '/chat.html?projects=invites&folder=pr_1');
  assert.equal(chatLink('https://evil.example/chat.html?projects=invites'), '/chat.html');
  assert.equal(chatLink('/other.html?projects=invites'), '/chat.html');
});
test('the permission prompt is only reachable from enable(), never from load paths', () => {
  const src = readFileSync(new URL('../js/webpush.js', import.meta.url), 'utf8');
  const calls = [...src.matchAll(/requestPermission\(/g)];
  assert.equal(calls.length, 1);
  const fn = src.slice(src.indexOf('export async function enable'), src.indexOf('export async function disable'));
  assert.ok(fn.includes('requestPermission('));
  const sync = src.slice(src.indexOf('export async function syncQuietly'), src.indexOf('/** Paint the card'));
  assert.ok(!sync.includes('requestPermission') && sync.includes("Notification.permission !== 'granted'"));
});
test('nginx lets the three routes through and serves the worker without cache', () => {
  const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
  assert.ok(conf.includes('app/webpush/(config|subscriptions|test)'));
  assert.ok(/location = \/push-sw\.js \{[^}]*no-cache/s.test(conf));
  assert.ok(readFileSync(new URL('../Dockerfile', import.meta.url), 'utf8').includes('push-sw.js'));
});
