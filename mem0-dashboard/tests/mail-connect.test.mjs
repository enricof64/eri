// SPDX-License-Identifier: AGPL-3.0-only
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { addressKey, googleTwins, linkedThroughGoogle, advancedPatch, googleConnectBody, googleMailView, providerFor, buildConfig, choosable, guide, hintText, httpFailure, ID_RX, later, missing, pickLang, slugify, statusOf, testOutcome }
  from '../js/tabs/mail-connect-model.js';

const gmail = { id: 'gmail', name: 'Gmail', available: true, link: 'https://myaccount.google.com/apppasswords',
  steps: { it: ['Apri {link} e accedi.', 'Copia la password.'], en: ['Open {link} and sign in.'] },
  hints: { rejected: { it: 'rifiutato', en: 'refused' } } };
const generic = { id: 'generic', name: 'Other', available: true, steps: { en: ['x'] }, hints: {} };
const ms = { id: 'microsoft', name: 'Outlook', available: false };

test('slugify makes a unique valid id', () => {
  assert.equal(slugify('Personale'), 'personale');
  assert.equal(slugify('Lavoro è così!'), 'lavoro-e-cosi');
  assert.equal(slugify('lavoro', ['lavoro']), 'lavoro-2');
  assert.equal(slugify('###'), 'mail');
  for (const l of ['Casa', 'x'.repeat(80), 'Ünï']) assert.match(slugify(l), ID_RX);
});

test('only available providers are choosable, generic last; the rest is «later»', () => {
  const l = choosable([generic, ms, gmail]);
  assert.deepEqual(l.map(p => p.id), ['gmail', 'generic']);
  assert.deepEqual(later([generic, ms, gmail]).map(p => p.id), ['microsoft']);
});

test('guide splits the deep link out so the view never interpolates raw HTML', () => {
  const g = guide(gmail, 'it');
  assert.deepEqual(g[0], [{ text: 'Apri ' }, { link: gmail.link }, { text: ' e accedi.' }]);
  assert.deepEqual(g[1], [{ text: 'Copia la password.' }]);
  assert.equal(guide(gmail, 'fr')[0][0].text, 'Open ');                  // falls back to English
  assert.deepEqual(guide({ steps: { en: ['a {link}'] } }, 'en'), [[{ text: 'a ' }]]);   // no link: dropped
});

test('hintText and pickLang', () => {
  assert.equal(hintText(gmail, 'rejected', 'it'), 'rifiutato');
  assert.equal(hintText(gmail, 'nope', 'it'), '');
  assert.equal(hintText(undefined, 'rejected', 'en'), '');
  assert.equal(pickLang('it-IT'), 'it'); assert.equal(pickLang('en'), 'en'); assert.equal(pickLang(), 'en');
});

test('missing and buildConfig', () => {
  assert.deepEqual(missing(gmail, { address: 'x', password: '' }), ['address', 'password']);
  assert.deepEqual(missing(gmail, { address: 'a@b.example', password: 'abcd' }), []);
  assert.ok(missing(generic, { address: 'a@b.example', password: 'p' }).includes('imap_host'));
  const c = buildConfig(gmail, { address: ' a@gmail.com ', password: 'abcd efgh ijkl mnop', imap_host: 'ignored' });
  assert.deepEqual(c, { address: 'a@gmail.com', password: 'abcdefghijklmnop', provider: 'gmail', auth: 'app_password' });
  const g = buildConfig(generic, { address: 'a@b.example', password: 'p', imap_host: 'imap.b.example', imap_port: '993',
    smtp_host: 'smtp.b.example', smtp_port: '587' });
  assert.equal(g.smtp_port, 587); assert.equal(g.imap_host, 'imap.b.example');
});

test('statusOf and testOutcome never show a raw code', () => {
  assert.equal(statusOf({ last_test_ok: 'true', last_test_at: '100' }).ok, true);
  assert.deepEqual(statusOf({ last_test_ok: 'false', last_test_reason: 'rejected' }).hint, 'rejected');
  assert.equal(statusOf({}).ok, null);
  assert.equal(testOutcome({ ok: true }).key, 'tab.sistema.mail.test_ok');
  assert.deepEqual(testOutcome({ ok: false, hint: 'tls' }), { key: 'tab.sistema.mail.test_failed', hint: 'tls' });
  assert.equal(testOutcome(null).hint, 'unreachable');
});

test('httpFailure', () => {
  assert.equal(httpFailure({ status: 429 }), 'rate_limited');
  assert.equal(httpFailure({ code: 'mail.rate_limited' }), 'rate_limited');
  assert.equal(httpFailure({ status: 403 }), 'forbidden');
  assert.equal(httpFailure(new Error('x')), 'unreachable');
});

