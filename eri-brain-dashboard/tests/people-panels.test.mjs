// SPDX-License-Identifier: MPL-2.0
// The panels controller on a person's page: each part loads on its own, a part that is switched off disappears, a write reloads
// its part, a refusal is shown where it happened. Fake host, demo source, invented people.
import test from 'node:test';
import assert from 'node:assert/strict';
import { peopleH } from './_people-h.mjs';
import { demoSource } from '../js/people/source.js';
import { mountPanels, loadFlags, mergeChoice } from '../js/people/panels.js';

const TODAY = '2026-12-24';
const tick = () => new Promise((r) => setTimeout(r, 0));
const settle = async () => { for (let i = 0; i < 6; i++) await tick(); };

/** The least DOM the controller needs: slots holding HTML, a click that finds its [data-pim] target, form fields by name. */
function fakeHost() {
  const slots = {};
  const handlers = {};
  const fields = {};
  const host = {
    set innerHTML(v) { for (const m of String(v).matchAll(/data-slot="(\w+)"/g)) slots[m[1]] = { innerHTML: '' }; },
    querySelector(sel) {
      const m = /\[data-slot="(\w+)"\]/.exec(sel);
      if (m) return slots[m[1]];
      const f = /\[data-pim-form="([\w-]+)"\]$/.exec(sel);
      if (f) return { querySelectorAll: () => Object.entries(fields[f[1]] || {}).map(([name, value]) => ({ name, value })) };
      return null;
    },
    querySelectorAll: () => [],
    contains: () => true,
    addEventListener(t, fn) { handlers[t] = fn; },
    removeEventListener(t) { delete handlers[t]; },
  };
  const click = async (pim, dataset = {}) => {
    const b = { dataset: { pim, ...dataset } };
    await handlers.click({ target: { closest: () => b }, preventDefault() {} });
    await settle();
  };
  return { host, slots, click, fields, handlers };
}

async function mount(srcOverride, id = 4) {
  const src = srcOverride || demoSource({ today: TODAY });
  const f = fakeHost();
  const opened = [];
  let changed = 0;
  const detail = await src.contact(id);
  const people = (await src.contacts()).contacts;
  const p = mountPanels(f.host, { source: src, id, detail, people, h: peopleH(), open: (x) => opened.push(x), onChange: () => { changed++; }, today: TODAY });
  await settle();
  return { ...f, src, p, opened, changed: () => changed };
}

test('all five parts load on their own and draw', async () => {
  const m = await mount();
  assert.match(m.slots.rel.innerHTML, /Gino Ferrante/);
  assert.match(m.slots.ix.innerHTML, /Sunday call/);
  assert.match(m.slots.cm.innerHTML, /pear tart/);
  assert.match(m.slots.ph.innerHTML, /not linked to a person/);
  assert.match(m.slots.dates.innerHTML, /Birthday/);
});

test('a part that is switched off disappears; another failure is shown in its slot without taking the others down', async () => {
  const src = demoSource({ today: TODAY });
  src.interactions = async () => { throw Object.assign(new Error('pim.interactions_disabled'), { status: 404 }); };
  src.commitments = async () => { throw Object.assign(new Error('pim.database'), { status: 500 }); };
  const m = await mount(src);
  assert.equal(m.slots.ix.innerHTML, '');
  assert.match(m.slots.cm.innerHTML, /Could not load this part: pim\.database/);
  assert.match(m.slots.rel.innerHTML, /Gino Ferrante/);
});

test('confirming a proposed relation writes through the stored row and redraws; dismissing removes it', async () => {
  const m = await mount(null, 1);
  assert.match(m.slots.rel.innerHTML, /To confirm/);
  await m.click('rel-confirm', { id: '5', type: 'other' });
  assert.ok(!/To confirm/.test(m.slots.rel.innerHTML));
  assert.equal(m.changed(), 1, 'the list filters hear about it');
  const m2 = await mount(null, 1);
  await m2.click('rel-remove', { id: '5', type: 'other' });
  assert.ok(!/Gino Ferrante<\/button>/.test(m2.slots.rel.innerHTML));
});

