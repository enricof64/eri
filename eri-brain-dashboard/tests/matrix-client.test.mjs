// SPDX-License-Identifier: MPL-2.0
// The Matrix client against a fake homeserver: no network, synthetic ids only (example.test is reserved).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import {
  MatrixClient, MatrixError, SYNC_FILTER, DEVICE_NAME, normalizeOrigin, parseMxc, mediaContent, textContent, withReply,
  msgtypeForMime, pickVoiceMime, voiceFilename, checkUploadSize, newTxnId,
} from '../js/matrix/client.js';
import { takeLoginToken, returnUrl } from '../js/matrix/session.js';
import {
  newState, applySync, applyMessagesPage, addLocalEcho, settleLocal, dropLocal, retryLocal, removeEvent, channelOfRoom, isListed,
  roomName, viewMessages, listModel, unreadOf, stripReplyFallback, sniffMedia,
} from '../js/matrix/store.js';

const HS = 'https://matrix.example.test';
const ME = '@me:example.test';

function fake(routes) {
  const calls = [];
  const fetchFn = async (url, opts = {}) => {
    calls.push({ url, method: opts.method || 'GET', headers: opts.headers || {}, body: opts.body, credentials: opts.credentials });
    const path = url.replace(HS, '');
    for (const [pat, h] of routes) {
      if (pat instanceof RegExp ? pat.test(path) : path.startsWith(pat)) {
        const r = typeof h === 'function' ? h(path, opts) : h;
        return { ok: r.status === undefined || r.status < 400, status: r.status || 200, json: async () => r.json || {}, blob: async () => r.blob };
      }
    }
    return { ok: false, status: 404, json: async () => ({ errcode: 'M_UNRECOGNIZED' }) };
  };
  return { fetchFn, calls };
}

test('origin: only plain http(s) origins, no creds or path', () => {
  assert.equal(normalizeOrigin('https://matrix.example.test/'), HS);
  assert.equal(normalizeOrigin('https://u:p@matrix.example.test'), '');
  assert.equal(normalizeOrigin('javascript:alert(1)'), '');
  assert.equal(normalizeOrigin(''), '');
  assert.equal(normalizeOrigin('https://matrix.example.test/path?x=1'), HS);
});

test('login: password flow like the phone app, device name set, token kept in the client only', async () => {
  const f = fake([['/_matrix/client/v3/login', { json: { access_token: 'tok_synthetic', user_id: ME, device_id: 'DEV1' } }]]);
  const c = new MatrixClient({ homeserver: HS, fetchFn: f.fetchFn });
  const r = await c.login('me', 'pw');
  assert.equal(r.userId, ME); assert.equal(c.signedIn, true);
  const body = JSON.parse(f.calls[0].body);
  assert.equal(body.type, 'm.login.password'); assert.equal(body.initial_device_display_name, DEVICE_NAME);
  assert.equal(f.calls[0].credentials, 'omit');
  assert.equal(f.calls[0].headers.Authorization, undefined, 'no bearer before login');
});

test('errors carry status and errcode only, never server text; 429 exposes retry_after', async () => {
  const f = fake([['/_matrix/client/v3/login', { status: 429, json: { errcode: 'M_LIMIT_EXCEEDED', error: 'secret body text', retry_after_ms: 1500 } }]]);
  const c = new MatrixClient({ homeserver: HS, fetchFn: f.fetchFn });
  await assert.rejects(() => c.login('a', 'b'), e => e instanceof MatrixError && e.status === 429 && e.retryAfterMs === 1500 && !/secret/.test(e.message));
  const off = new MatrixClient({ homeserver: '', fetchFn: f.fetchFn });
  await assert.rejects(() => off.sync(), e => e.errcode === 'M_NO_HOMESERVER');
  const net = new MatrixClient({ homeserver: HS, fetchFn: async () => { throw new Error('boom'); } });
  await assert.rejects(() => net.sync(), e => e.errcode === 'NETWORK');
});

