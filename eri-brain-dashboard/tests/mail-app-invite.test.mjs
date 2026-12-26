// SPDX-License-Identifier: MPL-2.0
// ERI Mail M9 slice 1a: the calendar invitation card in the reading pane. Pure builders on the real catalogs; invented data.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_mail-app-h.mjs';
import { hasInvite, whenText, inviteHtml } from '../js/mail-app/invite.js';
import { readingHtml } from '../js/mail-app/reading.js';
import { createSource } from '../js/mail-app/source.js';
import { createClient } from '../js/mail/client.js';

const INV = { method: 'REQUEST', title: 'Planning <b>Q1</b>', start: '2026-12-30T10:00:00+01:00', end: '2026-12-30T11:00:00+01:00', all_day: false, tz: 'Europe/Paris', tz_unknown: false,
  place: 'Room 4', recurring: false, cancelled: false, organizer: { name: 'Ada', addr: 'ada@example.org' }, attendees: [{ addr: 'a@example.org' }, { addr: 'b@example.org' }], me: 'TENTATIVE' };

test('hasInvite: a calendar part or an .ics file, nothing else', () => {
  assert.equal(hasInvite({ attachments: [{ mime: 'text/calendar', name: 'invite.ics' }] }), true);
  assert.equal(hasInvite({ attachments: [{ mime: 'application/octet-stream', name: 'meeting.ICS' }] }), true);
  assert.equal(hasInvite({ attachments: [{ mime: 'application/pdf', name: 'a.pdf' }] }), false);
  assert.equal(hasInvite({}), false);
});

test('whenText: the person\'s zone, one day or two, all day, and a time without a zone is shown as written', () => {
  const a = whenText(INV, 'en', 'UTC');
  assert.equal(a.exact, true); assert.match(a.text, /December 30, 2026/); assert.match(a.text, /9:00 AM – 10:00 AM/);
  assert.match(whenText({ ...INV, end: '2026-12-31T11:00:00+01:00' }, 'en', 'UTC').text, /December 31, 2026/);
  assert.match(whenText({ ...INV, all_day: true, start: '2026-12-31', end: null }, 'en').text, /December 31, 2026/);
  const f = whenText({ ...INV, start: '2026-12-30T10:00:00', end: null, tz: '' }, 'en', 'UTC');
  assert.deepEqual([f.exact, f.text], [false, '2026-12-30 10:00']);
});

test('inviteHtml: the facts, the person\'s answer, notes; nothing from the invitation becomes markup; no answer button yet', () => {
  const h = makeH();
  const html = inviteHtml(h, INV, { lang: 'en', tz: 'UTC' });
  assert.ok(html.includes('Calendar invitation') && html.includes('Room 4') && html.includes('Ada &lt;ada@example.org&gt;') && html.includes('2 people') && html.includes('Maybe'));
  assert.ok(html.includes('Planning &lt;b&gt;Q1&lt;/b&gt;') && !html.includes('<b>Q1'));
  assert.ok(!/<button|<a /.test(html) && html.includes('not available yet'));
  assert.ok(inviteHtml(h, { ...INV, cancelled: true }, { lang: 'en' }).includes('cancelled this event') && inviteHtml(h, { ...INV, cancelled: true }, {}).includes('ma-invite-off'));
  assert.ok(inviteHtml(h, { ...INV, start: '2026-12-30T10:00:00', tz: 'Romance Standard Time', tz_unknown: true }, {}).includes('Romance Standard Time'));
  assert.equal(inviteHtml(h, null, {}), '');
  const it = inviteHtml(makeH('it'), INV, { lang: 'it', tz: 'UTC' });
  assert.ok(it.includes('Invito al calendario') && it.includes('Forse'));
  // one invitee is "1 person", not "1 people" (plural forms by count)
  const one = { ...INV, attendees: [{ addr: 'a@example.org' }] };
  assert.ok(inviteHtml(h, one, { lang: 'en', tz: 'UTC' }).includes('1 person') && !inviteHtml(h, one, { lang: 'en', tz: 'UTC' }).includes('1 people'));
  assert.ok(inviteHtml(makeH('it'), one, { lang: 'it', tz: 'UTC' }).includes('1 persona'));
});

