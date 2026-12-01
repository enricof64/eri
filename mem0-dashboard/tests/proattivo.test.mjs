// SPDX-License-Identifier: AGPL-3.0-only
// ERI proattivo (SPEC §164): the settings form round trip and the log grouping.
import test from 'node:test';
import assert from 'node:assert/strict';
import { formFromPrefs, prefsFromForm, groupEvents, dropCounts, actionKind } from '../js/tabs/proattivo-model.js';

const PREFS = {
  enabled: true, sources: { infra: true, mail: false, documents: true, calendar: false },
  budget_hour: 4, budget_day: 12, batch_minutes: 120, doc_deadline_days: 30,
  quiet_start: '22:30', quiet_end: '07:30', digest_enabled: true, digest_time: '18:30',
  vip_senders: ['a@example.com', '@family.example'], deny_senders: [], important_keywords: ['fattura'],
  infra_benign: ['temperatura'], infra_critical: [], infra_agent: '',
  limits: { budget_hour: { min: 0, max: 30 }, budget_day: { min: 0, max: 200 },
    batch_minutes: { min: 10, max: 240 }, doc_deadline_days: { min: 1, max: 365 } },
};

test('form round trip keeps every setting', () => {
  const f = formFromPrefs(PREFS);
  assert.equal(f.vip_senders, 'a@example.com\n@family.example');
  const { body, errors } = prefsFromForm(f, { owner: true, limits: PREFS.limits });
  assert.deepEqual(errors, []);
  assert.deepEqual(body.sources, PREFS.sources);
  assert.deepEqual(body.vip_senders, PREFS.vip_senders);
  assert.equal(body.batch_minutes, 120);
  assert.deepEqual(body.infra_benign, ['temperatura']);
});

test('not the owner: no infra fields are sent', () => {
  const { body } = prefsFromForm(formFromPrefs(PREFS), { owner: false, limits: PREFS.limits });
  assert.equal('infra' in body.sources, false);
  assert.equal('infra_benign' in body, false);
  assert.equal('infra_agent' in body, false);
});

test('invalid numbers and times are reported, not sent', () => {
  const f = { ...formFromPrefs(PREFS), budget_hour: '99', quiet_end: '25:00', budget_day: '3' };
  const { body, errors } = prefsFromForm(f, { owner: true, limits: PREFS.limits });
  assert.ok(errors.includes('budget_hour') && errors.includes('quiet_end'));
  assert.equal(body.budget_hour, undefined);
  const g = { ...formFromPrefs(PREFS), budget_hour: '6', budget_day: '3' };
  assert.ok(prefsFromForm(g, { owner: true, limits: PREFS.limits }).errors.includes('budget_hour'));
});

test('the log: proposals first, dropped counted by rule', () => {
  const evs = [
    { id: '1', status: 'dropped', rule: 'newsletter o lista', count: 3 },
    { id: '2', status: 'dropped', rule: 'spam (x)', count: 1 },
    { id: '3', status: 'done', action: { kind: 'reply', state: 'pending' } },
    { id: '4', status: 'done', action: { kind: 'fix', state: 'pending' } },
    { id: '5', status: 'digest' },
  ];
  assert.deepEqual(groupEvents(evs).map(g => g.group), ['pending', 'done', 'digest', 'dropped']);
  assert.deepEqual(dropCounts(evs), [{ rule: 'newsletter o lista', count: 3 }, { rule: 'spam (x)', count: 1 }]);
  assert.equal(actionKind(evs[2]), 'send');
  assert.equal(actionKind(evs[3]), 'approve_on_phone');
  assert.equal(actionKind({ action: { kind: 'reminder', state: 'pending' } }), 'remind');
  assert.equal(actionKind({ action: { kind: 'reminder', state: 'accepted' } }), null);
});

// ── «Luoghi e tempi» (SPEC §176) ────────────────────────────────────────────
import { contextForm, contextFromForm } from '../js/tabs/proattivo-model.js';

const CTX = {
  leave_alerts: true, leave_margin_min: 10, leave_mode: 'auto', place_triggers: false, shop_reminders: true,
  home_summary: true, announce_return: false, llm_phrasing: false,
  places: [{ id: 'abc123', name: 'Casa', kind: 'home', address: 'Piazza Immaginaria 5', lat: 10.1, lon: -30.2, radius_m: 150 },
    { id: 'def456', name: 'Mercato', kind: 'shop', address: 'Via del Mercato 3', lat: 10.105, lon: -30.21, radius_m: 80 }],
  limits: { leave_margin_min: { min: 0, max: 60 }, radius_m: { min: 50, max: 1000 }, places: 20 },
};

