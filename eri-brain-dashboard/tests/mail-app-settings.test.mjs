// SPDX-License-Identifier: MPL-2.0
// ERI Mail new web client, settings: account cards (sync mode, backfill progress, permissions), the rules list and editor
// (no destructive action), appearance, and the demo source behind them. Pure builders on the real catalogs.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_mail-app-h.mjs';
import { settingsPageHtml, accountCardHtml, ruleRowHtml, ruleFormHtml, rulesPageHtml, appearancePageHtml, settingsNavHtml } from '../js/mail-app/settings.js';
import { createSource } from '../js/mail-app/source.js';
import { ACCOUNTS } from '../js/mail-app/fixtures.js';
import { blankRule, formToRule, ruleToForm } from '../js/mail/rules-model.js';
import { parseRoute, SETTINGS } from '../js/mail-app/router.js';

const prefs = { density: 'comfortable', split: 'right', keys: true, hidden: false };
const base = (over = {}) => ({ section: 'accounts', accounts: ACCOUNTS, jobs: {}, loading: false, error: '', hidden: false, prefs, themeChoice: 'auto', previews: {},
  rules: { mailbox: 'demo-gmail', rules: [], loading: false, error: '', supported: true, previews: {}, form: null, accounts: ACCOUNTS, hidden: false }, ...over });

test('every settings section routes and renders in en and it (no missing key)', () => {
  for (const lang of ['en', 'it']) {
    const h = makeH(lang);
    for (const s of SETTINGS) {
      assert.equal(parseRoute(`#/settings/${s}`).id, s);
      const html = settingsPageHtml(h, base({ section: s }));
      assert.ok(html.includes('ma-settings') && html.includes('aria-current="page"'), s);
    }
    assert.equal((settingsNavHtml(h, 'rules').match(/aria-current/g) || []).length, 1);
  }
});

test('account card: modes, downgrade is locked, backfill progress in numbers AND words, permissions say why', () => {
  const h = makeH();
  const work = ACCOUNTS[1];                                       // indexed, backfill 18400 of 52000
  const card = accountCardHtml(h, { ...work, copy_modes: ['live', 'index', 'full'] }, { jobs: {}, hidden: false });
  assert.ok(card.includes('<progress') && card.includes('value="35"') && card.includes('18400 of 52000 messages (35%)'));
  assert.ok(/name="mode-demo-work" value="live"[^>]*disabled/.test(card), 'going back to live is not offered here');
  assert.ok(/value="full"(?![^>]*disabled)/.test(card) && /value="index"[^>]*checked/.test(card));
  assert.ok(card.includes('Going back to a lighter mode'));
  const home = accountCardHtml(h, ACCOUNTS[2], { jobs: {}, hidden: false });            // full copy, writes off at the operator
  assert.ok(home.includes('Changes to mail are not switched on'));
  const fam = accountCardHtml(h, ACCOUNTS[3], { jobs: {}, hidden: false });             // needs sign-in
  assert.ok(fam.includes('Reconnect'));
  const agent = accountCardHtml(h, ACCOUNTS[4], { jobs: {}, hidden: false });
  assert.ok(agent.includes('Agent') && !/value="index"(?![^>]*disabled)/.test(agent));
  const running = accountCardHtml(h, work, { jobs: { 'demo-work': { id: 'j0123456789abcdef', state: 'running', total_est: 100, done: 10, started_at: 'x' } }, hidden: false });
  assert.ok(running.includes('data-job="pause"') && running.includes('10 of 100'));
  const paused = accountCardHtml(h, work, { jobs: { 'demo-work': { id: 'j0123456789abcdef', state: 'paused', total_est: 100, done: 10, started_at: 'x' } }, hidden: false });
  assert.ok(paused.includes('data-job="resume"'));
  const masked = accountCardHtml(h, work, { jobs: {}, hidden: true });
  assert.ok(!masked.includes('ada@corp.example') && !masked.includes('>Work<'));
});