test('the reading pane shows the card inside the open message, and hides it when the content is hidden', () => {
  const h = makeH();
  const thread = { id: 't', mailbox: 'demo-gmail', subject: 's', messages: [{ id: 'm1', from: { name: 'A', addr: 'a@example.org' }, to: [], date: '2026-12-20T09:00:00Z', text: 'hi', attachments: [{ id: 'p0', name: 'invite.ics', mime: 'text/calendar', size: 9 }] }] };
  const ctx = { open: new Set(['m1']), hidden: false, lang: 'en', now: new Date('2026-12-23T12:00:00Z'), viewMode: {}, remote: { once: new Set(), always: new Set() }, caps: {}, htmlUrl: () => '', invites: { m1: INV } };
  assert.ok(readingHtml(h, thread, ctx).includes('ma-invite'));
  assert.ok(!readingHtml(h, thread, { ...ctx, invites: {} }).includes('ma-invite'));
  assert.ok(!readingHtml(h, thread, { ...ctx, hidden: true }).includes('ma-invite'));
});

test('the live source asks the server for the invitation, and reads the features switch', async () => {
  const seen = [];
  const client = createClient({ transport: async (path, o) => { seen.push(path); if (path === '/v1/mail/features') return { invites: true }; if (path.endsWith('/invite')) return { invite: INV }; throw new Error('no'); } });
  const src = createSource({ demo: false, client });
  assert.equal((await src.flags()).invites, true);
  assert.equal((await src.invite('gmail-a1', 'g:m1')).title, INV.title);
  assert.ok(seen.includes('/v1/mail/mailboxes/gmail-a1/messages/g%3Am1/invite'));
  const off = createSource({ demo: false, client: createClient({ transport: async () => { throw new Error('404'); } }) });
  assert.equal((await off.flags()).invites, false);
  const none = createSource({ demo: false, client: createClient({ transport: async () => ({ invite: null }) }) });
  assert.equal(await none.invite('gmail-a1', 'g:m2'), null);
});

// ── M9 1b: answering ────────────────────────────────────────────────────────────────────────────────────────

import { answerBlockHtml } from '../js/mail-app/invite.js';
import { createAnswers, failText } from '../js/mail-app/invite-answer.js';

test('answer controls: only when the server has them, never for a cancelled event, review shows the recipient and says nothing is sent yet', () => {
  const h = makeH();
  const ctx = { lang: 'en', tz: 'UTC', mid: 'm1', answerOn: true };
  const html = inviteHtml(h, INV, ctx);
  assert.ok(['accept', 'tentative', 'decline'].every(r => html.includes(`data-resp="${r}"`)) && !html.includes('not available yet'));
  assert.ok(!inviteHtml(h, INV, { ...ctx, answerOn: false }).includes('data-resp') && inviteHtml(h, INV, { ...ctx, answerOn: false }).includes('not available yet'));
  assert.equal(answerBlockHtml(h, { ...INV, cancelled: true }, ctx), '');
  const card = { id: 'mc_1', to: ['ada@example.org'], subject: 'Accepted: Planning' };
  const rev = answerBlockHtml(h, INV, { ...ctx, answer: { phase: 'review', response: 'accept', card } });
  assert.ok(rev.includes('ada@example.org') && rev.includes('Nothing is sent until you press Send') && rev.includes('data-inv="send"') && rev.includes('data-inv="cancel"'));
  assert.ok(answerBlockHtml(h, INV, { ...ctx, answer: { phase: 'sent', card } }).includes('data-inv="undo"'));
  assert.ok(answerBlockHtml(h, INV, { ...ctx, answer: { phase: 'error', error: 'mail.invite_not_invited' } }).includes('forwarded'));
  const it = answerBlockHtml(makeH('it'), INV, { ...ctx, answer: { phase: 'error', error: 'mail.invite_occurrence' } });
  assert.ok(it.includes('calendario'));
  assert.equal(failText(h, 'no.such'), h.t('mail.app.invite.err.generic'));
});

