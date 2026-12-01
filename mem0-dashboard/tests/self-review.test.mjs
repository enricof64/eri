// SPDX-License-Identifier: AGPL-3.0-only
// ERI's weekly review (SPEC §168): the settings patch, the view, the nginx route.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { settingsPatch, evalCasePath, reviewView } from '../js/chat/self-review.js';

test('settings patch: one field, empty = the server default', () => {
  assert.deepEqual(settingsPatch('mode', 'on'), { mode: 'on' });
  assert.deepEqual(settingsPatch('mode', 'weird'), { mode: '' });
  assert.deepEqual(settingsPatch('day', '0'), { day: 0 });
  assert.deepEqual(settingsPatch('day', ''), { day: -1 });
  assert.deepEqual(settingsPatch('time', '08:30'), { time: '08:30' });
  assert.deepEqual(settingsPatch('time', '25:00'), { time: '' });
  assert.equal(evalCasePath('ev_1'), '/v1/self-review/eval-cases/ev_1');
});

test('view: defaults, the latest review, pending cases', () => {
  const empty = reviewView({});
  assert.equal(empty.mode, 'dry_run'); assert.equal(empty.day, 6); assert.equal(empty.latest, null);
  const v = reviewView({ settings: { mode: 'on', day: 0, time: '08:30', custom: { mode: 'on' } }, running: true,
    latest: { status: 'done', mode: 'on', finished_at: 10, report: { digest: 'Questa settimana: …',
      problems: [{ key: 'retrieval', title: 'T', count: 4, kind: 'skill', ticket: { key: 'ERI-9' }, verify: ['cmd'] }] } },
    eval_cases: [{ id: 'ev_1', question: 'Q?', numbers: ['3,23'] }, { question: 'no id' }] });
  assert.equal(v.mode, 'on'); assert.equal(v.running, true);
  assert.deepEqual(v.latest.problems, [{ title: 'T', count: 4, kind: 'skill', ticket: 'ERI-9', verify: ['cmd'] }]);
  assert.deepEqual(v.evalCases, [{ id: 'ev_1', question: 'Q?', numbers: ['3,23'] }]);
});

test('nginx lets the self-review routes through, nothing else under it', () => {
  const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
  const loc = conf.match(/location ~ "\^\/assist\/v1\/\((.*)\)\$" \{/);
  const re = new RegExp('^/assist/v1/(' + loc[1] + ')$');
  for (const ok of ['/assist/v1/self-review', '/assist/v1/self-review/settings', '/assist/v1/self-review/run',
    '/assist/v1/self-review/eval-cases/ev_0123456789abcdef0123']) assert.ok(re.test(ok), ok);
  for (const no of ['/assist/v1/self-review/x', '/assist/v1/self-review/eval-cases/../x']) assert.ok(!re.test(no), no);
});
