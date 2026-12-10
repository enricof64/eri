// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §263: the composer card's model — fields, chips, undo/redo, the state machine.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { MailDraft, cleanMailCard, parseAddresses, validAddress, PRESETS, MAX_RECIPIENTS } from '../js/chat/mail-card.js';

const ID = 'mc_' + 'a'.repeat(32);
const NONCE = 'b'.repeat(32);
const card = (o = {}) => ({
  id: ID, state: 'draft', account: 'box', to: ['mario@example.com'], cc: [], subject: 'Cena', body: 'Sabato?',
  attempt: 0, window_s: 10, from_options: [{ name: 'box', email: 'erin@example.com' }, { name: 'alt', email: 'erin@alt.example.org' }],
  warnings: [], ...o,
});

test('cleanMailCard accepts only a well formed id and nonce', () => {
  assert.deepEqual(cleanMailCard({ id: ID, nonce: NONCE }), { id: ID, nonce: NONCE });
  for (const bad of [null, {}, { id: 'x', nonce: NONCE }, { id: ID, nonce: 'zz' }, { id: ID + 'x', nonce: NONCE }, { id: ID }]) {
    assert.equal(cleanMailCard(bad), null);
  }
});

test('addresses: split, validate, reject header injection', () => {
  assert.deepEqual(parseAddresses('a@x.org, b@y.org;c@z.org  d@w.org'), { ok: ['a@x.org', 'b@y.org', 'c@z.org', 'd@w.org'], bad: [] });
  assert.deepEqual(parseAddresses('<a@x.org> nope'), { ok: ['a@x.org'], bad: ['nope'] });
  assert.equal(validAddress('a@x.org\nBcc: e@x.org'), false);
  assert.equal(validAddress('a b@x.org'), false);
  assert.equal(validAddress('a@x'), false);
});

test('chips: add, dedupe across To and Cc, remove, cap', () => {
  const m = new MailDraft(card(), NONCE);
  let r = m.addRecipients('to', 'luca@example.org, MARIO@example.com');
  assert.deepEqual(r.added, ['luca@example.org']);          // mario is already there (case-insensitive)
  r = m.addRecipients('cc', 'luca@example.org anna@example.org');
  assert.deepEqual(m.cc, ['anna@example.org']);             // luca is in To: no duplicate in Cc
  assert.equal(m.removeRecipient('to', 'LUCA@example.org'), true);
  assert.deepEqual(m.to, ['mario@example.com']);
  assert.deepEqual(m.addRecipients('to', 'bad address@').bad.length > 0, true);
  const many = Array.from({ length: MAX_RECIPIENTS + 3 }, (_, i) => `u${i}@example.org`).join(' ');
  r = m.addRecipients('cc', many);
  assert.equal(r.over, true);
  assert.equal(m.to.length + m.cc.length, MAX_RECIPIENTS);
});

test('undo/redo: typing in one field is one step; a chip is its own step', () => {
  const m = new MailDraft(card(), NONCE);
  m.setBody('Sabato? ');
  m.setBody('Sabato? Alle 8.');
  m.setBody('Sabato? Alle 8. Ok?');
  assert.equal(m.past.length, 1);
  m.addRecipients('to', 'luca@example.org');
  m.setSubject('Cena di sabato');
  assert.equal(m.canUndo, true);
  assert.equal(m.undo(), true);
  assert.equal(m.subject, 'Cena');
  assert.equal(m.undo(), true);
  assert.deepEqual(m.to, ['mario@example.com']);
  assert.equal(m.undo(), true);
  assert.equal(m.body, 'Sabato?');
  assert.equal(m.canUndo, false);
  assert.equal(m.redo(), true);
  assert.equal(m.body, 'Sabato? Alle 8. Ok?');
  m.setSubject('Altro');                      // an edit after undo clears the redo stack
  assert.equal(m.canRedo, false);
});

test('help me write: one undoable step, subject kept when the answer has none, line breaks stripped', () => {
  const m = new MailDraft(card(), NONCE);
  m.applyRewrite({ subject: '', body: 'Cena sabato?' });
  assert.equal(m.subject, 'Cena');
  assert.equal(m.body, 'Cena sabato?');
  m.applyRewrite({ subject: 'A\nBcc: x@y.org', body: 'ok' });
  assert.equal(m.subject.includes('\n'), false);
  m.undo(); m.undo();
  assert.equal(m.body, 'Sabato?');
  assert.deepEqual(PRESETS.map(p => p.key), ['shorter', 'formal', 'english']);
});

