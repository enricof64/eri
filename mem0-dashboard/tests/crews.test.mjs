// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §854: the Crew section. The model (normalising, the request body, the problems the form can see, the run rows),
// the menu entry that appears only while the server has crews on, the nginx location, and the strings in both languages.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import * as M from '../js/tabs/crews-model.js';
import * as SM from '../js/shell-model.js';

const draft = (o = {}) => ({ name: 'Coding', description: '', autonomy: 'full_auto', max_parallel: 2, project_id: null,
  lead: M.normalizeSlot({ agent: 'ag_lead' }, true),
  slots: [M.normalizeSlot({ id: 'planner', kind: 'chat', agent: 'ag_p' }),
    M.normalizeSlot({ id: 'writer', kind: 'coding', consent: 'classic', human_gate: true, escalate: true })],
  flow: { type: 'review_loop', steps: ['planner', 'writer'], max_rounds: 2 }, ...o });

test('toBody: overrides only where they mean something, the lead is a plain chat slot', () => {
  const b = M.toBody(draft());
  assert.equal(b.autonomy, 'full_auto');
  assert.deepEqual(b.slots[1], { id: 'writer', kind: 'coding', role: '', consent: 'classic', human_gate: true, escalate: true });
  assert.deepEqual(b.slots[0], { id: 'planner', kind: 'chat', role: '', agent: 'ag_p' });     // no level on a chat member
  assert.equal(b.lead.id, 'lead'); assert.equal(b.lead.agent, 'ag_lead');
  assert.deepEqual(b.flow, { type: 'review_loop', steps: ['planner', 'writer'], max_rounds: 2 });
  const r = M.toBody(draft({ slots: [M.normalizeSlot({ id: 'm', kind: 'remote', machine: 'm_1', opt_in: true })], flow: { type: 'pipeline', steps: ['m', 'gone'] } }));
  assert.deepEqual(r.slots[0], { id: 'm', kind: 'remote', role: '', machine: 'm_1', opt_in: true });
  assert.deepEqual(r.flow.steps, ['m']);                                                      // a step of a removed member leaves
});

test('gated: classic implies the gate, human_gate is the explicit flag for higher levels, a chat member only by classic', () => {
  const d = { autonomy: 'full_auto' };
  assert.equal(M.gated(d, { kind: 'coding' }), false);
  assert.equal(M.gated(d, { kind: 'coding', consent: 'classic' }), true);
  assert.equal(M.gated(d, { kind: 'remote', human_gate: true }), true);
  assert.equal(M.gated({ autonomy: 'classic' }, { kind: 'coding' }), true);
  assert.equal(M.gated(d, { kind: 'chat' }), false);
  assert.equal(M.gated(d, { kind: 'chat', consent: 'classic' }), true);
  assert.equal(M.toBody({ ...d, name: 'x', description: '', max_parallel: 2, lead: M.normalizeSlot({ agent: 'a' }, true),
    slots: [M.normalizeSlot({ id: 'r', kind: 'chat', agent: 'a', consent: 'classic' })], flow: { type: 'pipeline', steps: ['r'] } }).slots[0].consent, 'classic');
});

test('problems: what the form can see before asking the server', () => {
  assert.deepEqual(M.problems(draft()), []);
  assert.deepEqual(M.problems(draft({ name: ' ', slots: [], flow: { type: 'pipeline', steps: [] } })).sort(), ['flow_steps', 'name', 'no_members']);
  assert.ok(M.problems(draft({ lead: M.normalizeSlot({}, true) })).includes('lead_agent'));
  assert.ok(M.problems(draft({ slots: [M.normalizeSlot({ id: 'a', kind: 'chat' })] })).includes('member_agent'));
  assert.ok(M.problems(draft({ slots: [M.normalizeSlot({ id: 'a', kind: 'remote', machine: 'm_1' })], flow: { type: 'pipeline', steps: ['a'] } })).includes('remote'));
  assert.ok(M.problems(draft({ flow: { type: 'review_loop', steps: ['planner'], max_rounds: 2 } })).includes('loop_steps'));
});

test('slots: new ids, removal leaves the flow, junk is tamed', () => {
  assert.equal(M.newSlot([{ id: 'member1' }, { id: 'member2' }]).id, 'member3');
  const d = M.removeSlot(draft(), 'planner');
  assert.deepEqual(d.slots.map(s => s.id), ['writer']); assert.deepEqual(d.flow.steps, ['writer']);
  const c = M.normalizeCrew({ id: 'cr_1', name: 5, autonomy: 'yolo', slots: [null, { id: 'a', kind: 'moon', consent: 'x' }], flow: { type: 'zig' } });
  assert.equal(c.autonomy, 'classic'); assert.equal(c.slots[1].kind, 'chat'); assert.equal(c.slots[1].consent === '', true); assert.equal(c.flow.type, 'pipeline');
  assert.equal(M.mayNeedConfirm(draft()), false);        // the coding member overrides to classic: nothing automatic
  assert.equal(M.mayNeedConfirm(draft({ slots: [M.normalizeSlot({ id: 'w', kind: 'coding' })] })), true);
  assert.equal(M.mayNeedConfirm(draft({ autonomy: 'classic', slots: [M.normalizeSlot({ id: 'w', kind: 'coding' })] })), false);
  assert.equal(M.mayNeedConfirm(draft({ autonomy: 'full_auto', slots: [M.normalizeSlot({ id: 'p', kind: 'chat', agent: 'x' })] })), false);
});

