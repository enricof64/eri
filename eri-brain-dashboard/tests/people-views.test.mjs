// SPDX-License-Identifier: MPL-2.0
// The people screens as HTML, drawn with the real catalogs in both languages (a missing key throws), escaped, labelled. Invented data.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { peopleH } from './_people-h.mjs';
import { flatCatalog } from './_mail-app-h.mjs';
import * as V from '../js/people/views.js';
import * as M from '../js/people/model.js';
import { demoSource } from '../js/people/source.js';

const HERE = dirname(fileURLToPath(import.meta.url));
const TODAY = '2026-12-24';

async function world() {
  const s = demoSource({ today: TODAY });
  return {
    s,
    tree: await s.tree(1), dora: await s.tree(4),
    ix: (await s.interactions(4)).interactions, cm: (await s.commitments(4)).commitments, allcm: (await s.allCommitments('')).commitments,
    detail: await s.contact(4), people: (await s.contacts()).contacts,
  };
}

for (const lang of ['en', 'it']) {
  test(`every screen draws in ${lang} with the real catalog`, async () => {
    const h = peopleH(lang);
    const w = await world();
    const sug = (await w.s.suggestions(3)).suggestions;
    const rel = V.relationsHtml(h, { tree: M.treeView(w.tree), suggestions: sug, suggested: true, people: w.people.slice(1), form: true, error: '', busy: false, selfName: 'Ada' });
    assert.match(rel, /Dora Moretti/); assert.match(rel, /cr-pim-form/); assert.match(rel, /Bruno Lindqvist/);
    V.interactionsHtml(h, { view: M.timelineView(w.ix), kind: 'call', source: 'mail', form: true, error: 'x', today: TODAY });
    V.commitmentsHtml(h, { view: M.commitmentsView(w.allcm, TODAY), form: true, error: 'x' });
    V.photosHtml(h, { linked: true, assets: (await w.s.photos(7)).assets, more: true });
    V.photosHtml(h, { linked: false, assets: [], more: false });
    V.datesHtml(h, { dates: M.upcomingDates(w.detail, TODAY) });
    V.filtersHtml(h, { companies: M.companiesOf(w.people), company: 'Kestrel Labs', only: 'open', sort: 'recent', dupes: 1 });
    V.mergeHtml(h, { groups: M.duplicateGroups(w.people), supported: false, error: 'e' });
  });
}

test('proposed things say so and can be confirmed or dismissed; confirmed ones can only be removed', async () => {
  const h = peopleH();
  const w = await world();
  const html = V.relationsHtml(h, { tree: M.treeView(w.tree), suggestions: null, people: [], form: false });
  assert.match(html, /To confirm/);
  assert.match(html, /data-pim="rel-confirm"[^>]*data-type="other"/);
  assert.equal((html.match(/data-pim="rel-confirm"/g) || []).length, 1, 'only the proposal can be confirmed');
  assert.equal((html.match(/data-pim="rel-remove"/g) || []).length, 7, 'every row can be removed or dismissed');
  const cm = V.commitmentsHtml(h, { view: M.commitmentsView(w.allcm, TODAY), form: false });
  assert.match(cm, /data-pim="cm-open"/);
  assert.match(cm, /overdue since/);
  assert.match(cm, /1 closed commitment/);
});

test('«between others» reads as a sentence and carries the side; the page says what is between whom', async () => {
  const w = await world();
  const html = V.relationsHtml(peopleH(), { tree: M.treeView(w.tree), suggestions: null, people: [], form: false });
  assert.match(html, /Dora Moretti is partner of Gino Ferrante/);
  assert.match(V.relationsHtml(peopleH('it'), { tree: M.treeView(w.tree), suggestions: null, people: [], form: false }), /Dora Moretti è partner di Gino Ferrante/);
  assert.match(html, /Grandparent · maternal side/);
});

test('names and text from a person or a server never become markup', () => {
  const h = peopleH();
  const evil = '<img src=x onerror=alert(1)>';
  const tree = { is_me: false, relations: [{ person_id: 4, name: evil, is: 'friend', source: 'manual', scope: 'mine' }], among_others: [] };
  assert.ok(!V.relationsHtml(h, { tree: M.treeView(tree), suggestions: null, people: [], form: false }).includes('<img'));
  const ix = [{ id: 1, date: '2026-12-01', kind: 'note', source: 'manual', summary: evil }];
  assert.ok(!V.interactionsHtml(h, { view: M.timelineView(ix), form: false, today: TODAY }).includes('<img'));
  const cm = [{ id: 1, text: evil, direction: 'owed_by_me', status: 'open', due: null }];
  assert.ok(!V.commitmentsHtml(h, { view: M.commitmentsView(cm, TODAY), form: false }).includes('<img'));
  assert.ok(!V.filtersHtml(h, { companies: [evil], company: evil, only: '', sort: 'name', dupes: 0 }).includes('<img'));
  assert.ok(!V.mergeHtml(h, { groups: [[{ id: 1, name: evil }, { id: 2, name: 'x' }]], supported: true }).includes('<img'));
});