test('what can be sent: recipient, body, caps, mailbox', () => {
  const m = new MailDraft(card(), NONCE);
  assert.equal(m.problem(), '');
  m.removeRecipient('to', 'mario@example.com');
  assert.equal(m.problem(), 'recipient');
  assert.equal(m.canSend, false);
  m.addRecipients('to', 'luca@example.org');
  m.setBody('   ');
  assert.equal(m.problem(), 'body');
  m.setBody('x'.repeat(9000));
  assert.equal(m.body.length, 8000);        // capped as typed
  assert.equal(m.problem(), '');
  const body = m.sendBody('now');
  assert.deepEqual(Object.keys(body).sort(), ['account', 'fields', 'mode', 'nonce']);
  assert.deepEqual(Object.keys(body.fields).sort(), ['body', 'cc', 'subject', 'to']);
});

test('from: only the person\'s own mailboxes can be chosen', () => {
  const m = new MailDraft(card(), NONCE);
  assert.equal(m.fromEmail, 'erin@example.com');
  assert.equal(m.setAccount('eri'), false);                  // not an option
  assert.equal(m.setAccount('alt'), true);
  assert.equal(m.sendBody().account, 'alt');
});

test('state machine: draft -> sending(window) -> sent', () => {
  const m = new MailDraft(card(), NONCE);
  assert.equal(m.editable, true);
  m.begin('sending');
  assert.equal(m.editable, false);                           // no second click while the request is out
  m.fold(card({ state: 'sending', attempt: 1, undo_left_s: 10 }), 1000);
  m.end();
  assert.equal(m.state, 'sending');
  assert.equal(m.editable, false);
  assert.equal(m.polling, true);
  assert.equal(m.secondsLeft(1000), 10);
  assert.equal(m.secondsLeft(7500), 4);
  assert.equal(m.secondsLeft(20000), 0);
  m.fold(card({ state: 'sent', attempt: 1, result: 'Sent from erin@example.com.' }), 12000);
  assert.equal(m.terminal, true);
  assert.equal(m.polling, false);
  assert.equal(m.canUndo, false);
  assert.equal(m.setBody('late edit'), false);               // a sent card is not editable
});

test('state machine: sending -> undone -> editable again, edits kept, new attempt', () => {
  const m = new MailDraft(card(), NONCE);
  m.setBody('Versione A');
  m.fold(card({ state: 'sending', attempt: 1, undo_left_s: 8, body: 'Versione A' }), 0);
  m.fold(card({ state: 'undone', attempt: 1, body: 'Versione A' }), 2000);
  assert.equal(m.state, 'undone');
  assert.equal(m.editable, true);
  m.setBody('Versione B');
  assert.equal(m.sendBody().fields.body, 'Versione B');
  assert.equal(m.canSend, true);
});

test('state machine: a poll never eats what the person is typing; failed and unknown', () => {
  const m = new MailDraft(card(), NONCE);
  m.setBody('in corso');
  m.fold(card({ state: 'draft' }), 0);                       // a refresh while still a draft
  assert.equal(m.body, 'in corso');
  m.fold(card({ state: 'failed', result: 'no' }), 0);
  assert.equal(m.editable, true);                            // nothing went out: can be fixed and sent again
  m.fold(card({ state: 'unknown', result: 'check Sent' }), 0);
  assert.equal(m.editable, false);
  assert.equal(m.terminal, true);                            // never offered a second send
});

test('the sent text comes from the server, not from the local edits', () => {
  const m = new MailDraft(card(), NONCE);
  m.setBody('locale');
  m.fold(card({ state: 'sent', body: 'inviato davvero', to: ['x@example.org'] }), 0);
  assert.equal(m.body, 'inviato davvero');
  assert.deepEqual(m.to, ['x@example.org']);
});

test('warnings: new and external recipients', () => {
  const m = new MailDraft(card({ warnings: [{ address: 'Mario@Example.com', new: true, external: false }] }), NONCE);
  assert.deepEqual(m.warningFor('mario@example.com'), { new: true, external: false });
  assert.equal(m.warningFor('other@example.com'), null);
  assert.equal(m.hasWarnings, true);
});

test('copy text: headers and body, no nonce', () => {
  const m = new MailDraft(card(), NONCE);
  const t = m.copyText();
  assert.match(t, /^From: erin@example.com\nTo: mario@example.com\nSubject: Cena\n\nSabato\?$/);
  assert.equal(t.includes(NONCE), false);
});

// ── SPEC §865: dispatching, attachments, the pending address ────────────────

const files = (...f) => ({ files: f, count: f.length, total: 0, limits: { files: 3, total_bytes: 1000 }, over: '' });
const att = (i, o = {}) => ({ i, name: `f${i}.pdf`, size: 100, source: 'attachment', kind: 'pdf', include: true, problem: '', ...o });