test('providerFor: stored provider, else the domain, else generic', () => {
  const g = { ...gmail, domains: ['gmail.com'] };
  const list = [g, generic, ms];
  assert.equal(providerFor({ provider: 'gmail' }, list).id, 'gmail');
  assert.equal(providerFor({ address: 'x@gmail.com' }, list).id, 'gmail');       // an older row, made by the raw form
  assert.equal(providerFor({ address: 'x@corp.example' }, list).id, 'generic');
  assert.equal(providerFor({ provider: 'microsoft', address: 'x@corp.example' }, list).id, 'generic');   // not available
});

test('advancedPatch sends empty text so the server default applies again', () => {
  assert.deepEqual(advancedPatch({ default: true, display_name: ' Cleo ', sent_folder: '', login: '' }),
    { default: 'true', display_name: 'Cleo', sent_folder: '', login: '' });
  assert.equal(advancedPatch({}).default, 'false');
});

import { adminMailboxRows } from '../js/tabs/mail-connect-model.js';

test('admin view of a member: read-only rows, the only action is remove, no address leaks', () => {
  const rows = adminMailboxRows({
    work: { config: { label: 'Work', provider: 'gmail', address: 'u…@…', password: '…', last_test_ok: 'false', last_test_at: '5', last_test_reason: 'rejected' } },
    a: { config: {} },
  });
  assert.deepEqual(rows.map(r => r.id), ['a', 'work']);
  for (const r of rows) assert.deepEqual(r.actions, ['remove']);
  const w = rows.find(r => r.id === 'work');
  assert.equal(w.name, 'Work'); assert.equal(w.status.ok, false); assert.equal(w.status.hint, 'rejected');
  assert.ok(!JSON.stringify(rows).includes('…'));
  assert.equal(rows[0].name, 'a');
  assert.deepEqual(adminMailboxRows(null), []);
});

test('«Connect with Google»: what each linked account offers for mail (SPEC §824)', () => {
  assert.equal(googleMailView(null).show, false);
  assert.deepEqual(googleMailView({ available: false }), { show: true, note: 'google_not_set_up', accounts: [] });
  assert.equal(googleMailView({ available: true, key_ready: false }).note, 'google_no_key');
  const v = googleMailView({ available: true, key_ready: true, accounts: [
    { id: 'a', email: 'x@example.test', calendar_on: true, mail: { enabled: false, granted: false, allowed: false } },
    { id: 'b', email: 'y@example.test', calendar_on: false, mail: { enabled: true, granted: true, allowed: true } },
    { id: 'c', email: 'z@example.test', calendar_on: true, mail: { enabled: false, granted: true, allowed: false } },
    { id: 'd', email: 'w@example.test', calendar_on: true, needs_reauth: true, mail: { enabled: true, granted: true, allowed: true } },
  ] });
  assert.deepEqual(v.accounts.map(a => [a.mail, a.action]), [['off', 'allow'], ['on', ''], ['stopped', 'allow_again'], ['on', 'reconnect']]);
  assert.deepEqual(v.accounts.map(a => a.calendar), [true, false, true, true]);
});

test('the connect body asks for every Gmail capability at once, never the calendar, incrementally on a linked account', () => {
  const MAIL = ['gmail_readonly', 'gmail_modify', 'gmail_compose', 'gmail_send', 'gmail_settings'];
  assert.deepEqual(googleConnectBody('', 'connect'), { features: MAIL });
  assert.deepEqual(googleConnectBody('acc1', 'allow'), { account_id: 'acc1', features: MAIL });
  assert.deepEqual(googleConnectBody('acc1', 'reconnect'), { account_id: 'acc1' });      // the server re-asks for what it had
  for (const b of [googleConnectBody('', 'connect'), googleConnectBody('a', 'allow'), googleConnectBody('a', 'allow_again')])
    assert.ok(!JSON.stringify(b).includes('calendar'));
});

test('one mailbox is never shown twice: the app-password row of an address linked through Google is a «twin» (SPEC §860)', () => {
  const G = "gmail.com", GM = "GoogleMail.com";
  assert.equal(addressKey(`Cleo.G+news@${GM}`), `cleog@${G}`);
  assert.equal(addressKey('a.b@work.example'), 'a.b@work.example');
  const view = googleMailView({ available: true, key_ready: true, accounts: [
    { id: 'a', email: `cleo.g@${G}`, calendar_on: true, mail: { enabled: true, granted: true, allowed: true } },
    { id: 'b', email: 'off@example.test', calendar_on: true, mail: { enabled: false, granted: false, allowed: false } },
  ] });
  const inst = { gm: { config: { address: `cleog@${G}` } }, work: { config: { address: 'cleo@work.example' } },
    off: { config: { address: 'off@example.test' } } };
  assert.deepEqual(googleTwins(inst, view), ['gm']);                  // mail off at Google: not a twin
  assert.deepEqual(googleTwins(inst, null), []);
  assert.equal(linkedThroughGoogle(`CLEO.G@${G}`, view), true);
  assert.equal(linkedThroughGoogle('cleo@work.example', view), false);
  assert.equal(linkedThroughGoogle('', view), false);
});
