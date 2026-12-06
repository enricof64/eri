// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the chat's streaming/wire helpers: `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  TurnState, fileMessages, checkFiles, FILE_SINGLE_MAX, FILE_CHUNK, groupConversations,
  safeSnippet, siblingTarget, editParent, wsUrl, exportName, toBase64, adoptsResearchTurn,
} from '../js/chat/stream.js';

test('deltas accumulate; text_done is authoritative; done carries ids', () => {
  const s = new TurnState('t1');
  assert.ok(s.apply({ type: 'status', turn_id: 't1', text: 'Searching…' }));
  assert.equal(s.status, 'Searching…');
  s.apply({ type: 'text_delta', turn_id: 't1', delta: 'Hel' });
  s.apply({ type: 'text_delta', turn_id: 't1', delta: 'lo' });
  assert.equal(s.text, 'Hello');
  assert.equal(s.status, '');
  s.apply({ type: 'text_done', turn_id: 't1', text: 'Hello!' });
  assert.equal(s.text, 'Hello!');
  s.apply({ type: 'done', turn_id: 't1', conversation_id: 'c1', message_id: 'm9',
            confirm: { id: 'x', tool: 'paperless_upload', text: 'Upload?' } });
  assert.ok(s.done);
  assert.equal(s.conversationId, 'c1');
  assert.equal(s.messageId, 'm9');
  assert.equal(s.confirm.tool, 'paperless_upload');
});

test('messages of another turn are ignored', () => {
  const s = new TurnState('new');
  assert.equal(s.apply({ type: 'text_delta', turn_id: 'old', delta: 'stale' }), false);
  assert.equal(s.text, '');
});

test('a delta after done is ignored', () => {
  const s = new TurnState('t');
  s.apply({ type: 'done', turn_id: 't' });
  assert.equal(s.apply({ type: 'text_delta', turn_id: 't', delta: 'x' }), false);
});

test('cancelled done', () => {
  const s = new TurnState('t');
  s.apply({ type: 'done', turn_id: 't', cancelled: true });
  assert.ok(s.done && s.cancelled);
});

test('errors end the turn, file/image errors do not', () => {
  const a = new TurnState('t');
  a.apply({ type: 'error', turn_id: 't', code: 'file.too_large', message: '' });
  assert.equal(a.done, false);
  assert.equal(a.error.code, 'file.too_large');
  const b = new TurnState('t');
  b.apply({ type: 'error', code: 'ws.closed' });           // connection level, no turn_id
  assert.ok(b.done);
});

test('re-attach: turn_state streaming replaces the text, a finished one ends the turn', () => {
  const s = new TurnState('t');
  s.apply({ type: 'text_delta', turn_id: 't', delta: 'Hel' });
  assert.equal(s.apply({ type: 'turn_started', turn_id: 't', conversation_id: 'c1' }), false);
  assert.equal(s.conversationId, 'c1');
  assert.ok(s.apply({ type: 'turn_state', turn_id: 't', status: 'streaming', text: 'Hello wor', status_text: '' }));
  assert.equal(s.text, 'Hello wor');
  assert.equal(s.done, false);
  s.apply({ type: 'text_delta', turn_id: 't', delta: 'ld' });
  assert.equal(s.text, 'Hello world');
  const d = new TurnState('t');
  d.apply({ type: 'turn_state', turn_id: 't', status: 'done' });
  assert.ok(d.done && !d.error);
  const e = new TurnState('t');
  e.apply({ type: 'turn_state', turn_id: 't', status: 'error', error: 'interrupted' });
  assert.ok(e.done && e.error.code === 'interrupted');
});

test('small file → one `file` message, base64 of the bytes', () => {
  const bytes = new TextEncoder().encode('hello');
  const msgs = fileMessages('t', 'a.txt', 'text/plain', bytes);
  assert.deepEqual(msgs, [{ type: 'file', turn_id: 't', name: 'a.txt', mime: 'text/plain', data_b64: 'aGVsbG8=' }]);
});

test('big file → start, chunks ≤ FILE_CHUNK, end; bytes reassemble', () => {
  const size = FILE_SINGLE_MAX + FILE_CHUNK + 10;
  const bytes = new Uint8Array(size).map((_, i) => i % 251);
  const msgs = fileMessages('t', 'b.bin', 'application/octet-stream', bytes);
  assert.equal(msgs[0].type, 'file_start');
  assert.equal(msgs[0].size, size);
  assert.equal(msgs.at(-1).type, 'file_end');
  const chunks = msgs.filter(m => m.type === 'file_chunk');
  assert.equal(chunks.length, Math.ceil(size / FILE_CHUNK));
  const back = Buffer.concat(chunks.map(c => Buffer.from(c.data_b64, 'base64')));
  assert.ok(chunks.every(c => Buffer.from(c.data_b64, 'base64').length <= FILE_CHUNK));
  assert.ok(back.equals(Buffer.from(bytes)));
  assert.ok(msgs.every(m => m.turn_id === 't'));
});

