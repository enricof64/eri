// SPDX-License-Identifier: MPL-2.0
// ERI Mail M9 slice 5, the web side: reply templates in settings. Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_mail-app-h.mjs';
import { templatesPageHtml, blankTemplates, createTemplates } from '../js/mail-app/templates-ui.js';
import { settingsNavHtml, settingsPageHtml } from '../js/mail-app/settings.js';
import { createSource } from '../js/mail-app/source.js';
import { createClient } from '../js/mail/client.js';

const T1 = { id: 'tp_0123456789abcdef', name: 'Thanks <b>', subject: 'Re: {{name}}', body: 'Hi {{name}}' };

test('the nav entry and the page exist only when the server has templates on', () => {
  const h = makeH();
  assert.ok(!settingsNavHtml(h, 'accounts').includes('settings/templates') && settingsNavHtml(h, 'accounts', false, true).includes('settings/templates'));
  assert.ok(templatesPageHtml(h, blankTemplates()).includes('not switched on'));
  assert.ok(settingsPageHtml(h, { section: 'templates', accounts: [], templates: { ...blankTemplates(), enabled: true, list: [T1] }, prefs: {}, themeChoice: 'auto' }).includes('Thanks &lt;b&gt;'));
});

test('the list escapes, the form carries the variables hint, nothing is sent from here', () => {
  const h = makeH();
  const html = templatesPageHtml(h, { ...blankTemplates(), enabled: true, list: [T1], form: { id: T1.id, name: T1.name, subject: T1.subject, body: T1.body } });
  assert.ok(html.includes('Thanks &lt;b&gt;') && !html.includes('Thanks <b>') && html.includes('{{name}}') && html.includes('data-tpl-form') && html.includes('Nothing is sent from here'));
  assert.ok(templatesPageHtml(makeH('it'), { ...blankTemplates(), enabled: true, list: [] }).includes('Nessun modello'));
});

function wire(over = {}) {
  const calls = [];
  const st = { templates: { ...blankTemplates() } };
  const source = { templates: { list: async () => { calls.push('list'); return { templates: [T1] }; }, save: async (b, id) => { calls.push(['save', b, id]); return {}; }, remove: async id => { calls.push(['remove', id]); return {}; }, ...over } };
  let paints = 0;
  return { calls, st, c: createTemplates({ st, source, paint: () => { paints++; }, confirm: () => true, h: makeH() }) };
}
const el = (tpl, extra = {}) => ({ dataset: { tpl, ...extra } });

test('load turns the section on, a server that has it off keeps it hidden', async () => {
  const { st, c } = wire(); await c.load();
  assert.deepEqual([st.templates.enabled, st.templates.list.length], [true, 1]);
  const off = wire({ list: async () => { throw Object.assign(new Error('x'), { status: 404 }); } }); await off.c.load();
  assert.equal(off.st.templates.enabled, false);
});

test('new, edit, save (create or replace), delete', async () => {
  const { st, calls, c } = wire(); await c.load();
  c.click(el('new')); assert.equal(st.templates.form.id, '');
  const form = { dataset: { id: '' }, querySelector: s => ({ value: { '[data-f="name"]': 'N', '[data-f="subject"]': 'S', '[data-f="body"]': 'B' }[s] }) };
  await c.submit(form);
  assert.deepEqual(calls.find(x => x[0] === 'save'), ['save', { name: 'N', subject: 'S', body: 'B' }, '']); assert.equal(st.templates.form, null);
  c.click(el('edit', { id: T1.id })); assert.equal(st.templates.form.name, T1.name);
  await c.submit({ ...form, dataset: { id: T1.id } }); assert.equal(calls.filter(x => x[0] === 'save').at(-1)[2], T1.id);
  c.click(el('delete', { id: T1.id })); await new Promise(r => setImmediate(r)); assert.deepEqual(calls.filter(x => x[0] === 'remove'), [['remove', T1.id]]);
  assert.equal(c.click({ dataset: {} }), false);
});

test('a refusal is said in words and keeps the form', async () => {
  const { st, c } = wire({ save: async () => { throw Object.assign(new Error('x'), { code: 'mail.template_limit' }); } }); await c.load();
  st.templates.form = { id: '', name: 'n', subject: '', body: 'b' };
  await c.submit({ dataset: { id: '' }, querySelector: () => ({ value: 'x' }) });
  assert.equal(st.templates.error, 'template_limit'); assert.ok(st.templates.form);
  assert.ok(templatesPageHtml(makeH(), st.templates).includes('limit of templates'));
});

test('the source: the three routes', async () => {
  const seen = [];
  const client = createClient({ transport: async (path, o) => { seen.push([path, o && o.method]); return { templates: [] }; } });
  const src = createSource({ demo: false, client });
  await src.templates.list(); await src.templates.save({ name: 'n' }, ''); await src.templates.save({ name: 'n' }, 'tp_1'); await src.templates.remove('tp_1');
  assert.deepEqual(seen, [['/v1/mail/templates', undefined], ['/v1/mail/templates', 'POST'], ['/v1/mail/templates/tp_1', 'PUT'], ['/v1/mail/templates/tp_1', 'DELETE']]);
  assert.equal(createSource({ demo: true }).templates, undefined);
});
