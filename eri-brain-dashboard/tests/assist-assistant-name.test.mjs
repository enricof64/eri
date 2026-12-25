// SPDX-License-Identifier: MPL-2.0
// The per-person assistant name: the web client sets it with PUT /assist/v1/me/assistant-name, so nginx's
// /assist/v1/ allowlist must let exactly that path through (and not a prefix or a look-alike).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { allowRegex } from './assist-allowlist.test.mjs';

test('the assistant-name route is allowed, and only that route', () => {
  const re = allowRegex();
  assert.ok(re.test('/assist/v1/me/assistant-name'));
  assert.ok(re.test('/assist/v1/me'));
  for (const bad of ['/assist/v1/me/assistant-name/', '/assist/v1/me/assistant-names', '/assist/v1/me/other',
                     '/assist/v1/me/assistant-name/x']) assert.ok(!re.test(bad), bad);
});