test('rules: list, preview-before-enable, editor offers no destructive action, form round-trips', async () => {
  const h = makeH();
  const src = createSource({ demo: true });
  const rules = await src.rules.list('demo-gmail');
  assert.equal(rules.length, 2);
  const off = ruleRowHtml(h, rules[1], { previews: {}, hidden: false });
  assert.ok(off.includes('data-rule="enable"') && off.includes('aria-disabled="true"') && off.includes('Run the preview first'));
  const on = ruleRowHtml(h, rules[0], { previews: {}, hidden: false });
  assert.ok(on.includes('data-rule="disable"') && on.includes('If sender domain is') && on.includes('add label Finance'));
  const after = ruleRowHtml(h, { ...rules[1], previewed: true }, { previews: { r2: { checked: 16, would_touch: 4, by_action: { mark_read: 4 } } }, hidden: false });
  assert.ok(!after.includes('aria-disabled="true" title') && after.includes('Would touch 4 of 16'));
  const form = ruleFormHtml(h, { ...blankRule(), name: '<b>x</b>' });
  assert.ok(form.includes('&lt;b&gt;x') && !form.includes('<b>x'));
  for (const bad of ['delete', 'trash', 'forward', 'reply']) assert.ok(!form.includes(`value="${bad}"`), bad);
  assert.ok(form.includes('cannot delete, forward or reply'));
  const body = formToRule({ ...blankRule(), name: 'n', conditions: [{ field: 'sender_domain', op: 'is', value: 'a.example' }], then: [{ action: 'archive', target: '' }] });
  assert.deepEqual(body.then, [{ action: 'archive' }]); assert.equal(ruleToForm({ ...body, id: 'r9' }).name, 'n');
  assert.equal(ruleToForm(rules[1]).conditions.length, 2);
  assert.ok(rulesPageHtml(h, { ...base().rules, supported: false }).includes('ma-msg-soon'));
  assert.ok(rulesPageHtml(h, { ...base().rules, rules }).includes('data-rule="preview"'));
});

test('demo source: rules lifecycle (preview, enable, save, delete) and the mode change with its job', async () => {
  const s = createSource({ demo: true });
  await assert.rejects(s.rules.action('demo-gmail', 'r2', 'enable'), e => e.status === 409);
  const p = await s.rules.action('demo-gmail', 'r2', 'preview'); assert.equal(p.would_touch, 4);
  await s.rules.action('demo-gmail', 'r2', 'enable');
  assert.equal((await s.rules.list('demo-gmail')).find(r => r.id === 'r2').enabled, true);
  const saved = await s.rules.save('demo-gmail', { name: 'x', when: { field: 'subject', op: 'contains', value: 'y' }, then: [{ action: 'star' }] }, '');
  assert.equal(saved.enabled, false);
  await s.rules.remove('demo-gmail', saved.id);
  assert.equal((await s.rules.list('demo-gmail')).length, 2);
  await s.setMode('demo-gmail', 'index');
  assert.equal((await s.accounts()).find(a => a.id === 'demo-gmail').mode, 'index');
  assert.equal((await s.accountJob('demo-gmail')).state, 'running');
  await s.jobAction('demo-gmail', 'j0123456789abcdef', 'pause');
  assert.equal((await s.accountJob('demo-gmail')).state, 'paused');
  await assert.rejects(s.setMode('demo-agent', 'index'));
});

test('appearance: density, split, theme, keys and hide are controls; nothing but words is stored', () => {
  for (const lang of ['en', 'it']) {
    const html = appearancePageHtml(makeH(lang), { ...prefs, keys: false, hidden: true }, 'dark');
    assert.ok(html.includes('data-pref="density"') && html.includes('data-pref="split"') && html.includes('data-theme-set="dark"'));
    assert.ok(/data-pref-switch="keys"(?![^>]*checked)/.test(html) && /data-pref-switch="hidden"[^>]*checked/.test(html));
  }
});
