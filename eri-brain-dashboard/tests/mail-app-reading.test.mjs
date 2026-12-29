// SPDX-License-Identifier: MPL-2.0
// ERI Mail new web client, the reading pane: link safety, quoted-text fold, attachments and scan badges, remote-content banner,
// the sandboxed original (src, never srcdoc), extraction chips. Pure builders on the real catalogs.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { makeH } from './_mail-app-h.mjs';
import { siteOf, cleanUrl, linkInfo, mismatch, addrHost } from '../js/mail-app/links.js';
import { readingHtml, bodyTextHtml, textHtml, attachmentHtml, remoteBannerHtml, linkPopHtml, extractionsHtml, scanBadgeHtml } from '../js/mail-app/reading.js';
import { thread } from '../js/mail-app/fixtures.js';

const NOW = new Date('2026-12-23T12:00:00Z');
const base = (over = {}) => ({ open: new Set(), hidden: false, lang: 'en', now: NOW, viewMode: {}, remote: { once: new Set(), always: new Set() }, caps: { remoteProxy: true }, htmlUrl: (b, m) => `/assist/v1/mail/mailboxes/${b}/messages/${m}/html`, ...over });
const th = () => thread('demo-gmail', 't1', NOW.getTime());

test('links: the real host, other-site and never-seen warnings, tracking parameters removed, http(s) only', () => {
  assert.equal(siteOf('mail.corp.example'), 'corp.example'); assert.equal(siteOf('a.b.co.uk'), 'b.co.uk'); assert.equal(siteOf('example'), 'example');
  assert.equal(addrHost('bob@studio.example'), 'studio.example');
  const c = cleanUrl('https://shop.example/p?id=3&utm_source=n&fbclid=x');
  assert.equal(c.url, 'https://shop.example/p?id=3'); assert.equal(c.removed, 2);
  assert.equal(cleanUrl('javascript:alert(1)'), null); assert.equal(cleanUrl('data:text/html,x'), null); assert.equal(cleanUrl('nope'), null);
  assert.equal(cleanUrl('https://user:pw@a.example/').url, 'https://a.example/');
  const seen = new Set(['studio.example']);
  assert.deepEqual([linkInfo('https://docs.studio.example/x', 'bob@studio.example', seen).otherSite, linkInfo('https://docs.studio.example/x', 'bob@studio.example', seen).neverSeen], [false, false]);
  const odd = linkInfo('https://short.other.example/x', 'bob@studio.example', seen);
  assert.equal(odd.otherSite, true); assert.equal(odd.neverSeen, true); assert.equal(odd.host, 'short.other.example');
  assert.equal(linkInfo('https://xn--pple-43d.example/', 'a@b.example').punycode, true);
  assert.equal(linkInfo('ftp://a.example', 'a@b.example'), null);
  assert.equal(mismatch('www.bank.example', 'https://evil.example/x'), true); assert.equal(mismatch('www.bank.example', 'https://login.bank.example/x'), false);
});

