// SPDX-License-Identifier: MPL-2.0
// ERI Mail web: every folder is reachable on a phone without the palette (a «Folders» tab and its sheet), and names are
// shown without the characters that flip or hide text (U+202A-202E, U+2066-2069, zero-width tricks).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { shellHtml, foldersSheetHtml } from '../js/mail-app/shell.js';
import { rowHtml } from '../js/mail-app/list.js';
import { resultRowHtml } from '../js/mail-app/search.js';
import { FOLDERS, parseRoute } from '../js/mail-app/router.js';
import { senderLabel } from '../js/mail/model.js';
import { cleanText } from '../js/mail/safe-text.js';
import { makeH } from './_mail-app-h.mjs';

const prefs = { density: 'comfortable', split: 'right', keys: true, hidden: false };

for (const lang of ['en', 'it']) {
  test(`${lang}: the narrow shell has a labelled Folders tab and a sheet with every destination`, () => {
    const h = makeH(lang);
    const html = shellHtml(h, parseRoute('#/inbox'), prefs, {});
    assert.match(html, new RegExp(`<button type="button" class="ma-tab-link" data-act="folders"[^>]*aria-controls="ma-folders"[^>]*>.*?<span>${h.t('mail.app.nav.folders')}</span>`));
    const sheet = html.slice(html.indexOf('id="ma-folders"'));
    for (const f of FOLDERS) assert.ok(sheet.includes(`href="#/${f.id}"`), `folder ${f.id} is in the sheet`);
    for (const id of ['agents', 'legacy']) assert.ok(sheet.includes(`href="#/${id}"`), id);
    assert.ok(sheet.includes('href="#/settings'), 'settings');
    assert.ok(sheet.includes(h.t('mail.app.nav.agents')) && sheet.includes('role="dialog"') && sheet.includes('aria-modal="true"'));
  });
}

test('the sheet marks the current destination and counts; embedded has no sheet and no tab bar', () => {
  const h = makeH();
  const sheet = foldersSheetHtml(h, parseRoute('#/archive'), { inbox: 3 });
  assert.match(sheet, /href="#\/archive" aria-current="page"/);
  assert.match(sheet, /<b class="ma-count">3<\/b>/);
  const tab = shellHtml(h, parseRoute('#/spam'), prefs, {});
  assert.match(tab, /data-act="folders"[^>]*aria-current="true"/);
  const emb = shellHtml(h, parseRoute('#/inbox'), prefs, { embed: true });
  assert.ok(!emb.includes('ma-folders') && !emb.includes('ma-tabbar'));
});

test('the commands button keeps its label on a phone (only the shortcut hint is hidden)', () => {
  const css = readFileSync(new URL('../css/mail-app.css', import.meta.url), 'utf8');
  assert.ok(/\.ma-pal-open kbd \{ display: none; \}/.test(css));
  assert.ok(!/\.ma-pal-open span:not\(\.ms\)/.test(css));
});

test('cleanText removes direction overrides, isolates and zero-width tricks, and keeps emoji joiners and ordinary text', () => {
  assert.equal(cleanText('‮evil‬'), 'evil');
  assert.equal(cleanText('a⁦b⁧c⁨d⁩e'), 'abcde');
  assert.equal(cleanText('pay​pal‎‏⁠﻿؜'), 'paypal');
  assert.equal(cleanText('‪‫‭'), '');
  assert.equal(cleanText('👨‍👩‍👧 Élodie مرحبا'), '👨‍👩‍👧 Élodie مرحبا');
  assert.equal(cleanText(null), '');
  assert.equal(cleanText(undefined), '');
});

test('list, search and the sender line never show the control characters', () => {
  const h = makeH();
  const r = { key: 'k', subject: 'Re: ‮gnp.exe‬ ​invoice', snippet: '', count: 1, date: '2026-12-01T10:00:00+00:00', from: { name: '‮live‬ ⁦x⁩', addr: 'a@example.test' }, flags: [], triage: { label: 'unknown' } };
  const bad = /[‪-‮⁦-⁩​‎‏⁠﻿]/;
  assert.ok(!bad.test(rowHtml(h, r, { account: null, hidden: false, lang: 'en', now: new Date('2026-12-02') })));
  assert.ok(!bad.test(resultRowHtml(h, r, { terms: [], account: null, hidden: false, lang: 'en', now: new Date('2026-12-02') })));
  assert.equal(senderLabel(r), 'live x');
});

test('names are isolated in the stylesheet', () => {
  const css = readFileSync(new URL('../css/mail-app.css', import.meta.url), 'utf8');
  assert.ok(/\.ma-from, \.ma-subject, \.ma-mfrom, #ma-read-title \{ unicode-bidi: isolate; \}/.test(css));
});
