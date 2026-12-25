// SPDX-License-Identifier: MPL-2.0
// ERI Mail new web client: what the classic Posta showed and this client did not (docs/dev/eri-mail-classic-audit.md): the note on a
// thread that was cut, the audience of a mailbox, why a mailbox is read live. Real en and it catalogs; invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_mail-app-h.mjs';
import { readingHtml } from '../js/mail-app/reading.js';
import { accountCardHtml } from '../js/mail-app/settings.js';
import { escHtml as e } from '../js/finance/esc.js';
import { ACCOUNTS } from '../js/mail-app/fixtures.js';

const ctx = { open: new Set(), hidden: false, remote: { once: new Set(), always: new Set() }, caps: {}, lang: 'en', now: new Date(), viewMode: {}, htmlUrl: () => '' };
const th = over => ({ id: 't', mailbox: 'demo-gmail', subject: 'S', messages: [{ id: 'm', from: { name: 'A', addr: 'a@x.example' }, to: [], cc: [], date: '2026-12-01T10:00:00Z', text: 'hi', attachments: [], auth: {} }], extractions: [], ...over });

test('a thread cut at 40 messages says so; a whole one does not', () => {
  for (const lang of ['en', 'it']) {
    const h = makeH(lang);
    const cut = readingHtml(h, th({ truncated: true }), { ...ctx, lang });
    assert.ok(cut.includes(e(h.t('mail.app.thread_truncated'))) && cut.includes('role="note"'));
    assert.ok(!readingHtml(h, th(), { ...ctx, lang }).includes(e(h.t('mail.app.thread_truncated'))));
  }
});

test('the account card says who may read the mailbox and why it is read live, and ignores a note code it does not know', () => {
  for (const lang of ['en', 'it']) {
    const h = makeH(lang);
    const base = { ...ACCOUNTS[0], mode: 'live', audience: { label: 'chat_read', agents: ['a', 'b'] }, mode_note: 'mail.store_key_missing' };
    const html = accountCardHtml(h, base, { jobs: {}, hidden: false });
    assert.ok(html.includes(e(h.t('mail.app.set.aud.chat_read') + ' ' + h.t('mail.app.set.aud.plus_agents', { n: 2 }))));
    assert.ok(html.includes(e(h.t('mail.app.set.mode_note.store_key_missing'))) && html.includes(e(h.t('mail.app.set.live_note'))));
    const odd = accountCardHtml(h, { ...base, audience: { label: 'from_the_future' }, mode_note: 'mail.something_new' }, { jobs: {}, hidden: false });
    assert.ok(odd.includes(e(h.t('mail.app.set.aud.only_you'))) && !odd.includes('something_new'));
    const none = accountCardHtml(h, { ...ACCOUNTS[0], mode: 'index' }, { jobs: {}, hidden: false });
    assert.ok(!none.includes(e(h.t('mail.app.set.live_note'))) && !none.includes(e(h.t('mail.app.set.aud_hint'))));
  }
});