test('toBase64 handles buffers larger than the argument limit', () => {
  const big = new Uint8Array(300000).fill(65);
  assert.equal(Buffer.from(toBase64(big), 'base64').length, 300000);
});

test('checkFiles mirrors the server limits', () => {
  assert.equal(checkFiles([]), '');
  assert.equal(checkFiles(new Array(6).fill({ size: 1 })), 'count');
  assert.equal(checkFiles([{ size: 0 }]), 'empty');
  assert.equal(checkFiles([{ size: 51 * 1024 * 1024 }]), 'size');
});

test('groupConversations: pinned first, then by day buckets', () => {
  const now = new Date(2026, 9, 7, 15, 0, 0).getTime() / 1000;
  const h = 3600;
  const list = [
    { id: 'a', updated_at: now - h },
    { id: 'p', updated_at: now - 40 * 24 * h, pinned: true },
    { id: 'b', updated_at: now - 20 * h },          // yesterday
    { id: 'c', updated_at: now - 4 * 24 * h },
    { id: 'd', updated_at: now - 20 * 24 * h },
    { id: 'e', updated_at: now - 90 * 24 * h },
  ];
  const g = groupConversations(list, now);
  assert.deepEqual(g.map(x => [x.key, x.items.map(i => i.id)]), [
    ['pinned', ['p']], ['today', ['a']], ['yesterday', ['b']], ['week', ['c']],
    ['month', ['d']], ['older', ['e']],
  ]);
});

test('safeSnippet keeps only <mark>, re-escapes the rest', () => {
  assert.equal(safeSnippet('a &lt;b&gt; <mark>hit</mark> <img src=x>'),
               'a &lt;b&gt; <mark>hit</mark> &lt;img src=x&gt;');
  assert.equal(safeSnippet('&amp;lt;'), '&amp;lt;');
});

test('branch helpers', () => {
  const m = { id: 'b', siblings: { ids: ['a', 'b', 'c'], index: 1 } };
  assert.equal(siblingTarget(m, -1), 'a');
  assert.equal(siblingTarget(m, 1), 'c');
  assert.equal(siblingTarget({ siblings: { ids: ['a', 'b'], index: 1 } }, 1), null);
  assert.equal(siblingTarget({ id: 'x' }, 1), null);
  assert.equal(editParent({ parent_id: 'p1' }), 'p1');
  assert.equal(editParent({ parent_id: null }), 'root');
});

test('wsUrl follows the page scheme', () => {
  assert.equal(wsUrl({ protocol: 'https:', host: 'brain.example.org' }), 'wss://brain.example.org/assist/v1/assist/ws');
  assert.equal(wsUrl({ protocol: 'http:', host: '10.0.0.2:8769' }), 'ws://10.0.0.2:8769/assist/v1/assist/ws');
});

test('exportName', () => {
  assert.equal(exportName('Città & caffè: piano!', 'abc'), 'citta-caffe-piano.md');
  assert.equal(exportName('', 'abcdef1234'), 'conversation-abcdef12.md');
});

test('a live Deep Research of the chat on screen is adopted only when idle (SPEC §76.5)', () => {
  const msg = { type: 'turn_started', turn_id: 'research-abc', conversation_id: 'c1' };
  assert.equal(adoptsResearchTurn(msg, null, 'c1'), true);
  const done = new TurnState('t1'); done.done = true;
  assert.equal(adoptsResearchTurn(msg, done, 'c1'), true);
  assert.equal(adoptsResearchTurn(msg, new TurnState('t1'), 'c1'), false);   // our turn running
  assert.equal(adoptsResearchTurn(msg, null, 'c2'), false);                  // another chat
  assert.equal(adoptsResearchTurn({ ...msg, turn_id: 'followup-1' }, null, 'c1'), false);
  assert.equal(adoptsResearchTurn({ ...msg, type: 'status' }, null, 'c1'), false);
});

test('additive `v` and `seq` on stream events change nothing (SPEC §843.2)', () => {
  const s = new TurnState('t1');
  const plain = [
    { type: 'status', turn_id: 't1', text: 'Searching…' },
    { type: 'text_delta', turn_id: 't1', delta: 'Hel' },
    { type: 'text_delta', turn_id: 't1', delta: 'lo' },
    { type: 'done', turn_id: 't1', conversation_id: 'c1', message_id: 'm9', timings: {} },
  ];
  const t = new TurnState('t1');
  plain.forEach(m => s.apply(m));
  plain.forEach((m, i) => t.apply({ ...m, v: 1, seq: i + 1 }));
  assert.equal(t.text, s.text);
  assert.equal(t.text, 'Hello');
  assert.equal(t.done, s.done);
  assert.equal(t.messageId, 'm9');
});