test('sync: app filter inline, since token, bearer header only', async () => {
  const f = fake([['/_matrix/client/v3/sync', { json: { next_batch: 'n2' } }]]);
  const c = new MatrixClient({ homeserver: HS, token: 't', fetchFn: f.fetchFn });
  await c.sync({ since: 's 1' });
  const u = new URL(f.calls[0].url);
  assert.equal(u.searchParams.get('since'), 's 1'); assert.equal(u.searchParams.get('filter'), SYNC_FILTER);
  assert.equal(f.calls[0].headers.Authorization, 'Bearer t');
  assert.ok(f.calls[0].url.startsWith(HS + '/'));
});

test('send / reply / redact / receipt build the right requests', async () => {
  const f = fake([['/_matrix/client/v3/rooms/', { json: { event_id: '$e1' } }]]);
  const c = new MatrixClient({ homeserver: HS, token: 't', fetchFn: f.fetchFn });
  await c.send('!r:example.test', textContent('hi', '$q'), 'tx1');
  assert.equal(f.calls[0].method, 'PUT');
  assert.match(f.calls[0].url, /\/rooms\/!r%3Aexample\.test\/send\/m\.room\.message\/tx1$/);
  assert.deepEqual(JSON.parse(f.calls[0].body), { msgtype: 'm.text', body: 'hi', 'm.relates_to': { 'm.in_reply_to': { event_id: '$q' } } });
  await c.redact('!r:example.test', '$e1', 'tx2');
  assert.match(f.calls[1].url, /\/redact\/%24e1\/tx2$/);
  await c.readReceipt('!r:example.test', '$e1');
  assert.match(f.calls[2].url, /\/receipt\/m\.read\/%24e1$/);
  assert.deepEqual(withReply({ a: 1 }, ''), { a: 1 });
  assert.notEqual(newTxnId(), newTxnId());
});

test('media content matches the phone app: voice flag + duration, mime to msgtype', () => {
  const c = mediaContent({ msgtype: 'm.audio', mxc: 'mxc://example.test/abc', filename: 'voice-message.ogg', mime: 'audio/ogg;codecs=opus', size: 100, durationMs: 4321.4, voice: true, replyTo: '$q' });
  assert.deepEqual(c['org.matrix.msc3245.voice'], {});
  assert.equal(c['org.matrix.msc1767.audio'].duration, 4321);
  assert.equal(c.info.duration, 4321);
  assert.equal(c['m.relates_to']['m.in_reply_to'].event_id, '$q');
  assert.equal(msgtypeForMime('image/png'), 'm.image'); assert.equal(msgtypeForMime('application/pdf'), 'm.file');
  assert.equal(pickVoiceMime(m => m === 'audio/webm;codecs=opus'), 'audio/webm;codecs=opus');
  assert.equal(pickVoiceMime(() => false), '');
  assert.equal(voiceFilename('audio/ogg;codecs=opus'), 'voice-message.ogg');
  assert.equal(voiceFilename('audio/mp4'), 'voice-message.m4a');
});

