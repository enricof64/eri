// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of shared connector configuration check
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { sharedConfigured } from '../js/tabs/connectors-model.js';

test('empty config is not configured', () => {
  assert.equal(sharedConfigured({}), false);
});

test('null config is not configured', () => {
  assert.equal(sharedConfigured(null), false);
});

test('config with empty string value is not configured', () => {
  assert.equal(sharedConfigured({ url: '' }), false);
});

test('config with whitespace-only value is not configured', () => {
  assert.equal(sharedConfigured({ url: '  ' }), false);
});

test('config with null value is not configured', () => {
  assert.equal(sharedConfigured({ url: null }), false);
});

test('config with valid URL is configured', () => {
  assert.equal(sharedConfigured({ url: 'https://paperless.example.com' }), true);
});

test('config with token value is configured', () => {
  assert.equal(sharedConfigured({ token: '***' }), true);
});
