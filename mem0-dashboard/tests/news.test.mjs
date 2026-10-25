/**
 * News model — pure functions for story grouping, preferences, and time.
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import * as NM from '../js/tabs/news-model.js';

test('groupStories: priority sections first (in priority order), then sections order, then alphabetical', () => {
  const stories = [
    { id: 1, section: 'Tech' },
    { id: 2, section: 'Politics' },
    { id: 3, section: 'Sport' },
    { id: 4, section: 'Business' },
    { id: 5, section: 'Tech' },
  ];

  const result = NM.groupStories(stories, ['Sport', 'Tech'], ['Politics']);
  assert.equal(result.length, 4);
  assert.equal(result[0].section, 'Politics');
  assert.equal(result[0].priority, true);
  assert.equal(result[1].section, 'Sport');
  assert.equal(result[1].priority, false);
  assert.equal(result[2].section, 'Tech');
  assert.equal(result[2].priority, false);
  assert.equal(result[3].section, 'Business');
  assert.equal(result[3].priority, false);
  assert.equal(result[0].stories.length, 1);
  assert.equal(result[2].stories.length, 2);
});

test('groupStories: empty groups omitted, unknown sections appear last alphabetically', () => {
  const stories = [
    { id: 1, section: 'A' },
    { id: 2, section: 'Z' },
  ];

  const result = NM.groupStories(stories, ['B', 'C'], []);
  assert.equal(result.length, 2);
  assert.equal(result[0].section, 'A');
  assert.equal(result[1].section, 'Z');
});

const PREFS = {
  enabled: true, sections: ['World', 'Tech', 'Sport'], priority_sections: ['Tech'],
  filters: 'Football: results only', include_topics: ['chips'], exclude_topics: ['horoscope'],
  min_score: 1, per_source_cap: 5, digest_max: 6,
  editions: [{ key: 'morning', time: '08:30', enabled: true }, { key: 'evening', time: '19:00', enabled: false }],
};

test('formFromPrefs: lists become one entry per line, numbers kept', () => {
  const f = NM.formFromPrefs(PREFS);
  assert.equal(f.sections, 'World\nTech\nSport');
  assert.equal(f.priority_sections, 'Tech');
  assert.equal(f.min_score, 1);
  assert.deepEqual(f.editions[1], { key: 'evening', time: '19:00', enabled: false });
});

test('formFromPrefs: defaults match the server (min score 2, 08:30 / 19:00)', () => {
  const f = NM.formFromPrefs(null);
  assert.equal(f.enabled, false);
  assert.equal(f.min_score, 2);
  assert.equal(f.per_source_cap, 8);
  assert.deepEqual(f.editions.map(e => e.time), ['08:30', '19:00']);
});

test('bodyFromPrefsForm: round trip from prefs', () => {
  const r = NM.bodyFromPrefsForm(NM.formFromPrefs(PREFS));
  assert.deepEqual(r.body, PREFS);
});

test('bodyFromPrefsForm: lists split on commas and lines, trimmed and deduplicated', () => {
  const f = { ...NM.formFromPrefs(PREFS), sections: ' World, tech \n\nTech\nSport ', include_topics: '' };
  const r = NM.bodyFromPrefsForm(f);
  assert.deepEqual(r.body.sections, ['World', 'tech', 'Sport']);
  assert.deepEqual(r.body.include_topics, []);           // cleared, still sent
});

test('bodyFromPrefsForm: an emptied filter is sent as an empty string', () => {
  const r = NM.bodyFromPrefsForm({ ...NM.formFromPrefs(PREFS), filters: '   ' });
  assert.equal(r.body.filters, '');
});

test('bodyFromPrefsForm: every validation names its field', () => {
  const ok = NM.formFromPrefs(PREFS);
  assert.equal(NM.bodyFromPrefsForm({ ...ok, sections: ' \n ' }).error, 'sections');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, filters: 'x'.repeat(2001) }).error, 'filters');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, min_score: 4 }).error, 'min_score');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, min_score: '' }).error, 'min_score');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, per_source_cap: 0 }).error, 'per_source_cap');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, per_source_cap: 51 }).error, 'per_source_cap');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, digest_max: 2 }).error, 'digest_max');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, digest_max: 16 }).error, 'digest_max');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, editions: [{ key: 'morning', time: '24:00', enabled: true }] }).error, 'time');
  assert.equal(NM.bodyFromPrefsForm({ ...ok, editions: [{ key: 'morning', time: '8:30', enabled: true }] }).error, 'time');
  assert.ok(NM.bodyFromPrefsForm({ ...ok, filters: 'x'.repeat(2000) }).body);
});

test('currentEdition: morning before 14:00, evening after', () => {
  assert.equal(NM.currentEdition(new Date(2026, 0, 1, 13, 59)), 'morning');
  assert.equal(NM.currentEdition(new Date(2026, 0, 1, 14, 0)), 'evening');
});

test('sourcesLabel: first feed and count of more', () => {
  const sources = [
    { feed: 'BBC News', url: 'bbc.com/1', item_id: '1' },
    { feed: 'Reuters', url: 'reuters.com/1', item_id: '2' },
    { feed: 'AP', url: 'ap.com/1', item_id: '3' },
  ];

  const label = NM.sourcesLabel(sources);
  assert.equal(label.first, 'BBC News');
  assert.equal(label.more, 2);
});

test('sourcesLabel: single source', () => {
  const label = NM.sourcesLabel([{ feed: 'Solo Feed', url: 'solo.com', item_id: '1' }]);
  assert.equal(label.first, 'Solo Feed');
  assert.equal(label.more, 0);
});

test('sourcesLabel: no sources', () => {
  const label = NM.sourcesLabel([]);
  assert.equal(label.first, '');
  assert.equal(label.more, 0);
});

test('relTime: returns the right time bucket', () => {
  const now = 1000000; // current time in ms

  // 30 seconds ago
  const t1 = NM.relTime(now / 1000 - 30, now);
  assert.equal(t1.key, 'now');

  // 5 minutes ago
  const t2 = NM.relTime(now / 1000 - 5 * 60, now);
  assert.equal(t2.key, 'minutes');
  assert.equal(t2.n, 5);

  // 3 hours ago
  const t3 = NM.relTime(now / 1000 - 3 * 3600, now);
  assert.equal(t3.key, 'hours');
  assert.equal(t3.n, 3);

  // 2 days ago
  const t4 = NM.relTime(now / 1000 - 2 * 86400, now);
  assert.equal(t4.key, 'days');
  assert.equal(t4.n, 2);
});

test('relTime: default nowMs to Date.now()', () => {
  const epochS = Math.floor(Date.now() / 1000) - 5 * 60; // 5 min ago
  const result = NM.relTime(epochS);
  assert.equal(result.key, 'minutes');
  assert.equal(result.n, 5);
});