test('accessible: sections are named by their heading, controls have names, the form hides the side until it matters', async () => {
  const h = peopleH();
  const w = await world();
  const html = V.relationsHtml(h, { tree: M.treeView(w.tree), suggestions: null, people: w.people, form: true, selfName: 'Ada' });
  assert.match(html, /<section[^>]*aria-labelledby="cr-rel-h"/);
  assert.match(html, /id="cr-rel-h"/);
  assert.match(html, /aria-expanded="true" aria-controls="cr-rel-form"/);
  assert.match(html, /<label data-side hidden>/);
  assert.ok(!/<button(?![^>]*aria-label)[^>]*>×/.test(html), 'an icon-only button has a label');
  assert.match(V.filtersHtml(h, { companies: [], dupes: 0 }), /role="group" aria-label="Filter the list"/);
  assert.ok(!V.filtersHtml(h, { companies: [], dupes: 0 }).includes('data-pim="dupes"'), 'no duplicates, no button');
  const mrg = V.mergeHtml(h, { groups: M.duplicateGroups(w.people), supported: false });
  assert.match(mrg, /Merging needs a newer server/);
  assert.match(mrg, /data-pim="merge-go"[^>]*disabled/);
  assert.match(mrg, /<fieldset[^>]*><legend>/);
});

test('every literal tab.crm key used by the people screens exists in both catalogs', () => {
  const src = ['people/views.js', 'people/panels.js', 'tabs/crm.js'].map((f) => readFileSync(join(HERE, '..', 'js', f), 'utf8')).join('\n');
  const keys = new Set([...src.matchAll(/['"`](tab\.crm\.pim_[a-z_]+)['"`]/g)].map((m) => m[1]));
  assert.ok(keys.size > 50, 'the scan found the keys');
  for (const lang of ['en', 'it']) {
    const cat = flatCatalog(lang);
    for (const k of keys) assert.ok(k in cat || `${k}_other` in cat, `${lang}: ${k}`);
    for (const c of M.REL_TYPES) assert.ok(`tab.crm.relty_${V.relKey(c)}` in cat, `${lang}: rel_${c}`);
    for (const x of ['manual', 'call_note', 'call_transcript', 'messaging', 'mail', 'photo', 'import']) assert.ok(`tab.crm.pim_src_${x}` in cat, `${lang}: src ${x}`);
    for (const k of M.IX_KINDS) assert.ok(`tab.crm.heat_kind_${k}` in cat);
  }
});

for (const lang of ['en', 'it']) {
  test(`timeline box in ${lang}: a scrolling region, counts, the short text, the kind filter, load more; no raw body`, () => {
    const h = peopleH(lang);
    const ix = [
      { id: 1, date: '2026-12-20', kind: 'message', source: 'messaging', summary: '×12 (↓8 ↑4)', description: 'Agreed to meet on Saturday <b>at ten</b>.' },
      { id: 2, date: '2026-12-19', kind: 'mail', source: 'mail', summary: '×1 (↓1 ↑0)', description: '' },
      { id: 3, date: '2026-12-18', kind: 'call', source: 'call_transcript', summary: 'Long call', description: 'RAW TRANSCRIPT SECRET' },
    ];
    const html = V.interactionsHtml(h, { view: M.timelineView(ix), kind: '', source: '', form: false, today: TODAY, more: true });
    assert.match(html, /class="cr-tl-scroll" role="region" tabindex="0"/);
    assert.match(html, lang === 'en' ? /12 messages \(↓8 received, ↑4 sent\)/ : /12 messaggi \(↓8 ricevuti, ↑4 inviati\)/);
    assert.match(html, lang === 'en' ? /1 mail \(/ : /1 mail \(/);
    assert.match(html, /Agreed to meet on Saturday &lt;b&gt;at ten&lt;\/b&gt;/);
    assert.ok(!html.includes('<b>') && !html.includes('RAW TRANSCRIPT'));
    assert.match(html, /data-pim="ix-more"/);
    assert.match(html, /data-kind="" aria-pressed="true"/);                                  // «All» is the pressed filter
    for (const k of ['mail', 'call', 'message']) assert.match(html, new RegExp(`data-kind="${k}"`));
    assert.match(html, /data-pim="ixt-edit"/);                                              // a day of messages can be edited; a call cannot
    assert.equal((html.match(/data-pim="ixt-edit"/g) || []).length, 2);
    const editing = V.interactionsHtml(h, { view: M.timelineView(ix), kind: '', source: '', form: false, today: TODAY, editing: 1 });
    assert.match(editing, /data-pim-form="ix-text"/); assert.match(editing, /maxlength="300"/);
  });
}
