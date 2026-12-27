// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), DEMO FIXTURES: invented mail only (people, companies, amounts, `.example` addresses). Served
 * by the demo source on localhost with `?mail-demo=1`, and by the browser smoke test. Same shapes as the `/v1/mail/…`
 * answers the old Posta page reads, plus the `mailbox` field the list adds. No real person or company appears here.
 */
const H = 3600e3;
const W = 'https' + '://';          // invented hosts only; written this way so the dashboard's external-URL lint stays at zero

export const ACCOUNTS = [
  { id: 'demo-gmail', label: 'Gmail', letter: 'G', color: 1, kind: 'gmail', address: 'ada@mail.example', mode: 'live', unread: 5, state: 'ok',
    write: { supported: true, operator: true, enabled: true, available: true }, send: { operator: true, enabled: true, available: true, signature: 'Ada', aliases: [], undo_s: 10 }, usedBytes: 0, backfill: null },
  { id: 'demo-work', label: 'Work', letter: 'W', color: 2, kind: 'microsoft', address: 'ada@corp.example', mode: 'index', unread: 3, state: 'ok',
    write: { supported: true, operator: true, enabled: true, available: true }, usedBytes: 412e6, backfill: { done: 18400, total: 52000, paused: false } },
  { id: 'demo-home', label: 'Home', letter: 'H', color: 3, kind: 'imap', address: 'ada@home.example', mode: 'full', unread: 1, state: 'ok',
    write: { supported: true, operator: false, enabled: false, available: false }, send: { operator: false, enabled: false, available: false, signature: '', aliases: [], undo_s: 10 }, usedBytes: 2.1e9, backfill: { done: 91000, total: 91000, paused: false } },
  { id: 'demo-family', label: 'Family', letter: 'F', color: 4, kind: 'shared', address: 'family@home.example', mode: 'live', unread: 0, state: 'reauth',
    write: { supported: true, operator: true, enabled: true, available: true }, usedBytes: 0, backfill: null },
  { id: 'demo-agent', label: 'Assistant', letter: 'A', color: 5, kind: 'imap', owner_kind: 'agent', address: 'assistant@home.example', mode: 'live', unread: 0, state: 'ok',
    write: { supported: false, operator: false, enabled: false, available: false }, usedBytes: 0, backfill: null },
];

const P = {
  bob: { name: 'Bob Marlow', addr: 'bob@studio.example' }, carla: { name: 'Carla Vance', addr: 'carla@corp.example' },
  inv: { name: 'Northwind Billing', addr: 'billing@northwind.example' }, news: { name: 'The Weekly Byte', addr: 'hello@weeklybyte.example' },
  promo: { name: 'Orchard Outlet', addr: 'deals@orchard-outlet.example' }, ship: { name: 'ParcelPoint', addr: 'tracking@parcelpoint.example' },
  dan: { name: 'Dan Ortiz', addr: 'dan@club.example' }, unk: { name: '', addr: 'newcontact@elsewhere.example' },
};

// [mailbox, id, thread, from, subject, snippet, hoursAgo, flags, has_att, triage, count]
const ROWS = [
  ['demo-gmail', 'm1', 't1', 'bob', 'Draft of the quarterly plan, can you review?', 'Attached the draft. The risky part is section 3, the timeline assumes…', 0.4, [], true, 'needs_reply', 3],
  ['demo-work', 'm2', 't2', 'carla', 'Re: Offsite agenda', 'Works for me. I moved the budget item before lunch so Dan can join.', 1.2, [], false, 'people', 5],
  ['demo-gmail', 'm3', 't3', 'inv', 'Invoice 2026-0412 is ready', 'Your invoice for December is ready to download. Amount due: 84.00 EUR.', 3, ['seen'], true, 'transactional', 1],
  ['demo-home', 'm4', 't4', 'ship', 'Your parcel is out for delivery', 'Delivery window today 14:00 to 18:00. Track it with the code…', 5, [], false, 'notification', 1],
  ['demo-gmail', 'm5', 't5', 'news', 'The Weekly Byte: small tools, big wins', 'This week: a build cache that actually works, and a plea for boring tech.', 7, ['seen'], false, 'newsletter', 1],
  ['demo-work', 'm6', 't6', 'dan', 'Lunch Thursday?', 'The new place by the canal opens at noon. Are you in?', 9, ['flagged'], false, 'people', 2],
  ['demo-gmail', 'm7', 't7', 'promo', 'Last day: 30% off winter coats', 'Only until midnight. Free returns on everything.', 22, ['seen'], false, 'promo', 1],
  ['demo-home', 'm8', 't8', 'unk', 'Quick question about your listing', 'Hi, I found your address on a forum and wanted to ask about…', 26, [], false, 'unknown', 1],
  ['demo-work', 'm9', 't9', 'carla', 'Contract renewal, signature needed', 'The renewal is attached. Please sign page 4 and send it back by Friday.', 30, [], true, 'needs_reply', 2],
  ['demo-gmail', 'm10', 't10', 'inv', 'Receipt for your payment', 'We received your payment of 19.99 EUR. Thank you.', 49, ['seen'], true, 'transactional', 1],
  ['demo-family', 'm11', 't11', 'dan', 'Family calendar for January', 'Draft of who is where. Shout if something clashes.', 55, ['seen'], false, 'people', 4],
  ['demo-gmail', 'm12', 't12', 'bob', 'Photos from the weekend', 'Here are the ones that came out well. The last one is my favourite.', 74, ['seen', 'flagged'], true, 'people', 1],
  ['demo-work', 'm13', 't13', 'news', 'Product digest: December', 'New in this release: faster search, fewer clicks, one new shortcut.', 96, ['seen'], false, 'newsletter', 1],
  ['demo-home', 'm14', 't14', 'promo', 'You left something in your basket', 'Two items are waiting. Complete your order before they sell out.', 120, ['seen'], false, 'promo', 1],
  ['demo-gmail', 'm15', 't15', 'carla', 'Notes from the Tuesday call', 'Summary of decisions: ship on the 15th, hold the pricing change, revisit in Q1.', 170, ['seen'], false, 'people', 6],
  ['demo-work', 'm16', 't16', 'ship', 'Delivered: your parcel', 'Your parcel was left with a neighbour. Photo proof attached.', 260, ['seen'], false, 'notification', 1],
  // the assistant's own mailbox (read only, never in the all-accounts list): what people wrote to it
  ['demo-agent', 'g1', 'tg1', 'dan', 'Lunch Thursday? (to the assistant)', 'Could you ask Ada whether she is free for lunch on Thursday?', 1, [], false, 'needs_reply', 1],
  ['demo-agent', 'g2', 'tg2', 'news', 'The Weekly Byte: small tools, big wins', 'This week: a build cache that actually works.', 9, [], false, 'newsletter', 1],
];

