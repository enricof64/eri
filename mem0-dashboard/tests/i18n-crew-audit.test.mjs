// SPDX-License-Identifier: AGPL-3.0-only
// Every user-facing string of the Crew section and of the safety settings screen is a key present in BOTH shipped languages, and no
// literal English or Italian sits in the code (markup text, placeholder, aria-label, title). The Android screens are checked the same way.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, existsSync } from 'node:fs';

import * as M from '../js/tabs/crews-model.js';
import * as SM from '../js/tabs/safety-settings-model.js';

const LANGS = ['en', 'it'];
const loc = Object.fromEntries(LANGS.map(l => [l, JSON.parse(readFileSync(new URL(`../locales/${l}.json`, import.meta.url), 'utf8'))]));
const get = (o, key) => key.split('.').reduce((a, k) => (a && typeof a === 'object' ? a[k] : undefined), o);
const read = rel => readFileSync(new URL(rel, import.meta.url), 'utf8');

/** Dynamic key families used by crews.js, with the values each one takes. */
const FAMILIES = {
  'tab.crews.level.': M.LEVELS, 'tab.crews.state.': Object.keys(M.STATE_TONE), 'tab.crews.kind.': M.KINDS,
  'tab.crews.flow.': M.FLOWS, 'tab.crews.where.': M.KINDS, 'tab.crews.err.': ['name', 'no_members', 'cap', 'lead_agent', 'member_agent', 'remote', 'flow_steps', 'loop_steps'],
  'tab.crews.src.': ['eri', 'validated', 'community'], 'tab.crews.rolename.': ['planner', 'writer', 'reviewer', 'lead'], 'tab.crews.runs_on.': ['chat', 'code'],
  'tab.sistema.safety.tool.': SM.TOOLCHAIN, 'tab.sistema.safety.level.': SM.AUTONOMY,
};
/** A family the code does not enumerate (audit actors, audited field names): whatever English has under that prefix, Italian must have too. */
function openFamily(prefix) {
  const i = prefix.lastIndexOf('.');
  const node = get(loc.en, prefix.slice(0, i));
  const tail = prefix.slice(i + 1);
  return node && typeof node === 'object' ? Object.keys(node).filter(k => k.startsWith(tail)).map(k => k.slice(tail.length)) : [];
}

function keysOf(src) {
  const out = new Set();
  for (const m of src.matchAll(/\bt\(\s*(['"`])([\w.]+(?:\$\{[^}]*\}[\w.]*)*)\1/g)) {
    const k = m[2];
    if (!k.includes('${')) { out.add(k); continue; }
    const prefix = k.slice(0, k.indexOf('${'));
    const vals = FAMILIES[prefix] || openFamily(prefix);
    assert.ok(vals.length, `the dynamic key family «${prefix}» has no keys`);
    for (const v of vals) out.add(prefix + v);
  }
  return out;
}

/** Literal user-facing text in markup: text between tags, placeholder/aria-label/title/alt attributes. */
function literals(src) {
  const bad = [];
  for (const lit of src.matchAll(/`((?:[^`\\]|\\.)*)`/gs)) {
    const body = lit[1].replace(/\$\{(?:[^{}`]|`[^`]*`|\{[^{}]*\})*\}/g, '\u0000');
    if (!/<[a-zA-Z]/.test(body)) continue;
    for (const m of body.matchAll(/>([^<>]*)</g)) if (/[A-Za-z]{3,}/.test(m[1].replace(/\u0000/g, ' '))) bad.push(m[1].trim());
    for (const m of body.matchAll(/\b(?:placeholder|aria-label|title|alt)="([^"\u0000]*)"/g)) if (/[A-Za-z]{3,}/.test(m[1])) bad.push(m[1]);
  }
  return bad;
}

for (const file of ['../js/tabs/crews.js', '../js/tabs/safety-settings.js']) {
  test(`${file}: every key exists in both languages and no literal text is in the markup`, () => {
    const src = read(file);
    for (const k of keysOf(src)) for (const l of LANGS) assert.equal(typeof get(loc[l], k), 'string', `${l} lacks ${k}`);
    assert.deepEqual(literals(src), [], 'literal user-facing text in the markup: use t()');
  });
}

test('the tab.crews tree has the same keys in both languages', () => {
  const flat = (o, p = '') => Object.entries(o).flatMap(([k, v]) => (v && typeof v === 'object' ? flat(v, `${p}${k}.`) : [`${p}${k}`]));
  const [en, it] = LANGS.map(l => new Set(flat(loc[l].tab.crews)));
  assert.deepEqual([...en].filter(k => !it.has(k)), []);
  assert.deepEqual([...it].filter(k => !en.has(k)), []);
});

test('Android: the Crew and safety screens use only resource strings, present in values and values-it', () => {
  const root = new URL('../../apps/brain-android/core/chatui/src/commonMain/', import.meta.url);
  if (!existsSync(root)) return;
  const names = dir => {
    const out = new Set();
    for (const f of readdirSync(new URL(`composeResources/${dir}/`, root))) {
      for (const m of readFileSync(new URL(`composeResources/${dir}/${f}`, root), 'utf8').matchAll(/<(?:string|plurals)\s+name="([^"]+)"/g)) out.add(m[1]);
    }
    return out;
  };
  const en = names('values'), it = names('values-it');
  for (const f of ['CrewsScreen', 'SafetyScreen']) {
    const src = readFileSync(new URL(`kotlin/io/github/enricof64/eri/chat/ui/${f}.kt`, root), 'utf8');
    for (const m of src.matchAll(/Res\.(?:string|plurals)\.(\w+)/g)) { assert.ok(en.has(m[1]), `${f}: ${m[1]} missing in values`); assert.ok(it.has(m[1]), `${f}: ${m[1]} missing in values-it`); }
    const lit = [...src.matchAll(/(?:Text|BrainButton|PageTopBar|CrewInput|CrewField)\(\s*"([^"$]*[A-Za-z]{3,}[^"]*)"/g)].map(m => m[1]);
    assert.deepEqual(lit, [], `${f}: literal text, use stringResource`);
  }
  for (const k of [...en].filter(k => /^(crews|safety)_/.test(k))) assert.ok(it.has(k), `values-it lacks ${k}`);
  for (const k of [...it].filter(k => /^(crews|safety)_/.test(k))) assert.ok(en.has(k), `values lacks ${k}`);
});

test('the literal-text detector does catch a hard-coded string', () => {
  assert.equal(literals('const h = `<div title="Open">Hello ${x}</div>`;').length, 2);
  assert.equal(literals('const h = `<div title="${t(\'a.b\')}">${escHtml(t(\'a.b\'))} · ${x}</div>`;').length, 0);
});