test('adding a relation: a refusal stays on the part and says why; a good one closes the form and shows the row', async () => {
  const m = await mount(null, 1);
  await m.click('rel-add');
  assert.match(m.slots.rel.innerHTML, /id="cr-rel-form"/);
  m.fields.rel = { other: '', type: 'friend' };
  await m.click('rel-save');
  assert.match(m.slots.rel.innerHTML, /Pick a person and a relation type/);
  m.fields.rel = { other: '2', type: 'partner' };
  await m.click('rel-save');
  assert.match(m.slots.rel.innerHTML, /pim\.relation_exists/);
  m.fields.rel = { other: '8', type: 'friend' };
  await m.click('rel-save');
  assert.ok(!/<form/.test(m.slots.rel.innerHTML));
  assert.match(m.slots.rel.innerHTML, /Moretti Dora/);
});

test('suggestions are read first and only written when the person asks; then they are proposals to confirm', async () => {
  const m = await mount(null, 3);
  await m.click('rel-suggest');
  assert.match(m.slots.rel.innerHTML, /Bruno Lindqvist is parent of Cleo Lindqvist/);
  assert.equal((await m.src.relations()).relations.filter((r) => r.source === 'proposed').length, 1, 'nothing written yet');
  await m.click('rel-propose');
  assert.equal((await m.src.relations()).relations.filter((r) => r.source === 'proposed').length, 2);
  assert.match(m.slots.rel.innerHTML, /To confirm/);
});

test('commitments: a proposal is confirmed by a person; done and dismiss close an open one', async () => {
  const m = await mount(null, 6);
  assert.match(m.slots.cm.innerHTML, /portfolio template/);
  assert.match(m.slots.cm.innerHTML, /To confirm/);
  await m.click('cm-open', { id: '4' });
  assert.ok(!/To confirm/.test(m.slots.cm.innerHTML));
  assert.match(m.slots.cm.innerHTML, /portfolio template/);
  await m.click('cm-done', { id: '4' });
  assert.ok(!/data-cm="4"/.test(m.slots.cm.innerHTML));
  assert.match(m.slots.cm.innerHTML, /1 closed commitment/);
});

test('timeline: the kind filter narrows (the server filters, so paging stays right); a new entry needs words and lands at the top', async () => {
  const m = await mount();
  await m.click('ix-kind', { kind: 'meeting' });
  assert.ok(!/Sunday call/.test(m.slots.ix.innerHTML));
  assert.match(m.slots.ix.innerHTML, /Lunch at hers/);
  await m.click('ix-kind', { kind: 'meeting' });
  assert.match(m.slots.ix.innerHTML, /Sunday call/);
  await m.click('ix-add');
  m.fields.ix = { summary: '  ', kind: 'note', date: TODAY };
  await m.click('ix-save');
  assert.match(m.slots.ix.innerHTML, /Write what happened/);
  m.fields.ix = { summary: 'Sent the recipe', kind: 'mail', date: TODAY };
  await m.click('ix-save');
  assert.match(m.slots.ix.innerHTML, /Sent the recipe/);
  assert.ok(!/<form/.test(m.slots.ix.innerHTML));
});

test('opening someone from the tree, and a stale card: nothing is drawn once the page moved on', async () => {
  const m = await mount();
  await m.click('open', { id: '5' });
  assert.deepEqual(m.opened, ['5']);
  const f = fakeHost();
  const src = demoSource({ today: TODAY });
  mountPanels(f.host, { source: src, id: 4, detail: await src.contact(4), people: [], h: peopleH(), open() {}, isCurrent: () => false, today: TODAY });
  await settle();
  assert.equal(f.slots.rel.innerHTML, '');
});

test('list flags: who has open commitments, who has something to confirm (a commitment or a relation)', async () => {
  const f = await loadFlags(demoSource({ today: TODAY }));
  assert.deepEqual([...f.open].sort(), [4]);
  assert.deepEqual([...f.confirm].sort(), [1, 5, 6, 7]);
  const broken = demoSource({ today: TODAY });
  broken.allCommitments = async () => { throw new Error('x'); };
  assert.deepEqual([...(await loadFlags(broken)).open], [], 'a failed call just counts nothing');
});

test('mergeChoice reads one chosen card per group and the cards that fold into it', () => {
  const groups = [[{ id: 4 }, { id: 8 }], [{ id: 1 }, { id: 2 }]];
  const root = { querySelector: (sel) => (sel === 'input[name="keep-0"]:checked' ? { value: '8' } : null) };
  assert.deepEqual(mergeChoice(groups, root).map((x) => [x.keep.id, x.drop.map((d) => d.id)]), [[8, [4]]]);
});

