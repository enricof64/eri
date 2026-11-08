// «Mappe» on the project page (SPEC §181 P1): the pure rules of the tab in
// js/work/model.js, the tab's wiring in progetti.js, and the strings in both
// languages. No DOM, no network.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import * as M from '../js/work/model.js';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');
const it = JSON.parse(read('../locales/it.json'));
const en = JSON.parse(read('../locales/en.json'));

test('the map page URL: the space and project from the path, encoded', () => {
  assert.equal(M.mapsViewUrl('ws_1', 'pr_2'), '/assist/v1/app/spaces/ws_1/projects/pr_2/maps/floorplan/view');
  assert.equal(M.mapsViewUrl('a/b', 'c d'), '/assist/v1/app/spaces/a%2Fb/projects/c%20d/maps/floorplan/view');
});

test('mapsState: none, active, ready with staleness, failed, unavailable; the action', () => {
  assert.deepEqual(M.mapsState({ available: true, can_generate: true }).phase, 'none');
  assert.equal(M.mapsState({ available: true, can_generate: true }).action, 'generate');
  assert.equal(M.mapsState({ available: true, can_generate: false }).action, null);
  const q = M.mapsState({ can_generate: true, status: { state: 'queued', position: 2 } });
  assert.equal(q.phase, 'active'); assert.equal(q.position, 2); assert.equal(q.action, null);
  const r = M.mapsState({ can_generate: true, status: { state: 'running', progress: { llm_calls: 3 } } });
  assert.deepEqual(r.progress, { llm_calls: 3 });
  const ok = M.mapsState({ can_generate: true, status: { state: 'done' }, meta: { commit: 'abcdef1234567' }, behind: 4 });
  assert.equal(ok.phase, 'ready'); assert.equal(ok.commit, 'abcdef1'); assert.equal(ok.stale, true);
  assert.equal(ok.action, 'update');
  const cur = M.mapsState({ meta: { commit: 'a' }, behind: 0 });
  assert.equal(cur.stale, false); assert.equal(cur.behind, 0);
  assert.equal(M.mapsState({ meta: { commit: 'a' } }).behind, null);
  // a failed refresh keeps the previous map, and says why
  const f = M.mapsState({ status: { state: 'failed', error: 'token_cap' }, meta: { commit: 'a' } });
  assert.equal(f.phase, 'ready'); assert.equal(f.error, 'token_cap');
  assert.equal(M.mapsState({ status: { state: 'failed', error: 'no_map' } }).phase, 'failed');
  assert.equal(M.mapsState({ available: false, reason: 'no_repo' }).phase, 'unavailable');
  assert.equal(M.mapsState(null).phase, 'none');
});

test('durations and token counts, short', () => {
  assert.equal(M.mapsDuration(0), ''); assert.equal(M.mapsDuration(30), '1 min');
  assert.equal(M.mapsDuration(720), '12 min'); assert.equal(M.mapsDuration(3900), '1 h 5 min');
  assert.equal(M.mapsDuration(7200), '2 h');
  assert.equal(M.mapsTokens(0), ''); assert.equal(M.mapsTokens(900), '900');
  assert.equal(M.mapsTokens(850_000), '850 k'); assert.equal(M.mapsTokens(1_234_567, 'it'), '1,2 M');
});

test('the tab is on the project page, next to Codice, with a sandboxed frame', () => {
  const src = read('../js/tabs/progetti.js');
  assert.match(src, /const TABS = \['panoramica', 'ticket', 'codice', 'mappe', 'file'/);
  assert.match(src, /mappe: tabMaps/);
  const tab = src.slice(src.indexOf('async function tabMaps'), src.indexOf('async function mapsGenerate'));
  assert.match(tab, /sandbox="allow-scripts"/);
  assert.doesNotMatch(tab, /allow-same-origin/);
  assert.match(tab, /M\.mapsViewUrl\(/);
  assert.match(src, /a === 'maps-generate'/);
  assert.match(src, /\[data-maps-local\]/);
});

test('every Mappe string exists in Italian and English', () => {
  const keys = (o, p = '') => Object.entries(o).flatMap(([k, v]) => (v && typeof v === 'object' ? keys(v, `${p}${k}.`) : [`${p}${k}`]));
  // Italian adds the `_many` plural form (i18n-lint requires it), English has none
  const a = keys(it.tab.progetti.maps).filter(k => !k.endsWith('_many')).sort();
  const b = keys(en.tab.progetti.maps).sort();
  assert.deepEqual(a, b);
  assert.equal(it.tab.progetti.tab.mappe, 'Mappe');
  assert.equal(en.tab.progetti.tab.mappe, 'Maps');
  // the cloud first map says where the code goes
  assert.match(it.tab.progetti.maps.next_cloud, /cloud/);
  assert.match(it.tab.progetti.maps.next_cloud, /\{model\}/);
  // every error the runner can write has its sentence
  for (const e of ['timeout', 'token_cap', 'outside_changes', 'head_moved', 'no_map', 'engine_failed', 'interrupted'])
    assert.ok(it.tab.progetti.maps.error[e], e);
});
