// SPDX-License-Identifier: AGPL-3.0-only
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, writeFileSync, cpSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import {
  ROOT, flatten, unflatten, splitKey, parseIcu, importLocales, generateLocales,
  loadConfig, loadSrc, readLocales, readJson, serialize, SRC, ORDER_FILE, writeFiles,
} from './i18n-lib.mjs';

const config = loadConfig();

test('keys: dots inside a segment survive flatten/unflatten', () => {
  const o = { a: { 'x.y': 'one', b: 'two' }, c: 'three' };
  const pairs = flatten(o);
  assert.deepEqual(pairs.map((p) => p[0]), ['a.x\\.y', 'a.b', 'c']);
  assert.deepEqual(splitKey('a.x\\.y'), ['a', 'x.y']);
  assert.equal(JSON.stringify(unflatten(pairs)), JSON.stringify(o));
});

test('icu: accepts the supported subset', () => {
  for (const ok of ['Hello {name}', '{n, plural, one {# task} other {# tasks}}', "It''s {x}", "l''{x}", "don't {x}", "'{'literal'}'",
    '{g, select, f {she} other {they}}', '{d, date, short}']) {
    assert.deepEqual(parseIcu(ok).errors, [], ok);
  }
});

test('icu: rejects broken messages', () => {
  for (const bad of ['Hello {name', 'oops }', '{n, plural, one {x}}', '{n, bogus, other {x}}', '{ , }', "l'{x}", '{n, plural, few2 {x} other {y}}']) {
    assert.ok(parseIcu(bad).errors.length > 0, bad);
  }
});

test('icu: collects arguments including nested ones and #', () => {
  const p = parseIcu('{n, plural, one {# of {who}} other {# of {who}}}');
  assert.deepEqual(Object.keys(p.args).sort(), ['n', 'who']);
});

test('import is idempotent and preserves context notes', () => {
  const locales = { en: { a: { b: 'B' }, error: { x: 'X' } }, it: { a: { b: 'Bi' }, error: { x: 'Xi' } } };
  const first = importLocales(locales, config);
  assert.deepEqual(Object.keys(first.files).sort(), ['en/errors.json', 'en/web.json', 'it/errors.json', 'it/web.json']);
  const existing = { en: { web: [['a.b', { text: 'B', context: 'note' }]] } };
  const again = importLocales(locales, config, existing);
  assert.match(again.files['en/web.json'], /"context": "note"/);
  const third = importLocales(locales, config, existing);
  assert.deepEqual(third.files, again.files);
});

test('late arrivals: re-import picks up new keys with no change to the others', () => {
  const v1 = { en: { a: 'A' } };
  const v2 = { en: { a: 'A', n: { fresh: 'F' } } };
  const f1 = importLocales(v1, config).files['en/web.json'];
  const f2 = importLocales(v2, config).files['en/web.json'];
  assert.ok(f2.startsWith(f1.slice(0, f1.lastIndexOf('\n}'))));
  assert.match(f2, /"n.fresh": "F"/);
});

test('generate reproduces arbitrary top-level interleaving between domains', () => {
  const locales = { en: { z: { k: '1' }, error: { e: '2' }, a: { k: '3' } } };
  const { files, order } = importLocales(locales, config);
  const dir = mkdtempSync(join(tmpdir(), 'i18n-'));
  try {
    writeFiles(dir, files);
    const out = generateLocales(loadSrc(dir), order, ['en']);
    assert.equal(serialize(out.en), serialize(locales.en));
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test('committed i18n/src regenerates mem0-dashboard/locales byte for byte', () => {
  const order = readJson(ORDER_FILE);
  const src = loadSrc();
  const out = generateLocales(src, order, Object.keys(src));
  const cur = readLocales();
  assert.deepEqual(Object.keys(out).sort(), Object.keys(cur).sort());
  for (const lang of Object.keys(out)) assert.equal(serialize(out[lang]), serialize(cur[lang]), lang);
});

test('real locales survive import -> generate unchanged (lossless)', () => {
  const cur = readLocales();
  const { files, order } = importLocales(cur, config);
  const dir = mkdtempSync(join(tmpdir(), 'i18n-'));
  try {
    writeFiles(dir, files);
    const out = generateLocales(loadSrc(dir), order, Object.keys(cur));
    for (const lang of Object.keys(cur)) assert.equal(serialize(out[lang]), serialize(cur[lang]), lang);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test('check: a placeholder mismatch is a new error; CLI exit codes', () => {
  // Work on a copy of the repo parts the CLI touches.
  const dir = mkdtempSync(join(tmpdir(), 'i18n-repo-'));
  try {
    mkdirSync(join(dir, 'scripts'));
    cpSync(join(ROOT, 'scripts', 'i18n-lib.mjs'), join(dir, 'scripts', 'i18n-lib.mjs'));
    cpSync(join(ROOT, 'scripts', 'i18n-check.mjs'), join(dir, 'scripts', 'i18n-check.mjs'));
    mkdirSync(join(dir, 'i18n', 'src', 'en'), { recursive: true });
    mkdirSync(join(dir, 'i18n', 'src', 'it'));
    cpSync(join(ROOT, 'i18n', 'config.json'), join(dir, 'i18n', 'config.json'));
    writeFileSync(join(dir, 'i18n', 'src', 'en', 'web.json'), serialize({ 'a.b': 'Hi {name}', 'a.c': '{n, plural, one {# x} other {# xs}}' }));
    writeFileSync(join(dir, 'i18n', 'src', 'it', 'web.json'), serialize({ 'a.b': 'Ciao {nome}', 'a.c': '{n, plural, other {# x}}' }));
    writeFileSync(join(dir, 'i18n', 'src', 'it', 'errors.json'), serialize({}));
    const run = () => { try { return { code: 0, out: execFileSync('node', [join(dir, 'scripts', 'i18n-check.mjs')], { encoding: 'utf8', stdio: 'pipe' }) }; }
      catch (e) { return { code: e.status, out: String(e.stderr) }; } };
    const r = run();
    assert.equal(r.code, 1);
    assert.match(r.out, /placeholder it a\.b/);
    // Italian needs `one` and `many` per CLDR: the plural lacks `one`.
    assert.match(r.out, /plural it a\.c/);
    execFileSync('node', [join(dir, 'scripts', 'i18n-check.mjs'), '--update-baseline'], { stdio: 'pipe' });
    assert.equal(run().code, 0, 'baselined problems are tolerated');
    writeFileSync(join(dir, 'i18n', 'src', 'it', 'web.json'), serialize({ 'a.b': 'Ciao {nome}', 'a.c': '{n, plural, other {# x}}', 'a.d': '{oops' }));
    writeFileSync(join(dir, 'i18n', 'src', 'en', 'web.json'), serialize({ 'a.b': 'Hi {name}', 'a.c': '{n, plural, one {# x} other {# xs}}', 'a.d': 'D' }));
    assert.match(run().out, /icu it a\.d/);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});
