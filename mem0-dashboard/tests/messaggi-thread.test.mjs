// SPDX-License-Identifier: AGPL-3.0-only
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  CHANNELS, channelCaps, channelOf, displayName, filterConversations, groupThread, hitsToConversations,
  hueSlot, initials, linkify, sortConversations, homeserverFromConfig,
} from '../js/tabs/messaggi-model.js';

const ok = { available: true };
const sms = { key: '612345678', address: '+33 6 12 34 56 78', channel: 'sms' };

test('SMS person key: read + send when the server says so; nothing else is enabled', () => {
  assert.deepEqual(channelCaps(sms, ok), { read: true, send: true, quote: false, voice: false, attach: false, reason: '' });
  assert.equal(channelCaps(sms, { available: false }).reason, 'send_off');
  assert.equal(channelCaps(sms, null).send, false);
});
test('SMS short code / sender name: readable, never answerable', () => {
  for (const key of ['s:38656', 'a:LA POSTE']) {
    const c = channelCaps({ key, channel: 'sms' }, ok);
    assert.equal(c.read, true); assert.equal(c.send, false); assert.equal(c.reason, 'not_replyable');
  }
});
test('channels without a web source cannot be read or answered, whatever the server capability', () => {
  for (const id of ['whatsapp', 'matrix', 'instagram']) {
    const c = channelCaps({ key: '612345678', channel: id }, ok);
    assert.deepEqual([c.read, c.send, c.quote, c.voice, c.attach, c.reason], [false, false, false, false, false, 'no_source'], id);
    assert.equal(CHANNELS[id].live, false);
  }
  assert.equal(channelOf({ channel: 'bogus' }), 'sms');
  assert.equal(channelOf(null), 'sms');
});

test('colour slot is stable, in range and spreads', () => {
  assert.equal(hueSlot('612345678'), hueSlot('612345678'));
  const seen = new Set();
  for (let i = 0; i < 200; i++) { const h = hueSlot('60000' + i); assert.ok(h >= 0 && h < 8); seen.add(h); }
  assert.ok(seen.size >= 6);
  assert.equal(hueSlot(''), hueSlot(null));
});
test('initials: names give letters, numbers and codes give none', () => {
  assert.equal(initials({ address: 'Alice Martin' }), 'AM');
  assert.equal(initials({ name: 'zoe' }), 'Z');
  assert.equal(initials({ address: '+33 6 12 34 56 78', key: '612345678' }), '');
  assert.equal(initials({ address: 'LA POSTE' }), 'LP');
  assert.equal(displayName({ key: 'a:X' }), 'a:X');
});

test('list: newest first, filter by name and last text, case-insensitive', () => {
  const l = [{ key: 'a', address: 'Alice', last_body: 'hello', last_ts_ms: 1 }, { key: 'b', address: 'Bob', last_body: 'Lunch?', last_ts_ms: 9 }];
  assert.deepEqual(sortConversations(l).map(c => c.key), ['b', 'a']);
  assert.deepEqual(filterConversations(l, 'LUNCH').map(c => c.key), ['b']);
  assert.deepEqual(filterConversations(l, ' ali ').map(c => c.key), ['a']);
  assert.equal(filterConversations(l, '').length, 2);
  assert.deepEqual(filterConversations(null, 'x'), []);
});
test('search hits collapse to one row per conversation, newest first kept', () => {
  const r = hitsToConversations([{ key: 'a', address: 'A', body: 'new', ts_ms: 9, direction: 'in' }, { key: 'a', address: 'A', body: 'old', ts_ms: 1, direction: 'in' }]);
  assert.equal(r.length, 1); assert.equal(r[0].last_body, 'new'); assert.equal(r[0].channel, 'sms');
});

test('thread: oldest first, day separators, runs of one direction within 5 minutes', () => {
  const t0 = new Date(2026, 0, 5, 10, 0, 0).getTime();
  const m = (dir, off, body = 'x') => ({ id: `${dir}${off}`, direction: dir, ts_ms: t0 + off * 1000, body });
  const next = new Date(2026, 0, 6, 9, 0, 0).getTime();
  const days = groupThread([m('out', 400), m('in', 0), m('in', 60), { id: 'n', direction: 'in', ts_ms: next, body: 'y' }]);
  assert.equal(days.length, 2);
  assert.deepEqual(days[0].items.map(i => i.id), ['in0', 'in60', 'out400']);
  assert.deepEqual(days[0].items.map(i => [i.first, i.last]), [[true, false], [false, true], [true, true]]);
  assert.equal(days[1].items.length, 1);
  assert.deepEqual(groupThread(null), []);
});
test('a 5+ minute gap or a day change breaks a run', () => {
  const t0 = new Date(2026, 0, 5, 10, 0, 0).getTime();
  const d = groupThread([{ id: 1, direction: 'in', ts_ms: t0 }, { id: 2, direction: 'in', ts_ms: t0 + 301000 }]);
  assert.deepEqual(d[0].items.map(i => [i.first, i.last]), [[true, true], [true, true]]);
});

test('linkify: only http(s) becomes a link, trailing punctuation stays text, markup is left to the escaper', () => {
  const p = linkify('see https://example.org/a?b=1, then javascript:alert(1) and data:text/html,x <b>bold</b> (http://example.net/x).');
  const links = p.filter(x => x.t === 'link').map(x => x.href);
  assert.deepEqual(links, ['https://example.org/a?b=1', 'http://example.net/x']);
  assert.equal(p.map(x => x.v).join(''), 'see https://example.org/a?b=1, then javascript:alert(1) and data:text/html,x <b>bold</b> (http://example.net/x).');
  assert.ok(p.filter(x => x.t === 'text').some(x => x.v.includes('<b>')), 'raw tags stay in text pieces (the view escapes them)');
  assert.deepEqual(linkify(''), []);
  assert.deepEqual(linkify(null), []);
  assert.deepEqual(linkify('https://'), [{ t: 'text', v: 'https://' }]);
});

test('view source: escapes message text, never stores or logs it, links are noopener', () => {
  const src = readFileSync(new URL('../js/tabs/messaggi-sms.js', import.meta.url), 'utf8');
  assert.doesNotMatch(src, /localStorage|sessionStorage|indexedDB|console\.|caches\./);
  assert.match(src, /rel="noopener noreferrer/);
  assert.match(src, /escHtml\(p\.v\)/);
  assert.doesNotMatch(src, /innerHTML\s*=\s*[^;]*\bm\.body\b/);
  assert.doesNotMatch(src, /\$\{[^}]*\.body\}/);   // a body never goes into markup unescaped
});

test('homeserver from config: a plain http(s) origin or nothing (Matrix stays off by default)', () => {
  assert.equal(homeserverFromConfig(undefined), '');
  assert.equal(homeserverFromConfig({ matrixHomeserver: '' }), '');
  assert.equal(homeserverFromConfig({ matrixHomeserver: 'https://matrix.example.test/x' }), 'https://matrix.example.test');
  assert.equal(homeserverFromConfig({ matrixHomeserver: 'javascript:alert(1)' }), '');
  assert.equal(homeserverFromConfig({ matrixHomeserver: 'https://u:p@matrix.example.test' }), '');
});