test('the flow: prepare makes a draft, nothing is sent until Send, cancel discards, undo stops a sent one', async () => {
  const calls = [];
  const source = { inviteAnswer: {
    prepare: async (b, m, r) => { calls.push(['prepare', b, m, r]); return { card_id: 'mc_1', nonce: 'n1', card: { id: 'mc_1', account: 'a', to: ['ada@example.org'], subject: 'Accepted: P', body: 'x' } }; },
    send: async c => { calls.push(['send', c.id, c.nonce]); return { card: { state: 'sending', window_s: 10 } }; },
    undo: async c => { calls.push(['undo', c.id]); return {}; },
    discard: async c => { calls.push(['discard', c.id]); return {}; } } };
  let paints = 0; const toasts = [];
  const a = createAnswers({ source, repaint: () => { paints++; }, toast: x => toasts.push(x), t: k => k, win: {} });
  const btn = (inv, extra = {}) => ({ dataset: { inv, mid: 'm1', ...extra } });
  assert.equal(a.click({ dataset: {} }, null), false);
  a.click(btn('answer', { resp: 'accept' }), { mailbox: 'box1' });
  await new Promise(r => setImmediate(r));
  assert.equal(a.state.m1.phase, 'review'); assert.deepEqual(calls, [['prepare', 'box1', 'm1', 'accept']]);       // a draft only
  a.click(btn('cancel'), null);
  await new Promise(r => setImmediate(r));
  assert.equal(a.state.m1, undefined); assert.deepEqual(calls.at(-1), ['discard', 'mc_1']);
  a.click(btn('answer', { resp: 'decline' }), { mailbox: 'box1' }); await new Promise(r => setImmediate(r));
  a.click(btn('send'), null); await new Promise(r => setImmediate(r));
  assert.equal(a.state.m1.phase, 'sent'); assert.deepEqual(calls.at(-1), ['send', 'mc_1', 'n1']);
  a.click(btn('undo'), null); await new Promise(r => setImmediate(r));
  assert.equal(a.state.m1, undefined); assert.deepEqual(calls.at(-1), ['undo', 'mc_1']); assert.equal(toasts.length, 1);
});

test('a refusal from the server shows in words and leaves the buttons to try again', async () => {
  const source = { inviteAnswer: { prepare: async () => { throw Object.assign(new Error('x'), { code: 'mail.invite_cancelled' }); } } };
  const a = createAnswers({ source, repaint() {}, toast() {}, t: k => k, win: {} });
  a.click({ dataset: { inv: 'answer', mid: 'm1', resp: 'accept' } }, { mailbox: 'b' });
  await new Promise(r => setImmediate(r));
  assert.deepEqual([a.state.m1.phase, a.state.m1.error], ['error', 'mail.invite_cancelled']);
  assert.ok(answerBlockHtml(makeH(), INV, { mid: 'm1', answerOn: true, answer: a.state.m1 }).includes('data-resp="accept"'));
});

test('the source: flags carry the answer switch and the send is the card route with its nonce', async () => {
  const seen = [];
  const client = createClient({ transport: async (path, o) => { seen.push([path, o && o.method, o && o.body]); if (path === '/v1/mail/features') return { invites: true, invite_answers: true }; return { card: {} }; } });
  const src = createSource({ demo: false, client });
  const fl = await src.flags(); assert.ok(fl.invites === true && fl.inviteAnswers === true);
  await src.inviteAnswer.prepare('box1', 'g:m1', 'accept');
  await src.inviteAnswer.send({ id: 'mc_1', nonce: 'n1', account: 'box1', to: ['a@example.org'], subject: 's', body: 'b' });
  assert.deepEqual(seen[1], ['/v1/mail/mailboxes/box1/messages/g%3Am1/invite/answer', 'POST', { response: 'accept' }]);
  assert.equal(seen[2][0], '/v1/mail/cards/mc_1/send');
  assert.deepEqual(seen[2][2], { nonce: 'n1', mode: 'now', account: 'box1', fields: { to: ['a@example.org'], cc: [], subject: 's', body: 'b' } });
});