test('luoghi e tempi: round trip keeps ids and coordinates of unchanged places', () => {
  const f = contextForm(CTX);
  const { body, errors } = contextFromForm(f, { limits: CTX.limits, original: CTX.places });
  assert.deepEqual(errors, []);
  assert.equal(body.leave_alerts, true);
  assert.equal(body.leave_margin_min, 10);
  assert.deepEqual(body.places[0], { name: 'Casa', kind: 'home', address: 'Piazza Immaginaria 5', id: 'abc123',
    lat: 10.1, lon: -30.2, radius_m: 150 });
});

test('luoghi e tempi: a changed address is geocoded again, empty rows ignored, bad rows reported', () => {
  const f = contextForm(CTX);
  f.places[1].address = 'Via Nuova 7';
  f.places.push({ name: '', address: '' });
  f.places.push({ name: 'Senza indirizzo', address: '' });
  f.places.push({ name: 'Raggio', address: 'Via X 1', radius_m: '5' });
  f.leave_margin_min = '90';
  const { body, errors } = contextFromForm(f, { limits: CTX.limits, original: CTX.places });
  assert.equal(body.places[1].lat, undefined);
  assert.equal(body.places[1].address, 'Via Nuova 7');
  assert.equal(body.places.length, 2);
  assert.deepEqual(errors, ['leave_margin_min', 'place:4', 'place:5']);
});

// ── event funnel (SPEC §226) ────────────────────────────────────────────────
import { canFeedback, shadowSummary, FLAGS, SHADOW } from '../js/tabs/proattivo-model.js';

test('funnel switches start off and round-trip', () => {
  const f = formFromPrefs(PREFS);
  for (const k of FLAGS) assert.equal(f[k], false);
  for (const k of SHADOW) assert.equal(f.shadow[k], false);
  const on = { ...PREFS, promotion: true, shadow: { mail: true, documents: false }, sensitive_senders: ['@bank.example'],
    digest_senders: ['shop@x.example'], infra_daily_dedup: true };
  const { body, errors } = prefsFromForm(formFromPrefs(on), { owner: true, limits: PREFS.limits });
  assert.deepEqual(errors, []);
  assert.equal(body.promotion, true);
  assert.equal(body.funnel_contacts, false);
  assert.deepEqual(body.shadow, { mail: true, documents: false });
  assert.deepEqual(body.sensitive_senders, ['@bank.example']);
  assert.deepEqual(body.digest_senders, ['shop@x.example']);
  assert.equal(body.infra_daily_dedup, true);
});

test('not the owner: the infra «day N» switch is not sent', () => {
  const { body } = prefsFromForm(formFromPrefs({ ...PREFS, infra_daily_dedup: true }), { owner: false, limits: PREFS.limits });
  assert.equal('infra_daily_dedup' in body, false);
});

test('feedback buttons only on mail and documents that were not dropped', () => {
  assert.equal(canFeedback({ source: 'mail', status: 'done' }), true);
  assert.equal(canFeedback({ source: 'mail', status: 'shadow' }), true);
  assert.equal(canFeedback({ source: 'documents', status: 'digest' }), true);
  assert.equal(canFeedback({ source: 'infra', status: 'done' }), false);
  assert.equal(canFeedback({ source: 'mail', status: 'dropped' }), false);
  assert.equal(canFeedback(null), false);
});

test('the log has a group for trial rows and a summary of the counters', () => {
  assert.deepEqual(groupEvents([{ id: '1', status: 'shadow' }, { id: '2', status: 'done' }]).map(g => g.group), ['done', 'shadow']);
  assert.equal(shadowSummary({ sources: {} }), null);
  const s = shadowSummary({ target_days: 14, sources: { mail: { total: 40, days_running: 3.5, done: false },
    documents: { total: 2, days_running: 1, done: false } } });
  assert.deepEqual(s, { total: 42, days: 3.5, target: 14, done: false });
});

import { canResumeChat, chatHref } from '../js/tabs/proattivo-model.js';

test('«Riprendi in chat» only on an infra event the server marked, and only a same-origin chat path is opened', () => {
  assert.equal(canResumeChat({ source: 'infra', can_chat: true }), true);
  assert.equal(canResumeChat({ source: 'infra' }), false);              // flag off / not the owner: the server sends no can_chat
  assert.equal(canResumeChat({ source: 'mail', can_chat: true }), false);
  assert.equal(canResumeChat(null), false);
  assert.equal(chatHref({ web_path: '/chat.html?c=abc123_-' }), '/chat.html?c=abc123_-');
  for (const bad of ['https://evil.example/chat.html?c=a', '//evil.example/x', '/chat.html?c=a&x=1', '/other', '', null, 5])
    assert.equal(chatHref({ web_path: bad }), null);
  assert.equal(chatHref(null), null);
});