test('dispatching is its own state: not editable, polled, never offered a second Send', () => {
  const m = new MailDraft(card({ state: 'sending', undo_left_s: 4 }), NONCE);
  m.fold(card({ state: 'dispatching', attempt: 1 }), Date.now());
  assert.equal(m.state, 'dispatching');
  assert.equal(m.editable, false);
  assert.equal(m.polling, true);
  assert.equal(m.dispatching, true);
  assert.equal(m.canSend, false);
  m.fold(card({ state: 'sent', attempt: 1, result: 'Sent from erin@example.com.' }), Date.now());
  assert.equal(m.polling, false);
  assert.equal(m.terminal, true);
});

test('attachments: counted, totalled, removed and restored by position, sent as the kept positions', () => {
  const m = new MailDraft(card({ attachments: files(att(0), att(1, { size: 300, kind: 'image' }), att(2, { source: 'artifact' })) }), NONCE);
  assert.equal(m.attachCount, 3);
  assert.equal(m.attachTotal, 500);
  assert.equal(m.setAttachment(1, false), true);
  assert.equal(m.attachCount, 2);
  assert.equal(m.attachTotal, 200);
  assert.deepEqual(m.sendBody().fields.attachments, [0, 2]);
  assert.deepEqual(m.rewriteBody('x').fields.attachments, [0, 2]);
  assert.equal(m.setAttachment(9, false), false);            // a position the card does not hold
  assert.equal(m.setAttachment(1, true), true);
  assert.deepEqual(m.sendBody().fields.attachments, [0, 1, 2]);
  assert.match(m.copyText(), /Attachments: f0\.pdf, f1\.pdf, f2\.pdf/);
});

test('a card without attachments sends no `attachments` field (older servers, plain mail)', () => {
  const m = new MailDraft(card(), NONCE);
  assert.equal('attachments' in m.sendBody().fields, false);
});

test('attachments: the caps and a vanished file stop the Send, a blocked one only warns', () => {
  const m = new MailDraft(card({ attachments: files(att(0, { size: 600 }), att(1, { size: 600 }), att(2, { size: 10 })) }), NONCE);
  assert.equal(m.attachOver, 'size');
  assert.equal(m.problem(), 'attach_size');
  m.setAttachment(1, false);
  assert.equal(m.problem(), '');
  m.setAttachment(1, true); m.setAttachment(0, false); m.setAttachment(1, false);
  m.fold(card({ attachments: files(att(0), att(1), att(2), att(3)) }), 0, true);
  assert.equal(m.attachOver, 'count');
  assert.equal(m.problem(), 'attach_count');
  const g = new MailDraft(card({ attachments: files(att(0, { problem: 'gone' })) }), NONCE);
  assert.equal(g.problem(), 'attach_gone');
  g.setAttachment(0, false);
  assert.equal(g.problem(), '');
  const b = new MailDraft(card({ attachments: files(att(0, { problem: 'blocked' })) }), NONCE);
  assert.equal(b.problem(), '');                            // the server decides; the card shows the warning
});

test('after a failed send the person keeps their ticks and the server\'s per-file problems arrive', () => {
  const m = new MailDraft(card({ attachments: files(att(0), att(1)) }), NONCE);
  m.setAttachment(0, false);
  m.fold(card({ state: 'failed', result: 'Not sent', attachments: files(att(0), att(1, { problem: 'blocked' })) }), 0);
  assert.equal(m.state, 'failed');
  assert.equal(m.editable, true);
  assert.equal(m.attach[0].include, false);                 // kept
  assert.equal(m.attach[1].problem, 'blocked');
  assert.equal(m.attach[1].source, 'attachment');
});

test('unknown problem and source values are normalised, never trusted', () => {
  const m = new MailDraft(card({ attachments: files(att(0, { problem: '<img onerror=x>', source: 'evil', kind: 'html' })) }), NONCE);
  assert.equal(m.attach[0].problem, '');
  assert.equal(m.attach[0].source, 'other');
  assert.equal(m.attach[0].kind, 'other');
});

test('an address typed but not confirmed is added on Send, or the Send stops', () => {
  const m = new MailDraft(card({ cc: [] }), NONCE);
  let r = m.flushPending({ cc: 'gianna@example.org' });
  assert.equal(r.ok, true);
  assert.deepEqual(m.cc, ['gianna@example.org']);
  assert.deepEqual(m.sendBody().fields.cc, ['gianna@example.org']);
  r = m.flushPending({ to: 'not-an-address' });
  assert.equal(r.ok, false);
  assert.deepEqual(r.bad, ['not-an-address']);
  assert.equal(r.field, 'to');
  assert.equal(m.flushPending({ to: '', cc: '   ' }).ok, true);
  const many = Array.from({ length: MAX_RECIPIENTS + 2 }, (_, i) => `u${i}@example.org`).join(' ');
  assert.equal(m.flushPending({ cc: many }).over, true);
});