test('text: links show the real host and carry data for the popover; nothing from the text becomes markup', () => {
  const h = makeH();
  const out = textHtml(h, 'see https://docs.studio.example/plan/q1 now <b>x</b> and javascript:alert(1)', 'bob@studio.example');
  assert.ok(out.includes('data-link="https://docs.studio.example/plan/q1"') && out.includes('>docs.studio.example/…</a>'));
  assert.ok(out.includes('rel="noopener noreferrer"') && !out.includes('<b>') && out.includes('&lt;b&gt;'));
  assert.ok(!/href="javascript/i.test(out));
});

test('quoted text: the cleaner\'s note becomes a button, a full quote becomes a fold', () => {
  const h = makeH();
  const m = th().messages[2];
  const folded = bodyTextHtml(h, m, base());
  assert.ok(folded.includes('data-quotes="m1"') && folded.includes('Show quoted text (2 lines)') && !folded.includes('[quoted text omitted'));
  const full = bodyTextHtml(h, { ...m, text: m.text_full }, base());
  assert.ok(full.includes('<details class="ma-quote">') && full.includes('Quoted text (') && !full.includes('data-quotes'));
});

test('thread: older messages are one line, the last is open; subject escaped; hide masks everything', () => {
  const h = makeH();
  const html = readingHtml(h, th(), base());
  assert.equal((html.match(/class="ma-msg-item ma-open"/g) || []).length, 1);
  assert.equal((html.match(/class="ma-msg-item"/g) || []).length, 2);
  assert.ok(html.includes('3 messages') && html.includes('role="toolbar"'));
  assert.ok(!readingHtml(h, { ...th(), subject: '<img onerror=1>' }, base()).includes('<img'));
  const open2 = readingHtml(h, th(), base({ open: new Set(['m1a']) }));
  assert.equal((open2.match(/class="ma-msg-item ma-open"/g) || []).length, 2);
  const masked = readingHtml(h, th(), base({ hidden: true }));
  for (const w of ['Bob Marlow', 'quarterly', 'plan-q1-draft', 'Review the', 'ada@mail.example']) assert.ok(!masked.includes(w), w);
});

test('attachments: scan badge, blocked is never offered, risky types ask first, preview only when clean', () => {
  const h = makeH();
  const m = th().messages[2];
  const [pdf, macro, png] = m.attachments.map(a => attachmentHtml(h, { ...m, mailbox: 'demo-gmail' }, a, base()));
  assert.ok(pdf.includes('ma-scan-clean') && pdf.includes('Preview') && pdf.includes('Download'));
  assert.ok(macro.includes('ma-scan-blocked') && !macro.includes('Download') && !macro.includes('download') && macro.includes('never offered'));
  assert.ok(png.includes('ma-scan-scanning') && !png.includes('Preview'));
  const risky = attachmentHtml(h, { ...m, mailbox: 'demo-gmail' }, { id: 'a9', name: 'setup.exe', mime: 'application/octet-stream', size: 10, scan: 'clean' }, base());
  assert.ok(risky.includes('data-risky="setup.exe"') && risky.includes('can run programs'));
  assert.ok(scanBadgeHtml(h, 'weird', 'x').includes('ma-scan-on_request'));
});

test('remote content: blocked by default, three states, buttons disabled without the image proxy', () => {
  const h = makeH();
  const m = th().messages[2];
  const b = remoteBannerHtml(h, m, base());
  assert.ok(b.includes('3 remote images blocked') && b.includes('data-remote="once"') && b.includes('data-remote="always"') && !b.includes('aria-disabled'));
  const noProxy = remoteBannerHtml(h, m, base({ caps: { remoteProxy: false } }));
  assert.equal((noProxy.match(/aria-disabled="true"/g) || []).length, 2); assert.ok(noProxy.includes('image proxy'));
  const once = remoteBannerHtml(h, m, base({ remote: { once: new Set(['m1']), always: new Set() } }));
  assert.ok(once.includes('this message only') && once.includes('data-remote="reset"'));
  const always = remoteBannerHtml(h, m, base({ remote: { once: new Set(), always: new Set(['studio.example']) } }));
  assert.ok(always.includes('for this sender'));
  assert.equal(remoteBannerHtml(h, { ...m, remote_blocked: 0 }, base()), '');
});

test('the formatted original is a fully sandboxed frame loaded by src, never srcdoc', () => {
  const h = makeH();
  const html = readingHtml(h, th(), base({ viewMode: { m1: 'original' } }));
  const frame = /<iframe[^>]*>/.exec(html)[0];
  assert.ok(frame.includes('sandbox=""') && frame.includes('referrerpolicy="no-referrer"') && frame.includes('src="/assist/v1/mail/mailboxes/demo-gmail/messages/m1/html"'));
  assert.ok(!/allow-|srcdoc/.test(html));
  assert.ok(!/<iframe/.test(readingHtml(h, th(), base())));
  for (const f of ['reading.js', 'app.js', 'source.js']) assert.ok(!/allow-scripts|allow-same-origin|srcdoc/.test(readFileSync(new URL(`../js/mail-app/${f}`, import.meta.url), 'utf8').replace(/\/\/.*|\/\*[\s\S]*?\*\//g, '').replace(/never `?srcdoc`?/g, '')), f);
});

test('link popover and extraction chips', () => {
  for (const lang of ['en', 'it']) {
    const h = makeH(lang);
    const info = linkInfo('https://x.other.example/a?utm_source=n', 'bob@studio.example', new Set());
    const pop = linkPopHtml(h, info);
    assert.ok(pop.includes('x.other.example') && pop.includes('data-link-do="open"') && pop.includes('role="dialog"'));
    assert.ok(extractionsHtml(h, th().extractions, base()).includes('data-extract="task"'));
  }
  assert.equal(extractionsHtml(makeH(), [], base()), '');
});

test('received note: shown only when arrival and the sender date differ by more than 30 minutes', async () => {
  const { receivedNote } = await import('../js/mail-app/reading.js');
  const h = makeH();
  const ctx = base();
  assert.equal(receivedNote(h, { date: '2026-12-23T10:00:00Z', sent_at: '2026-12-23T09:45:00Z' }, ctx), '');
  assert.equal(receivedNote(h, { date: '2026-12-23T10:00:00Z', sent_at: null }, ctx), '');
  assert.equal(receivedNote(h, { date: 'nope', sent_at: '2026-12-23T09:45:00Z' }, ctx), '');
  assert.ok(receivedNote(h, { date: '2026-12-23T10:00:00Z', sent_at: '2026-12-22T22:30:00Z' }, ctx).length > 0);
});

// ── conversation: expand / collapse all, and «what the agent did» ──────────────────────────────────────────
import { auditHtml } from '../js/mail-app/reading.js';
import { auditMatches, auditSteps, AUDIT_REASONS } from '../js/mail/agents-model.js';
import { auditChipHtml, auditFilterHtml } from '../js/mail-app/list.js';

test('thread: one button opens every message, then closes the older ones; the latest stays open', () => {
  const h = makeH();
  const t = th();
  const closed = readingHtml(h, t, base());
  assert.ok(closed.includes('data-act="thread-expand"') && closed.includes('Expand all') && closed.includes('aria-pressed="false"'));
  const all = readingHtml(h, t, base({ open: new Set(t.messages.map(m => m.id)) }));
  assert.ok(all.includes('Collapse all') && all.includes('aria-pressed="true"'));
  assert.ok(!readingHtml(h, { ...t, messages: [t.messages[0]] }, base()).includes('data-act="thread-expand"'));
});

const AUD = { handled: true, decision: 'ignored', reason_code: 'automated', category: 'message', trust: 'unknown', spam: 'clean', needs_you: false, summary: 'A newsletter from Nova.', answered: '' };

test('agent audit: short steps, the reason in words, what it was about, hide masks the free texts', () => {
  const h = makeH();
  const out = auditHtml(h, AUD, { hidden: false });
  assert.ok(out.includes('What the agent did') && out.includes('Ignored') && out.includes('Automatic or bulk mail.') && out.includes('A newsletter from Nova.'));
  assert.ok(!auditHtml(h, AUD, { hidden: true }).includes('Nova'));
  assert.ok(!out.includes('<script'));
});

test('agent audit: a reply links to the sent message, an unseen mail says so, markup in a text stays text', () => {
  const h = makeH();
  const rep = auditHtml(h, { ...AUD, decision: 'replied', reply_id: 'h.1.3', answered: '<b>x</b>' }, { hidden: false });
  assert.ok(rep.includes('data-audit-open="h.1.3"') && rep.includes('&lt;b&gt;') && !rep.includes('<b>x'));
  const un = auditHtml(h, { handled: false, decision: 'unseen', reason_code: 'not_processed' }, { hidden: false });
  assert.ok(un.includes('Not looked at yet') && !un.includes('Why'));
  assert.equal(auditHtml(h, undefined, {}), '');
});

test('agent audit: the list filter and chips', () => {
  const h = makeH();
  const rows = [{ decision: 'replied' }, { decision: 'ignored' }, { decision: 'drafted', needs_you: true }, undefined];
  assert.deepEqual(['', 'replied', 'not_replied', 'needs_you', 'ignored'].map(f => rows.filter(a => auditMatches(a, f)).length), [4, 1, 3, 1, 1]);
  assert.ok(auditChipHtml(h, { decision: 'drafted', needs_you: true }).includes('ma-tag-warn') && auditChipHtml(h, undefined) === '');
  assert.ok(auditFilterHtml(h, 'ignored').includes('data-audit-filter="needs_you"') && auditFilterHtml(h, 'ignored').includes('aria-pressed="true"'));
  assert.ok(auditSteps({ handled: false }).length === 1 && AUDIT_REASONS.every(c => h.t(`mail.app.ag.audit.reason.${c}`)));
});

test('agent audit: every step key exists in both catalogs', () => {
  for (const lang of ['en', 'it']) {
    const h = makeH(lang);
    for (const d of ['replied', 'drafted', 'ignored', 'escalated', 'unseen']) for (const st of auditSteps({ handled: true, decision: d, trust: 'owner', spam: 'suspect', category: 'x' })) h.t(`mail.app.${st.key}`, st.vars || {});
  }
});
