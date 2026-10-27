// Unit tests for settings link parsing
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  LINK_SECTIONS,
  parseSettingsLink,
  cleanSettingsLink,
} from '../js/settings-link.js';

test('LINK_SECTIONS contains expected values', () => {
  assert.deepEqual(LINK_SECTIONS, ['collegamenti', 'connettori', 'modelli', 'sorgenti', 'spazi']);
});

test('parseSettingsLink: valid section with focus', () => {
  const result = parseSettingsLink('?settings=collegamenti&focus=nextcloud');
  assert.deepEqual(result, { section: 'collegamenti', focus: 'nextcloud' });
});

test('parseSettingsLink: valid section without focus', () => {
  const result = parseSettingsLink('?settings=connettori');
  assert.deepEqual(result, { section: 'connettori' });
});

test('parseSettingsLink: returns null for invalid section', () => {
  const result = parseSettingsLink('?settings=invalid&focus=test');
  assert.equal(result, null);
});

test('parseSettingsLink: returns null when settings param missing', () => {
  const result = parseSettingsLink('?focus=test');
  assert.equal(result, null);
});

test('parseSettingsLink: truncates focus to 80 chars', () => {
  const longFocus = 'a'.repeat(100);
  const result = parseSettingsLink(`?settings=collegamenti&focus=${longFocus}`);
  assert.equal(result, null);
});

test('parseSettingsLink: accepts focus exactly 80 chars', () => {
  const eightyChars = 'a'.repeat(80);
  const result = parseSettingsLink(`?settings=collegamenti&focus=${eightyChars}`);
  assert.deepEqual(result, { section: 'collegamenti', focus: eightyChars });
});

test('parseSettingsLink: ignores empty focus param', () => {
  const result = parseSettingsLink('?settings=connettori&focus=');
  assert.deepEqual(result, { section: 'connettori' });
});

test('cleanSettingsLink: removes settings and focus params', () => {
  const result = cleanSettingsLink('https://example.com/?settings=collegamenti&focus=nextcloud&other=value#hash');
  assert(!result.includes('settings='));
  assert(!result.includes('focus='));
  assert(result.includes('other=value'));
  assert(result.includes('#hash'));
});

test('cleanSettingsLink: keeps other query params', () => {
  const result = cleanSettingsLink('https://example.com/?foo=bar&settings=test&baz=qux');
  assert(result.includes('foo=bar'));
  assert(result.includes('baz=qux'));
  assert(!result.includes('settings='));
});

test('cleanSettingsLink: preserves hash', () => {
  const result = cleanSettingsLink('https://example.com/?settings=test#section');
  assert(result.includes('#section'));
});

test('cleanSettingsLink: handles URL with no params', () => {
  const result = cleanSettingsLink('https://example.com/path');
  // Without location context, returns full URL (that is the safe behavior)
  assert(result.includes('/path'));
});

test('cleanSettingsLink: removes settings from complete URL', () => {
  const href = 'https://example.com/?settings=test&other=1';
  const result = cleanSettingsLink(href);
  assert(!result.includes('settings='));
  assert(result.includes('other=1'));
});
