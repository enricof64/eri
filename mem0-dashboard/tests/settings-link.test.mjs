// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests for settings link parsing
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  LINK_SECTIONS,
  SECTION_ALIASES,
  STUDIO_TABS,
  parseSettingsLink,
  cleanSettingsLink,
  parseStudioLink,
  cleanStudioLink,
} from '../js/settings-link.js';

test('LINK_SECTIONS accepts every id ever emitted (the four ERI Brain links used to be dropped)', () => {
  for (const id of ['collegamenti', 'servizi', 'connettori', 'modelli', 'sorgenti', 'spazi',
    'proattivo', 'mymodels', 'memaccess', 'app', 'chat', 'telefono', 'gestisci', 'funzioni', 'utenti', 'me-profile', 'admin-people']) {
    assert.ok(LINK_SECTIONS.includes(id), id);
    assert.ok(parseSettingsLink(`?settings=${id}`), id);
  }
});

test('parseSettingsLink: valid section with focus', () => {
  const result = parseSettingsLink('?settings=collegamenti&focus=nextcloud');
  assert.deepEqual(result, { section: 'collegamenti', focus: 'nextcloud' });
});

test('parseSettingsLink: valid section without focus', () => {
  const result = parseSettingsLink('?settings=connettori');
  assert.deepEqual(result, { section: 'servizi' });
});

test('parseSettingsLink: unknown id is never silent (first section + notice)', () => {
  const result = parseSettingsLink('?settings=invalid&focus=test');
  assert.deepEqual(result, { section: 'collegamenti', focus: 'test', notice: 'unknown' });
});

test('parseSettingsLink: the four dropped ERI Brain links now land on their own section', () => {
  assert.deepEqual(parseSettingsLink('?settings=proattivo'), { section: 'proattivo' });
  assert.deepEqual(parseSettingsLink('?settings=mymodels'), { section: 'mymodels' });
  assert.deepEqual(parseSettingsLink('?settings=memaccess'), { section: 'memaccess' });
  assert.deepEqual(parseSettingsLink('?settings=app'), { section: 'app' });
});

test('parseSettingsLink: canonical ids map to the section that shows them today', () => {
  assert.deepEqual(parseSettingsLink('?settings=me-notifications'), { section: 'proattivo' });
  assert.deepEqual(parseSettingsLink('?settings=admin-people'), { section: 'utenti' });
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
  assert.deepEqual(result, { section: 'servizi' });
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

test('SECTION_ALIASES maps connettori and sorgenti to servizi', () => {
  assert.equal(SECTION_ALIASES.connettori, 'servizi');
  assert.equal(SECTION_ALIASES.sorgenti, 'servizi');
});

test('parseSettingsLink: applies alias for connettori', () => {
  const result = parseSettingsLink('?settings=connettori');
  assert.deepEqual(result, { section: 'servizi' });
});

test('parseSettingsLink: applies alias for sorgenti', () => {
  const result = parseSettingsLink('?settings=sorgenti');
  assert.deepEqual(result, { section: 'servizi' });
});

test('STUDIO_TABS maps tab names to subviews', () => {
  assert.equal(STUDIO_TABS.agents, 'agents');
  assert.equal(STUDIO_TABS.catalog, 'presets');
  for (const k of ['roster', 'notes', 'triggers', 'board']) assert.equal(STUDIO_TABS[k], k);   // SPEC §428
  assert.equal(STUDIO_TABS.presets, 'presets');
  assert.equal(STUDIO_TABS.hub, 'presets');
  assert.equal(STUDIO_TABS.tools, 'sources');
  assert.equal(STUDIO_TABS.sources, 'sources');
  assert.equal(STUDIO_TABS.skills, 'skills');
});

test('parseStudioLink: valid tab with focus', () => {
  const result = parseStudioLink('?studio=catalog&focus=agent-1');
  assert.deepEqual(result, { sub: 'presets', focus: 'agent-1' });
});

test('parseStudioLink: valid tab without focus', () => {
  const result = parseStudioLink('?studio=tools');
  assert.deepEqual(result, { sub: 'sources' });
});

test('parseStudioLink: returns null for invalid tab', () => {
  const result = parseStudioLink('?studio=invalid');
  assert.equal(result, null);
});

test('parseStudioLink: returns null for focus > 80 chars', () => {
  const result = parseStudioLink(`?studio=agents&focus=${'a'.repeat(81)}`);
  assert.equal(result, null);
});

test('parseStudioLink: ignores empty focus param', () => {
  const result = parseStudioLink('?studio=agents&focus=');
  assert.deepEqual(result, { sub: 'agents' });
});

test('cleanStudioLink: removes studio and focus params', () => {
  const result = cleanStudioLink('https://example.com/?studio=catalog&focus=agent-1&other=value#hash');
  assert(!result.includes('studio='));
  assert(!result.includes('focus='));
  assert(result.includes('other=value'));
  assert(result.includes('#hash'));
});