test('media URLs: authenticated v1.11 route first, legacy only when the server does not know it; bad mxc refused', async () => {
  assert.deepEqual(parseMxc('mxc://example.test/AbC_-1'), { server: 'example.test', id: 'AbC_-1' });
  assert.equal(parseMxc('mxc://example.test/../x'), null); assert.equal(parseMxc('https://x/y'), null);
  const f = fake([['/_matrix/client/v1/media/', { status: 404 }], ['/_matrix/media/v3/thumbnail/', { blob: 'B' }]]);
  const c = new MatrixClient({ homeserver: HS, token: 't', fetchFn: f.fetchFn });
  assert.equal(await c.mediaBlob('mxc://example.test/abc', { thumb: { w: 96, h: 96 } }), 'B');
  assert.match(f.calls[0].url, /\/_matrix\/client\/v1\/media\/thumbnail\/example\.test\/abc\?width=96&height=96&method=scale$/);
  assert.equal(f.calls[0].headers.Authorization, 'Bearer t');
  assert.match(f.calls[1].url, /\/_matrix\/media\/v3\/thumbnail\//);
  const denied = fake([['/_matrix/client/v1/media/', { status: 403 }]]);
  const d = new MatrixClient({ homeserver: HS, token: 't', fetchFn: denied.fetchFn });
  await assert.rejects(() => d.mediaBlob('mxc://example.test/abc'), e => e.status === 403);
  assert.equal(denied.calls.length, 1, 'a 403 never falls back to the unauthenticated route');
  await assert.rejects(() => c.mediaBlob('nope'), e => e.errcode === 'BAD_MXC');
});

test('upload: cap from /config, size check, progress and uri from the server', async () => {
  const f = fake([['/_matrix/client/v1/media/config', { json: { 'm.upload.size': 1000 } }]]);
  const c = new MatrixClient({ homeserver: HS, token: 't', fetchFn: f.fetchFn });
  assert.equal(await c.uploadLimit(), 1000);
  assert.equal(checkUploadSize(1000, 1000), true); assert.equal(checkUploadSize(1001, 1000), false); assert.equal(checkUploadSize(10 ** 9, null), true);
  const seen = [];
  const xhr = () => ({ upload: {}, headers: {}, open(m, u) { this.m = m; this.u = u; }, setRequestHeader(k, v) { this.headers[k] = v; },
    send(b) { seen.push([this.m, this.u, this.headers, b]); this.upload.onprogress({ lengthComputable: true, loaded: 5, total: 10 }); this.status = 200; this.responseText = '{"content_uri":"mxc://example.test/new1"}'; this.onload(); } });
  const up = new MatrixClient({ homeserver: HS, token: 't', fetchFn: f.fetchFn, xhrFactory: xhr });
  const p = []; const uri = await up.upload('BLOB', 'a b.png', 'image/png', { onProgress: x => p.push(x) });
  assert.equal(uri, 'mxc://example.test/new1'); assert.deepEqual(p, [0.5]);
  assert.match(seen[0][1], /\/_matrix\/media\/v3\/upload\?filename=a%20b\.png$/); assert.equal(seen[0][2].Authorization, 'Bearer t');
  const bad = new MatrixClient({ homeserver: HS, token: 't', xhrFactory: () => ({ upload: {}, open() {}, setRequestHeader() {}, send() { this.status = 413; this.responseText = '{"errcode":"M_TOO_LARGE"}'; this.onload(); } }) });
  await assert.rejects(() => bad.upload('x', 'f', 'a/b'), e => e.status === 413 && e.errcode === 'M_TOO_LARGE');
});

// ── store ──
const bridge = (id, ch = 'x@s.whatsapp.net', bot = '@whatsappbot:example.test') => ({ type: 'm.bridge', state_key: 'b', content: { protocol: { id }, bridgebot: bot, channel: { id: ch } } });
const msg = (id, sender, body, ts, extra = {}) => ({ event_id: id, type: 'm.room.message', sender, origin_server_ts: ts, content: { msgtype: 'm.text', body, ...extra } });
function world() {
  return applySync(newState(ME), { next_batch: 'n1', rooms: { join: {
    '!wa:example.test': { state: { events: [bridge('whatsapp'), { type: 'm.room.name', state_key: '', content: { name: 'Alice Example (WA)' } }, { type: 'm.room.avatar', state_key: '', content: { url: 'mxc://example.test/av1' } }, { type: 'm.room.member', state_key: '@wa_1:example.test', content: { membership: 'join', displayname: 'Alice Example' } }] },
      timeline: { prev_batch: 'p1', events: [msg('$1', '@wa_1:example.test', 'hello', 1000), msg('$2', ME, 'hi back', 2000)] }, unread_notifications: { notification_count: 3, highlight_count: 1 },
      ephemeral: { events: [{ type: 'm.receipt', content: { $2: { 'm.read': { '@wa_1:example.test': {} } } } }] } },
    '!sms:example.test': { state: { events: [bridge('gmessages-sms', '1'), { type: 'm.room.name', state_key: '', content: { name: 'Bob Example' } }] }, timeline: { events: [msg('$3', '@gm_1:example.test', 'code 123456', 3000)] } },
    '!ig:example.test': { state: { events: [bridge('meta', 'ig1', '@instagrambot:example.test'), { type: 'm.room.name', state_key: '', content: { name: 'carol' } }] }, timeline: { events: [msg('$4', '@ig_1:example.test', 'pic', 500)] } },
    '!status:example.test': { state: { events: [bridge('whatsapp', 'status@broadcast')] }, timeline: { events: [] } },
    '!space:example.test': { state: { events: [{ type: 'm.room.create', state_key: '', content: { type: 'm.space' } }, bridge('whatsapp')] } },
    '!native:example.test': { state: { events: [{ type: 'm.room.name', state_key: '', content: { name: 'Club' } }, { type: 'm.room.member', state_key: '@dave:example.test', content: { membership: 'join' } }, { type: 'm.room.member', state_key: ME, content: { membership: 'join' } }] }, timeline: { events: [msg('$5', '@dave:example.test', 'yo', 100)] } },
    '!botdm:example.test': { state: { events: [{ type: 'm.room.member', state_key: '@whatsappbot:example.test', content: { membership: 'join' } }] }, timeline: { events: [msg('$6', '@whatsappbot:example.test', 'login?', 1)] } },
    '!enc:example.test': { state: { events: [bridge('whatsapp'), { type: 'm.room.encryption', state_key: '', content: {} }, { type: 'm.room.name', state_key: '', content: { name: 'Locked' } }] }, timeline: { events: [{ event_id: '$7', type: 'm.room.encrypted', sender: '@x:example.test', origin_server_ts: 50, content: { ciphertext: 'AAAA' } }] } },
  } } });
}

test('channel mapping: whatsapp, sms/rcs, instagram (by bot), native matrix; hidden: spaces, status, bridge-bot DMs', () => {
  const s = world(); const ch = id => channelOfRoom(s.rooms.get(id));
  assert.equal(ch('!wa:example.test'), 'whatsapp'); assert.equal(ch('!sms:example.test'), 'sms');
  assert.equal(ch('!ig:example.test'), 'instagram'); assert.equal(ch('!native:example.test'), 'matrix');
  const listed = [...s.rooms.values()].filter(r => isListed(r, ME)).map(r => r.id).sort();
  assert.deepEqual(listed, ['!enc:example.test', '!ig:example.test', '!native:example.test', '!sms:example.test', '!wa:example.test']);
});

test('list: names without bridge suffix, avatars, unread from notification_count, channel filter, search, counts, order', () => {
  const s = world();
  const all = listModel(s);
  assert.deepEqual(all.rows.map(r => r.id), ['!sms:example.test', '!wa:example.test', '!ig:example.test', '!native:example.test', '!enc:example.test']);
  assert.equal(all.counts.all, 5); assert.equal(all.counts.whatsapp, 2); assert.equal(all.unread, 3);
  const wa = all.rows.find(r => r.id === '!wa:example.test');
  assert.equal(wa.name, 'Alice Example'); assert.equal(wa.avatar, 'mxc://example.test/av1'); assert.equal(wa.unread, 3); assert.equal(wa.highlight, true);
  assert.deepEqual(listModel(s, { channel: 'sms' }).rows.map(r => r.name), ['Bob Example']);
  assert.deepEqual(listModel(s, { q: 'HI BACK' }).rows.map(r => r.id), ['!wa:example.test']);
  s.rooms.get('!ig:example.test').markedUnread = true; assert.equal(unreadOf(s.rooms.get('!ig:example.test')), 1);
});

test('encrypted room: flagged, ciphertext never becomes text', () => {
  const s = world(); const r = s.rooms.get('!enc:example.test');
  assert.equal(r.encrypted, true);
  const m = viewMessages(r, ME);
  assert.equal(m[0].kind, 'encrypted'); assert.equal(m[0].body, '');
  assert.equal(listModel(s).rows.find(x => x.id === r.id).encrypted, true);
});

test('timeline: direction, receipts, replies with fallback stripped, edits, redactions, media kinds', () => {
  const s = world(); const r = s.rooms.get('!wa:example.test');
  applySync(s, { rooms: { join: { '!wa:example.test': { timeline: { events: [
    msg('$10', '@wa_1:example.test', '> <@me:example.test> hi back\n\nthanks', 3000, { 'm.relates_to': { 'm.in_reply_to': { event_id: '$2' } } }),
    msg('$11', ME, '* typo fixed', 3100, { 'm.relates_to': { rel_type: 'm.replace', event_id: '$2' }, 'm.new_content': { msgtype: 'm.text', body: 'hi back!' } }),
    { event_id: '$12', type: 'm.room.message', sender: '@wa_1:example.test', origin_server_ts: 3200, content: { msgtype: 'm.audio', body: 'v.ogg', url: 'mxc://example.test/v', info: { mimetype: 'audio/ogg', duration: 2000 }, 'org.matrix.msc3245.voice': {} } },
    { event_id: '$13', type: 'm.room.message', sender: '@wa_1:example.test', origin_server_ts: 3300, content: { msgtype: 'm.image', body: 'p.png', url: 'mxc://example.test/p', info: { mimetype: 'image/png', size: 5 } } },
    { event_id: '$14', type: 'm.room.redaction', sender: '@wa_1:example.test', origin_server_ts: 3400, redacts: '$1', content: {} },
  ] } } } } });
  const m = viewMessages(r, ME);
  assert.deepEqual(m.map(x => x.id), ['$2', '$10', '$12', '$13']);
  const mine = m[0]; assert.equal(mine.direction, 'out'); assert.equal(mine.body, 'hi back!'); assert.equal(mine.edited, true); assert.equal(mine.read, true);
  assert.equal(m[1].body, 'thanks'); assert.deepEqual(m[1].reply, { id: '$2', sender: 'me', text: 'hi back' });
  assert.equal(m[2].kind, 'voice'); assert.equal(m[2].durationMs, 2000); assert.equal(m[3].kind, 'image'); assert.equal(m[3].mime, 'image/png');
  assert.equal(stripReplyFallback('plain'), 'plain');
});

test('send states: echo sending -> sent -> replaced by the synced event; failed can retry or be dropped; delete removes', () => {
  const s = world(); const id = '!wa:example.test'; const r = s.rooms.get(id);
  addLocalEcho(s, id, { msgtype: 'm.text', body: 'new' }, 'tx9', 5000);
  assert.equal(viewMessages(r, ME).at(-1).status, 'sending');
  settleLocal(s, id, 'tx9', '$real'); assert.equal(viewMessages(r, ME).at(-1).status, 'sent'); assert.equal(viewMessages(r, ME).at(-1).id, '$real');
  applySync(s, { rooms: { join: { [id]: { timeline: { events: [{ ...msg('$real', ME, 'new', 5001), unsigned: { transaction_id: 'tx9' } }] } } } } });
  assert.equal(r.timeline.filter(e => e.body === 'new' || (e.content && e.content.body === 'new')).length, 1, 'echo replaced, not duplicated');
  assert.equal(r.timeline.some(e => e.local), false);
  addLocalEcho(s, id, { msgtype: 'm.text', body: 'bad' }, 'tx10', 6000); settleLocal(s, id, 'tx10', null);
  assert.equal(viewMessages(r, ME).at(-1).status, 'failed');
  assert.deepEqual(retryLocal(s, id, 'tx10'), { msgtype: 'm.text', body: 'bad' }); assert.equal(viewMessages(r, ME).at(-1).status, 'sending');
  dropLocal(s, id, 'tx10'); assert.equal(viewMessages(r, ME).some(m => m.txn === 'tx10'), false);
  removeEvent(s, id, '$real'); assert.equal(viewMessages(r, ME).some(m => m.id === '$real'), false);
});

test('older pages go in front, dedupe, and stop when there is no token', () => {
  const s = world(); const id = '!wa:example.test';
  const more = applyMessagesPage(s, id, { chunk: [msg('$old2', '@wa_1:example.test', 'older', 900), msg('$1', '@wa_1:example.test', 'dup', 1000)], end: 'p0' });
  assert.equal(more, true); assert.equal(viewMessages(s.rooms.get(id), ME)[0].id, '$old2');
  assert.equal(s.rooms.get(id).timeline.filter(e => e.event_id === '$1').length, 1);
  assert.equal(applyMessagesPage(s, id, { chunk: [] }), false);
});

test('left rooms disappear; since token advances; junk responses are ignored', () => {
  const s = world(); applySync(s, { next_batch: 'n9', rooms: { leave: { '!wa:example.test': {} } } });
  assert.equal(s.since, 'n9'); assert.equal(s.rooms.has('!wa:example.test'), false);
  assert.doesNotThrow(() => applySync(s, null));
  assert.equal(roomName({ name: '', heroes: ['@zed:example.test'], members: new Map([['@zed:example.test', { name: 'Zed' }]]) }, ME), 'Zed');
});

test('media sniffing: only real containers pass; html/svg/executables do not', () => {
  const b = (...a) => new Uint8Array(a);
  assert.equal(sniffMedia(b(0x89, 0x50, 0x4e, 0x47)), 'image/png'); assert.equal(sniffMedia(b(0xff, 0xd8, 0xff)), 'image/jpeg');
  assert.equal(sniffMedia(new TextEncoder().encode('OggS....')), 'audio/ogg');
  assert.equal(sniffMedia(new TextEncoder().encode('<svg xmlns=')), ''); assert.equal(sniffMedia(new TextEncoder().encode('<html>')), '');
  assert.equal(sniffMedia(new TextEncoder().encode('MZ\x90')), ''); assert.equal(sniffMedia(undefined), '');
});

test('no browser storage of tokens or text, no logging, in any matrix module', () => {
  const dir = new URL('../js/matrix/', import.meta.url);
  for (const f of readdirSync(dir)) {
    const src = readFileSync(new URL(f, dir), 'utf8');
    assert.doesNotMatch(src, /localStorage|indexedDB|caches\.|console\./, f);
  }
  const ui = readFileSync(new URL('../js/tabs/messaggi-matrix.js', import.meta.url), 'utf8');
  assert.doesNotMatch(ui, /localStorage|indexedDB|console\./);
  assert.doesNotMatch(ui, /\.innerHTML\s*=\s*[^;`]*\.body/);
});

const FLOWS = { flows: [{ type: 'm.login.sso', identity_providers: [{ id: 'oidc-main', name: 'Example ID' }, { id: '', name: 'bad' }, 'junk'] }, { type: 'm.login.password' }, { type: 'm.login.token' }] };

test('sso: login flows are read leniently; a failure means password only', async () => {
  const f = fake([['/_matrix/client/v3/login', { json: FLOWS }]]);
  const c = new MatrixClient({ homeserver: HS, fetchFn: f.fetchFn });
  assert.deepEqual(await c.loginFlows(), { password: true, sso: true, providers: [{ id: 'oidc-main', name: 'Example ID' }] });
  assert.equal(f.calls[0].method, 'GET');
  const none = new MatrixClient({ homeserver: HS, fetchFn: fake([['/_matrix/client/v3/login', { json: { flows: [{ type: 'm.login.password' }] } }]]).fetchFn });
  assert.deepEqual(await none.loginFlows(), { password: true, sso: false, providers: [] });
  const down = new MatrixClient({ homeserver: HS, fetchFn: async () => { throw new Error('x'); } });
  assert.deepEqual(await down.loginFlows(), { password: true, sso: false, providers: [] });
});

test('sso: the redirect address is the standard one, with the return page encoded', () => {
  const c = new MatrixClient({ homeserver: HS, fetchFn: async () => ({}) });
  assert.equal(c.ssoRedirectUrl('https://messages.example.org/messages.html'), `${HS}/_matrix/client/v3/login/sso/redirect?redirectUrl=https%3A%2F%2Fmessages.example.org%2Fmessages.html`);
  assert.equal(c.ssoRedirectUrl('https://messages.example.org/', 'oidc-main'), `${HS}/_matrix/client/v3/login/sso/redirect/oidc-main?redirectUrl=https%3A%2F%2Fmessages.example.org%2F`);
});

test('sso: the login token is exchanged as m.login.token with the device name, like the password path', async () => {
  const f = fake([['/_matrix/client/v3/login', { json: { access_token: 'tok_synthetic', user_id: ME, device_id: 'DEV2' } }]]);
  const c = new MatrixClient({ homeserver: HS, fetchFn: f.fetchFn });
  const r = await c.loginWithToken('lt_synthetic');
  assert.equal(r.userId, ME); assert.equal(r.deviceId, 'DEV2'); assert.equal(c.signedIn, true);
  const body = JSON.parse(f.calls[0].body);
  assert.equal(body.type, 'm.login.token'); assert.equal(body.token, 'lt_synthetic'); assert.equal(body.initial_device_display_name, DEVICE_NAME);
  assert.equal(f.calls[0].credentials, 'omit');
  const bad = new MatrixClient({ homeserver: HS, fetchFn: fake([['/_matrix/client/v3/login', { status: 403, json: { errcode: 'M_FORBIDDEN' } }]]).fetchFn });
  await assert.rejects(() => bad.loginWithToken('x'), e => e instanceof MatrixError && e.status === 403);
});

test('sso: the token leaves the address bar and the history entry; the return address has neither token nor hash', () => {
  const replaced = [];
  const hist = { state: null, replaceState: (...a) => replaced.push(a) };
  const loc = { href: 'https://messages.example.org/messages.html?loginToken=lt_synthetic&x=1#/room/!a:example.org' };
  assert.equal(takeLoginToken(loc, hist), 'lt_synthetic');
  assert.equal(replaced.length, 1); assert.equal(replaced[0][2], '/messages.html?x=1#/room/!a:example.org');
  assert.ok(!/loginToken/.test(replaced[0][2]));
  assert.equal(takeLoginToken({ href: 'https://messages.example.org/messages.html' }, hist), '');
  assert.equal(replaced.length, 1, 'nothing to clean, history untouched');
  assert.equal(takeLoginToken({ href: 'not a url' }, hist), '');
  assert.equal(returnUrl(loc), 'https://messages.example.org/messages.html?x=1');
});

test('sso: the sign-in view offers the button, keeps the password form second, and clears the token before anything else', () => {
  const src = readFileSync(new URL('../js/tabs/messaggi-matrix.js', import.meta.url), 'utf8');
  assert.match(src, /takeLoginToken\(\)[\s\S]*sessionFor\(/, 'the address bar is cleaned before the session is looked up');
  assert.match(src, /sso_signin/); assert.match(src, /ssoRedirectUrl\(returnUrl\(\)/);
  assert.ok(!/localStorage/.test(src), 'sessionStorage only');
  for (const l of ['en', 'it']) {
    const mx = JSON.parse(readFileSync(new URL(`../locales/${l}.json`, import.meta.url), 'utf8')).tab.messaggi.mx;
    for (const k of ['sso_signin', 'sso_with', 'login_intro_sso', 'password_instead', 'sso_finishing']) assert.ok(mx[k], `${l}.${k}`);
    assert.ok(mx.err.sso_failed, `${l}.err.sso_failed`);
  }
});