test('photos: pick a person of the library, link, then unlink; a refusal is shown in the photos slot only', async () => {
  const m = await mount(null, 9);
  assert.match(m.slots.ph.innerHTML, /data-pim="ph-pick"/);
  await m.click('ph-pick');
  assert.match(m.slots.ph.innerHTML, /data-pim="ph-search"/);
  m.fields.ph = { q: 'han' };
  await m.click('ph-search');
  assert.match(m.slots.ph.innerHTML, /data-pim="ph-link"[^>]*data-id="p-hana"/);
  await m.click('ph-link', { id: 'p-hana' });
  assert.match(m.slots.ph.innerHTML, /data-pim="ph-unlink"/);
  assert.equal(m.changed() > 0, true);
  await m.click('ph-unlink', { id: String((await m.src.photoLinks(9)).links[0].id) });
  assert.match(m.slots.ph.innerHTML, /data-pim="ph-pick"/);
  // a library person already linked to somebody else is refused where it happened
  await m.click('ph-pick'); m.fields.ph = { q: 'fiona' }; await m.click('ph-search');
  await m.click('ph-link', { id: 'p-fiona' });
  assert.match(m.slots.ph.innerHTML, /role="alert"/);
});

test('to confirm: nothing is linked until a person picks; the list empties and the tab is told', async () => {
  const { mountToConfirm } = await import('../js/people/panels.js');
  const src = demoSource({ today: TODAY });
  const host = { hidden: true, innerHTML: '', handlers: {}, addEventListener(t, f) { this.handlers[t] = f; }, removeEventListener() {}, contains: () => true };
  let told = 0;
  const c = mountToConfirm(host, { source: src, h: peopleH(), onChange: () => { told++; } });
  await settle();
  assert.equal(host.hidden, false);
  assert.match(host.innerHTML, /h\*\*\*@example\.org/);
  assert.match(host.innerHTML, /data-pim="cand-confirm"[^>]*data-person="4"/);
  assert.equal((await src.toConfirm()).candidates.length, 1);       // drawing it changed nothing
  await host.handlers.click({ target: { closest: () => ({ dataset: { pim: 'cand-confirm', id: 'c1', person: '4' } }) } });
  await settle();
  assert.equal(host.hidden, true);
  assert.equal(told, 1);
  c.destroy();
});

test('timeline: a long history comes in pages, «load more» goes on from the oldest day, and the end hides the button', async () => {
  const src = demoSource({ today: TODAY });
  const all = Array.from({ length: 130 }, (_, i) => ({ id: 1000 + i, person_id: 4, summary: `Entry ${i}`, description: '', date: new Date(Date.UTC(2026, 11, 20) - i * 86400000).toISOString().slice(0, 10), kind: 'note', source: 'manual' }));
  const asked = [];
  src.interactions = async (id, f = {}) => { asked.push({ ...f }); return { person_id: id, interactions: all.filter((r) => !f.to || r.date <= f.to).slice(0, 100) }; };
  const m = await mount(src);
  assert.match(m.slots.ix.innerHTML, /data-pim="ix-more"/);
  assert.match(m.slots.ix.innerHTML, /cr-tl-scroll/);
  await m.click('ix-more');
  assert.equal(asked.at(-1).to, all[99].date);                           // from the oldest day shown
  assert.match(m.slots.ix.innerHTML, /Entry 129/);
  assert.ok(!/data-pim="ix-more"/.test(m.slots.ix.innerHTML));         // 30 new rows < a page: the end
  await m.click('ix-kind', { kind: 'mail' });
  assert.equal(asked.at(-1).kind, 'mail'); assert.equal(asked.at(-1).to, undefined);   // a new filter starts again from the newest
});

test('timeline: the person edits or clears the short text of a day of messages', async () => {
  const m = await mount();
  assert.match(m.slots.ix.innerHTML, /asked which pear tree to prune/);
  await m.click('ixt-edit', { id: '3' });
  assert.match(m.slots.ix.innerHTML, /<textarea[^>]*name="text"/);
  m.fields['ix-text'] = { text: '  My own words about the garden  ' };
  await m.click('ixt-save', { id: '3' });
  assert.match(m.slots.ix.innerHTML, /My own words about the garden/);
  assert.ok(!/asked which pear tree/.test(m.slots.ix.innerHTML) && !/<textarea/.test(m.slots.ix.innerHTML));
  await m.click('ixt-clear', { id: '3' });
  assert.ok(!/My own words/.test(m.slots.ix.innerHTML));
  assert.match(m.slots.ix.innerHTML, /12 messages/);                    // the counts stay
});
