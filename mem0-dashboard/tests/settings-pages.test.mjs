// SPDX-License-Identifier: AGPL-3.0-only
// Settings v2 pages (design doc §3): budget, coverage of every old section, where old links land, strings.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import * as P from '../js/tabs/settings-pages-model.js';
import { ROUTES, KNOWN_IDS } from '../js/settings-routes.js';

const DASH = join(dirname(fileURLToPath(import.meta.url)), '..');
const admin = { user_id: 'owner', is_admin: true };
const member = { user_id: 'member', is_admin: false };
const sectionIds = () => {
  const sis = readFileSync(join(DASH, 'js/tabs/sistema.js'), 'utf8');
  const block = sis.slice(sis.indexOf('const SECTIONS = ['), sis.indexOf('const sectionLabel'));
  return [...block.matchAll(/\{ id: '([a-z]+)'/g)].map(x => x[1]);
};

test('budget: at most 6 Me pages and 4 Admin pages', () => {
  assert.ok(P.PAGES.filter(p => p.area === 'me').length <= 6);
  assert.ok(P.PAGES.filter(p => p.area === 'admin').length <= 4);
});

test('nothing is removed: every old section is the body of some card (or an alias of one)', () => {
  const covered = new Set(P.PAGES.flatMap(p => p.cards.flatMap(P.legacyIds)));
  for (const id of sectionIds()) assert.ok(covered.has(id), `section ${id} has no card`);
});

test('a member never sees an Admin page, an administrator sees all; spaces and audit follow the rules', () => {
  assert.ok(P.visiblePages(member, true).every(p => p.area === 'me'));
  assert.equal(P.visiblePages(admin, true).length, P.PAGES.length);
  const cards = (me, sp) => P.visiblePages(me, sp).flatMap(p => p.cards.map(c => c.id));
  assert.ok(!cards(member, false).includes('spaces') && cards(member, true).includes('spaces'));
  assert.ok(cards(member, true).includes('audit') && !cards(admin, true).includes('audit'));
});

test('every old and canonical id lands on a page the person can see, for both roles', () => {
  for (const me of [admin, member]) {
    const pages = P.visiblePages(me, true);
    for (const id of KNOWN_IDS) {
      const l = P.locate(id, undefined, me, true);
      const page = pages.find(p => p.id === l.page);
      assert.ok(page, `${id} (${me.user_id}) -> ${l.page}`);
      if (l.card) assert.ok(page.cards.some(c => c.id === l.card), `${id} -> card ${l.card}`);
    }
  }
});

test('old ids land on the card that wraps their renderer', () => {
  assert.deepEqual(P.locate('proattivo', undefined, member, true), { page: 'me-notifications', card: 'proactive' });
  assert.equal(P.locate('mymodels', undefined, member, true).card, 'keys');
  assert.equal(P.locate('telefono', undefined, member, true).card, 'appset');
  assert.equal(P.locate('accessi', undefined, admin, true).card, 'grants');
  assert.equal(P.locate('gestisci', undefined, admin, true).page, 'admin-people');
  assert.deepEqual(P.locate('gestisci', undefined, member, true), { page: 'me-profile', card: 'audit' });
  assert.equal(P.locate('collegamenti', 'google', member, true).card, 'connections');
});

test('the importers and the interview land on the introduction card and name the flow step', () => {
  assert.deepEqual(P.locate('interview', undefined, member, true), { page: 'me-profile', card: 'introduction', step: 'intro' });
  assert.equal(P.locate('importai', undefined, member, true).step, 'memories');
  assert.equal(P.locate('importchats', undefined, admin, true).step, 'memories');
});

test('a restricted link for a member is never silent: nearest Me page plus a notice', () => {
  const l = P.locate('utenti', undefined, member, true);
  assert.equal(l.page, 'me-profile'); assert.equal(l.notice, 'admin_only'); assert.equal(l.card, null);
  assert.equal(P.locate('modelli', undefined, member, true).page, 'me-chat');
  assert.equal(P.locate('whatever', undefined, member, true).notice, 'unknown');
});

test('card summaries are one line and honest', () => {
  assert.equal(P.cardSummary('introduction', { onboarding: { flow: { status: 'done' } } }).tone, 'ok');
  assert.equal(P.cardSummary('introduction', { onboarding: { flow: { status: 'dismissed' } } }).key, 'settings2.sum.intro_skipped');
  assert.equal(P.cardSummary('introduction', {}), null, 'could not ask: say nothing');
  assert.deepEqual(P.cardSummary('connections', { linked: 2 }), { key: 'settings2.sum.connected', params: { count: 2 }, tone: 'ok' });
  assert.equal(P.cardSummary('connections', { linked: 0 }).tone, 'warn');
  assert.equal(P.cardSummary('connections', {}), null);
});

test('search matches titles case-insensitively; empty matches all', () => {
  assert.equal(P.matches('GOO', 'Google'), true);
  assert.equal(P.matches('zzz', 'Google', 'mail'), false);
  assert.equal(P.matches('', 'x'), true);
});

test('search ignores accents and case, and every word of the query must match', () => {
  assert.equal(P.matches('posta', 'Pósta'), true);
  assert.equal(P.matches('PÓSTA', 'la posta elettronica'), true);
  assert.equal(P.matches('google mail', 'Connections', 'gmail google imap'), true);
  assert.equal(P.matches('google zzz', 'Connections', 'gmail google imap'), false);
});

test('search finds what lives INSIDE a card through its keywords (Gmail, Google, Nextcloud, Paperless...)', () => {
  const find = (lang, q) => {
    const d = JSON.parse(readFileSync(join(DASH, `locales/${lang}.json`), 'utf8')).settings2;
    return P.PAGES.flatMap(p => p.cards.map(c => ({ p, c })))
      .filter(({ p, c }) => P.matches(q, d.card[c.id].title, d.card[c.id].sub, d.page[p.id].title, d.card[c.id].keywords))
      .map(({ c }) => c.id);
  };
  for (const lang of ['en', 'it']) {
    for (const q of ['gmail', 'google', 'calendar', 'github', 'nextcloud', 'wealthfolio', 'immich', 'imap', 'drive']) {
      if (lang === 'it' && q === 'calendar') continue;
      assert.ok(find(lang, q).includes('connections'), `${lang}: «${q}» finds Connections`);
    }
    assert.ok(find(lang, 'paperless').includes('services'), `${lang}: Paperless is a shared service`);
  }
  assert.ok(find('it', 'calendario').includes('connections'));
  assert.ok(find('it', 'POSTA').includes('connections'));
  assert.ok(find('en', 'mail').includes('connections'));
  assert.equal(find('en', 'qwertyuiop').length, 0);
});

test('every card has translated keywords in en and it', () => {
  for (const lang of ['en', 'it']) {
    const d = JSON.parse(readFileSync(join(DASH, `locales/${lang}.json`), 'utf8')).settings2;
    for (const p of P.PAGES) for (const c of p.cards) assert.ok((d.card[c.id].keywords || '').length >= 5, `${lang} ${c.id} keywords`);
  }
});

test('the flag: on by default (new layout), off only when set to 0', () => {
  assert.equal(P.V2_DEFAULT, true);
  assert.equal(P.v2Enabled(() => null), P.V2_DEFAULT);
  assert.equal(P.v2Enabled(() => '1'), true);
  assert.equal(P.v2Enabled(() => '0'), false);
  assert.equal(P.v2Enabled(() => { throw new Error('private'); }), P.V2_DEFAULT);
});

test('every page and card has a title and a one-line description in it and en; help is short', () => {
  for (const lang of ['en', 'it']) {
    const d = JSON.parse(readFileSync(join(DASH, `locales/${lang}.json`), 'utf8')).settings2;
    for (const p of P.PAGES) {
      assert.ok(d.page[p.id]?.title && d.page[p.id]?.sub, `${lang} page ${p.id}`);
      for (const c of p.cards) {
        const e = d.card[c.id];
        assert.ok(e?.title && e?.sub, `${lang} card ${c.id}`);
        assert.ok(e.sub.length <= 60, `${lang} ${c.id} sub is one line`);
        if (e.help) assert.ok(e.help.length <= 220, `${lang} ${c.id} help`);
      }
    }
  }
});

test('every route page and card of the redirect table exists in the v2 pages', () => {
  const ids = new Map(P.PAGES.map(p => [p.id, new Set(p.cards.map(c => c.id))]));
  for (const [id, r] of Object.entries(ROUTES)) {
    for (const t of [r.admin, r.member]) {
      assert.ok(ids.has(t.page), `${id}: page ${t.page}`);
      if (t.card) assert.ok(ids.get(t.page).has(t.card), `${id}: card ${t.page}/${t.card}`);
    }
  }
});
