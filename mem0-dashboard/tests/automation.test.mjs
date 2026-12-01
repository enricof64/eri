// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the automation panels' pure helpers: `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  specFromForm, formFromSpec, summary, statusTone, serverBody, toolReasonKey, sortTools,
} from '../js/chat/automation.js';

test('presets become the server schedule object', () => {
  assert.deepEqual(specFromForm({ kind: 'daily', time: '07:30' }).spec, { kind: 'daily', time: '07:30' });
  assert.deepEqual(specFromForm({ kind: 'weekly', time: '08:00', days: ['fri', 'mon'] }).spec,
    { kind: 'weekly', days: ['mon', 'fri'], time: '08:00' });
  assert.deepEqual(specFromForm({ kind: 'hourly', every_hours: '6', minute: '15' }).spec,
    { kind: 'hourly', every_hours: 6, minute: 15 });
  assert.deepEqual(specFromForm({ kind: 'cron', cron: ' 0  9 * * 1-5 ' }).spec,
    { kind: 'cron', cron: '0 9 * * 1-5' });
});

test('invalid forms name the faulty field', () => {
  assert.equal(specFromForm({ kind: 'daily', time: '25:00' }).error, 'time');
  assert.equal(specFromForm({ kind: 'weekly', time: '08:00', days: [] }).error, 'days');
  assert.equal(specFromForm({ kind: 'hourly', every_hours: 0 }).error, 'hours');
  assert.equal(specFromForm({ kind: 'cron', cron: '* * *' }).error, 'cron');
  assert.equal(specFromForm({ kind: 'x' }).error, 'kind');
});

test('form defaults and round trip', () => {
  const f = formFromSpec(null);
  assert.equal(f.kind, 'weekly');
  assert.deepEqual(f.days, ['mon']);
  const spec = { kind: 'weekly', days: ['wed'], time: '18:00' };
  assert.deepEqual(specFromForm(formFromSpec(spec)).spec, spec);
});

test('summary keys and vars', () => {
  assert.deepEqual(summary({ kind: 'daily', time: '08:00' }), { key: 'tab.chat.sched.sum.daily', vars: { time: '08:00' } });
  const w = summary({ kind: 'weekly', days: ['sun', 'mon'], time: '09:00' }, d => d.toUpperCase());
  assert.equal(w.vars.days, 'MON, SUN');
  assert.equal(summary({ kind: 'hourly', every_hours: 4, minute: 5 }).vars.minute, '05');
  assert.equal(summary({ kind: 'cron', cron: '0 8 * * 1' }).key, 'tab.chat.sched.sum.cron');
});

test('status tones', () => {
  assert.equal(statusTone('ok'), 'ok');
  assert.equal(statusTone('running'), 'busy');
  assert.equal(statusTone('missed'), 'warn');
  assert.equal(statusTone('failed'), 'err');
  assert.equal(statusTone(null), 'idle');
});

test('server body: the secret only when typed', () => {
  const b = serverBody({ name: ' Notes ', url: ' https://mcp.example/mcp ', transport: 'sse',
    timeout_s: '500', secret: '', offer_to_eri: true });
  assert.deepEqual(b, { type: 'mcp', url: 'https://mcp.example/mcp', transport: 'sse', timeout_s: 120,
    name: 'Notes', offer_to_eri: true });
  const t = serverBody({ url: 'https://mcp.example/mcp', secret: 'Bearer x', header: '' }, { forTest: true });
  assert.deepEqual(t.auth, { header: 'Authorization', value: 'Bearer x' });
  assert.equal(t.name, undefined);
});

test('OpenAPI server body: type and optional document URL', () => {
  const b = serverBody({ type: 'openapi', name: 'Pantry', url: 'http://pantry.example:8000',
    spec_url: ' /docs/openapi.json ' });
  assert.equal(b.type, 'openapi');
  assert.equal(b.spec_url, '/docs/openapi.json');
  assert.equal(serverBody({ type: 'openapi', url: 'http://x', spec_url: ' ' }).spec_url, undefined);
  // the document URL never goes with an MCP server; unknown types fall back to MCP
  assert.equal(serverBody({ type: 'mcp', url: 'http://x', spec_url: '/o.json' }).spec_url, undefined);
  assert.equal(serverBody({ type: 'graphql', url: 'http://x' }).type, 'mcp');
});

test('tool helpers', () => {
  assert.equal(toolReasonKey('denied'), 'tab.chat.mcp.reason.denied');
  assert.equal(toolReasonKey(null), null);
  assert.equal(toolReasonKey('weird'), null);
  assert.deepEqual(sortTools([{ name: 'b', available: false }, { name: 'c', available: true },
    { name: 'a', available: true }]).map(x => x.name), ['a', 'c', 'b']);
});
