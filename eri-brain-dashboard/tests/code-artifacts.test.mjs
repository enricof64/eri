// SPDX-License-Identifier: MPL-2.0
// SPEC §145: «Manda a ERI Code» on an artifact — the chat's project, the
// first message, the folder of the new-session form, the wiring and the routes.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

import { artifactId, chatBrainProject, codeTaskText, folderFor } from '../js/chat/artifacts.js';

const read = p => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');
// the Chat page lives in js/chat/page/*.js (js/tabs/chat.js is only its entry)
const readPage = () => readdirSync(new URL('../js/chat/page/', import.meta.url)).map(f => read(`../js/chat/page/${f}`)).join('\n');
const P1 = 'pr_01JAAAAAAAAAAAAAAAAAAAAAA1';
const A = 'art_0123456789abcdef';
const it = JSON.parse(read('../locales/it.json'));
const en = JSON.parse(read('../locales/en.json'));
const lookup = (d, k) => k.split('.').reduce((n, p) => (n || {})[p], d);
const t = (k, v = {}) => String(lookup(it, k) ?? k).replace(/\{(\w+)\}/g, (_, x) => v[x] ?? (x === 'assistantName' ? 'ERI' : ''));

test('the chat\'s project: its work fields, else its folder\'s link, else none', () => {
  assert.equal(chatBrainProject({ id: 'c', project: { brain_project_id: P1 } }, []), P1);
  assert.equal(chatBrainProject({ id: 'c', project_id: 'f1' }, [{ id: 'f1', brain_project_id: P1 }]), P1);
  assert.equal(chatBrainProject({ id: 'c', project_id: 'f1' }, [{ id: 'f1' }]), '');     // a plain folder
  assert.equal(chatBrainProject({ id: 'c' }, [{ id: 'f1', brain_project_id: P1 }]), '');
  assert.equal(chatBrainProject(null, []), '');
  assert.equal(chatBrainProject({ project: { brain_project_id: '../x' } }, []), '');
});

test('the first message names the artifact and is left for the person to finish', () => {
  const m = codeTaskText(t, { id: A, title: '  Piano\n login ' });
  assert.equal(m, `Leggi l'artifact «Piano login» (id ${A}) del progetto e `);
  assert.ok(codeTaskText(t, { id: A, title: '' }).includes(`«${A}»`));
  assert.ok(codeTaskText(t, { id: '../x', title: 'T' }).includes('(id )'));
  assert.ok(lookup(en, 'tab.chat.artifacts.to_code_task').includes('{id}'));
  for (const k of ['tab.chat.artifacts.to_code', 'tab.chat.code.artifact_sent', 'tab.chat.code.artifact_pick_project'])
    assert.ok(lookup(it, k) && lookup(en, k), k);
});

test('artifact ids are checked before they reach a request', () => {
  assert.equal(artifactId(A), A);
  for (const bad of ['', null, 'art_', 'ART_12', 'art_12/../x', 'art_xyz']) assert.equal(artifactId(bad), '');
});

test('the folder of the form: a work row by project, else the checkout\'s folder, else the person picks', () => {
  const rows = [{ path: 'app', project_id: P1, git: true }, { path: 'diary', git: true }];
  assert.equal(folderFor(rows, P1, null), 'app');
  assert.equal(folderFor(rows, 'pr_other', { mode: 'worktree', path: 'diary' }), 'diary');
  assert.equal(folderFor(rows, 'pr_other', { mode: 'worktree', path: 'gone' }), null);
  assert.equal(folderFor(rows, 'pr_other', { mode: 'clone', connection_id: 'c' }), null);
  assert.equal(folderFor(rows, '', { mode: 'worktree', path: 'diary' }), null);       // no project: pick
});

test('the panel offers it and the chat opens the new-session form with the artifact', () => {
  const panel = read('../js/chat/artifacts-panel.js');
  assert.match(panel, /btn\('to-code'/);
  assert.match(panel, /case 'to-code':[\s\S]*o\.onSendToCode\(\{ id: c\.id, version: c\.version, title: c\.title \|\| '' \}\)/);
  const chat = readPage();
  assert.match(chat, /canSendToCode: \(\) => codeUi\.access\(\) !== 'forbidden'/);
  assert.match(chat, /codeUi\.startNewFor\(\{ projectId, task, artifact: \{ id: a\.id, title: a\.title \} \}\)/);
  const ui = read('../js/chat/code-ui-new.js');
  assert.match(ui, /export async function startNewFor/);
  assert.match(ui, /\/v1\/code\/projects\/\$\{encodeURIComponent\(projectId\)\}\/checkout/);
  assert.match(ui, /body\.artifact_id = f\.artifact\.id/);
});

test('nginx proxies the project routes it needs, never the runner\'s', () => {
  const conf = read('../nginx.conf');
  const loc = conf.match(/location ~ "\^\/assist\/v1\/\((.*)\)\$" \{/);
  const re = new RegExp('^/assist/v1/(' + loc[1] + ')$');
  for (const ok of [`/assist/v1/code/projects/${P1}/checkout`, `/assist/v1/code/projects/${P1}/artifacts`,
    `/assist/v1/code/projects/${P1}/artifacts/${A}`, `/assist/v1/code/projects/${P1}/folders`]) assert.ok(re.test(ok), ok);
  for (const no of ['/assist/v1/code/internal/artifacts', `/assist/v1/code/projects/${P1}/artifacts/x`,
    `/assist/v1/code/projects/../artifacts`]) assert.ok(!re.test(no), no);
});
