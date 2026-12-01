// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests for integrations status helpers
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  INTEGRATION_STATES,
  integrationsById,
  integrationChipClass,
  integrationStateKey,
  integrationReason,
} from '../js/tabs/connectors-model.js';

test('INTEGRATION_STATES contains expected values', () => {
  assert.deepEqual(INTEGRATION_STATES, ['connected', 'needs_action', 'off', 'provided_by_server', 'unavailable']);
});

test('integrationsById: null payload returns empty object', () => {
  assert.deepEqual(integrationsById(null), {});
});

test('integrationsById: undefined payload returns empty object', () => {
  assert.deepEqual(integrationsById(undefined), {});
});

test('integrationsById: empty object returns empty object', () => {
  assert.deepEqual(integrationsById({}), {});
});

test('integrationsById: converts items array to map by id', () => {
  const payload = {
    items: [
      { id: 'nextcloud', name: 'Nextcloud', state: 'connected' },
      { id: 'github', name: 'GitHub', state: 'needs_action' },
    ],
  };
  const result = integrationsById(payload);
  assert.deepEqual(Object.keys(result), ['nextcloud', 'github']);
  assert.equal(result.nextcloud.state, 'connected');
  assert.equal(result.github.state, 'needs_action');
});

test('integrationChipClass: connected returns set-chip--ok', () => {
  assert.equal(integrationChipClass('connected'), 'set-chip--ok');
});

test('integrationChipClass: provided_by_server returns set-chip--ok', () => {
  assert.equal(integrationChipClass('provided_by_server'), 'set-chip--ok');
});

test('integrationChipClass: needs_action returns set-chip--bad', () => {
  assert.equal(integrationChipClass('needs_action'), 'set-chip--bad');
});

test('integrationChipClass: off returns empty string', () => {
  assert.equal(integrationChipClass('off'), '');
});

test('integrationChipClass: unavailable returns empty string', () => {
  assert.equal(integrationChipClass('unavailable'), '');
});

test('integrationChipClass: unknown state returns empty string', () => {
  assert.equal(integrationChipClass('unknown'), '');
});

test('integrationStateKey: connected returns correct key', () => {
  assert.equal(integrationStateKey('connected'), 'tab.sistema.int.state.connected');
});

test('integrationStateKey: needs_action returns correct key', () => {
  assert.equal(integrationStateKey('needs_action'), 'tab.sistema.int.state.needs_action');
});

test('integrationStateKey: off returns correct key', () => {
  assert.equal(integrationStateKey('off'), 'tab.sistema.int.state.off');
});

test('integrationStateKey: unknown state returns off key', () => {
  assert.equal(integrationStateKey('unknown'), 'tab.sistema.int.state.off');
});

test('integrationReason: uses t() for normal reasons', () => {
  const item = { reason: 'registry', message: 'Connected' };
  const t = (key, vars, fallback) => {
    if (key === 'tab.sistema.int.reason.registry') return 'Collegato';
    return fallback || key;
  };
  assert.equal(integrationReason(item, t), 'Collegato');
});

test('integrationReason: always returns message for missing_fields', () => {
  const item = { reason: 'missing_fields', message: 'username, password' };
  const t = (key, vars, fallback) => 'translated';
  assert.equal(integrationReason(item, t), 'username, password');
});

test('integrationReason: falls back to message when key not found', () => {
  const item = { reason: 'unknown_reason', message: 'Some error' };
  const t = (key, vars, fallback) => fallback;
  assert.equal(integrationReason(item, t), 'Some error');
});

test('integrationReason: empty message and no fallback returns empty string', () => {
  const item = { reason: 'some_reason', message: '' };
  const t = (key, vars, fallback) => fallback;
  assert.equal(integrationReason(item, t), '');
});
