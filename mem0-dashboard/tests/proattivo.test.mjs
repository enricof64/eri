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