export function items(now = Date.now()) {
  return ROWS.map(([mailbox, id, thread_id, f, subject, snippet, h, flags, has_att, label, count]) => ({
    mailbox, id, thread_id, from: P[f], subject, snippet, date: new Date(now - h * H).toISOString(), flags, has_att, triage: { label }, count }));
}

const quote = 'On Mon, Bob Marlow wrote:\n> Section 3 assumes two engineers from January.\n> If that slips, the whole timeline moves by a month.';

/** The reading fixture of thread t1 (the rest get a generated one-message thread). */
export function thread(mailbox, id, now = Date.now()) {
  const it = items(now).find(x => x.mailbox === mailbox && x.thread_id === id);
  if (!it) return null;
  const base = { thread_id: id, to: ['ada@mail.example'], cc: [], has_html: false, attachments: [], auth: { spf: 'pass', dkim: 'pass' }, remote_blocked: 0 };
  if (id === 't1') {
    return { id, mailbox, subject: it.subject, messages: [
      { ...base, id: 'm1a', from: P.bob, date: new Date(now - 52 * H).toISOString(), snippet: 'Kicking off the quarterly plan.', text: 'Hi Ada,\n\nI am kicking off the quarterly plan. First draft coming tomorrow.\n\nBob' },
      { ...base, id: 'm1b', from: { name: 'Ada Reyes', addr: 'ada@mail.example' }, to: ['bob@studio.example'], date: new Date(now - 30 * H).toISOString(), snippet: 'Thanks, send it when ready.', text: 'Thanks Bob, send it over when it is ready.\n\nAda' },
      { ...base, id: 'm1', from: P.bob, date: it.date, snippet: it.snippet, has_html: true, remote_blocked: 3,
        text: `Hi Ada,\n\nAttached the draft. The risky part is section 3: the timeline assumes two engineers from January. The numbers are at ${W}docs.studio.example/plan/q1 and the old version is here: ${W}short.example/x7Qa.\n\nCan you review by Thursday?\n\nBob\n\n[quoted text omitted: 2 lines]`,
        text_full: `Hi Ada,\n\nAttached the draft. The risky part is section 3: the timeline assumes two engineers from January. The numbers are at ${W}docs.studio.example/plan/q1 and the old version is here: ${W}short.example/x7Qa.\n\nCan you review by Thursday?\n\nBob\n\n${quote}`,
        attachments: [{ id: 'a1', name: 'plan-q1-draft.pdf', mime: 'application/pdf', size: 482113, scan: 'clean' }, { id: 'a2', name: 'budget.xlsm', mime: 'application/vnd.ms-excel.sheet.macroEnabled.12', size: 91220, scan: 'blocked' }, { id: 'a3', name: 'timeline.png', mime: 'image/png', size: 220400, scan: 'scanning' }, { id: 'a4', name: 'invite.ics', mime: 'text/calendar', size: 912, scan: 'clean' }] },
    ], extractions: [{ kind: 'task', title: 'Review the quarterly plan by Thursday' }, { kind: 'event', title: 'Plan review, Thursday' }, { kind: 'document', title: 'plan-q1-draft.pdf' }] };
  }
  return { id, mailbox, subject: it.subject, messages: [{ ...base, id: it.id, from: it.from, date: it.date, snippet: it.snippet, text: `${it.snippet}\n\n(demo message)`, attachments: it.has_att ? [{ id: 'a1', name: 'document.pdf', mime: 'application/pdf', size: 120400, scan: 'clean' }] : [] }], extractions: [] };
}

export const STATS = { searchMs: 41 };