test('run view: rows in crew order with the lead last, the gate, the direct messages, the end', () => {
  const crew = M.normalizeCrew({ slots: [{ id: 'planner' }, { id: 'writer' }] });
  const v = { job: { status: 'running' }, gate_open: true,
    progress: { slots: { planner: { state: 'done', steps: 2, text: 'plan' }, writer: { state: 'awaiting_human', text: 'diff' } },
      gate: { slot: 'writer', output: 'diff' }, direct: [{ slot: 'planner', text: 'hi', reply: 'yo' }, null] } };
  const rows = M.runRows(crew, v);
  assert.deepEqual(rows.map(r => [r.id, r.state]), [['planner', 'done'], ['writer', 'awaiting_human'], ['lead', 'waiting']]);
  assert.equal(M.gateOf(v).slot, 'writer'); assert.equal(M.gateOf({ ...v, gate_open: false }), null);
  assert.equal(M.directOf(v).length, 1);
  assert.equal(M.finished(v), false); assert.equal(M.finished({ job: { status: 'done' } }), true);
  assert.equal(M.isOff({ status: 404 }), true); assert.equal(M.isOff({ status: 500 }), false);
});

test('the menu lists Crew only while the server has it on, right after the chat', () => {
  const ids = g => g.flatMap(x => x.items.map(i => i.id));
  assert.equal(ids(SM.navGroups(false, false)).includes('crews'), false);               // off = today's shell
  const on = ids(SM.navGroups(false, false, true));
  assert.equal(on[on.indexOf('chat') + 1], 'crews');
  assert.equal(SM.sheetItems(false, false, true).some(x => x.id === 'crews'), true);
  assert.equal(SM.sheetItems(false, false).some(x => x.id === 'crews'), false);
  assert.equal(SM.tabDef('crews').id, 'crews');
});

test('nginx: the crews routes pass, lookalikes do not; the strings exist in both languages', () => {
  const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
  const m = conf.match(/location ~ "\^\/assist\/v1\/\((crews\|[^"]*)\)\$" \{/);
  assert.ok(m, 'the crews location is missing');
  const re = new RegExp('^/assist/v1/(' + m[1] + ')$');
  for (const ok of ['crews', 'crews/templates', 'crews/modes', 'crews/cr_0123456789ab', 'crews/cr_0123456789ab/runs', 'crews/cr_0123456789ab/confirm-auto',
    'crews/runs/0123456789ab', 'crews/runs/0123456789ab/gate']) assert.ok(re.test('/assist/v1/' + ok), ok);
  for (const no of ['crews/', 'crews/x', 'crews/cr_0123456789ab/delete', 'crews/runs/0123456789ab/gate/x', 'crews/runs/zz', 'crewsx', 'crews/../approvals']) assert.ok(!re.test('/assist/v1/' + no), no);
  for (const lang of ['en', 'it']) {
    const j = JSON.parse(readFileSync(new URL(`../locales/${lang}.json`, import.meta.url), 'utf8'));
    assert.equal(j.crews.name, 'Crew'); assert.equal(j.nav.tab.crews, 'Crew');
    for (const k of ['from_hub', 'gallery_title', 'gallery_hint', 'pick_note', 'use_template', 'empty_hint', 'report', 'gate_short', 'loop_rounds', 'tpl_summary', 'intro', 'new', 'run', 'approve', 'reject', 'escalate', 'message_member', 'confirm_needed']) assert.ok(j.tab.crews[k], `${lang} ${k}`);
    for (const k of ['eri', 'validated', 'community']) assert.ok(j.tab.crews.src[k], `${lang} src ${k}`);
    for (const k of M.KINDS) assert.ok(j.tab.crews.where[k], `${lang} where ${k}`);
    for (const l of M.LEVELS) assert.ok(j.tab.crews.level[l], `${lang} level ${l}`);
    for (const s of Object.keys(M.STATE_TONE)) assert.ok(j.tab.crews.state[s], `${lang} state ${s}`);
  }
});

test('the Crew section source: every ${...Html} it interpolates is defined (a missing one threw silently on click)', () => {
  const src = readFileSync(new URL('../js/tabs/crews.js', import.meta.url), 'utf8');
  const used = new Set([...src.matchAll(/\$\{(\w+Html)\}/g)].map(m => m[1]));
  for (const name of used) assert.match(src, new RegExp(`(const|let) ${name}\\b`), `${name} is used but never defined`);
});

test('two buttons: New crew starts an empty crew, Choose from template opens the Hub gallery with a source badge', () => {
  const src = readFileSync(new URL('../js/tabs/crews.js', import.meta.url), 'utf8');
  assert.equal((src.match(/data-crew-new=""/g) || []).length, 1, 'one New crew button, shared by the list and its empty state');
  assert.equal((src.match(/data-crew-gallery=""/g) || []).length, 1);
  assert.doesNotMatch(src, /from_template|crew-empty/);
  assert.match(src, /call\('\/templates'\)/);                                    // the gallery asks the server, which reads the Hub
  assert.match(src, /data-crew-template="\$\{escHtml\(tp\.id\)\}"/); assert.match(src, /tab\.crews\.src\./);
  const css = readFileSync(new URL('../css/crews.css', import.meta.url), 'utf8');
  assert.doesNotMatch(css, /#[0-9a-fA-F]{3,6}\b|rgba?\(/, 'only the dashboard tokens');
  assert.ok(readFileSync(new URL('../index.html', import.meta.url), 'utf8').includes('css/crews.css'));
});
