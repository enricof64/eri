// SPDX-License-Identifier: AGPL-3.0-only
// Tab Note: the pure model (js/tabs/note-model.js) and its wiring (SPEC §214).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as NM from '../js/tabs/note-model.js';

const NOW = new Date(2026, 10, 15, 12, 0);            // Sun 15 Nov 2026, local
const at = (y, m, dd, h = 9) => Math.floor(new Date(y, m, dd, h).getTime() / 1000);   // epoch SECONDS
const N = [
  { id: 1, title: 'Spesa', content: 'Spesa\nlatte e pane', modified: at(2026, 9, 2) },
  { id: 2, title: 'Idee', content: '# Idee\nuna cosa carina', modified: at(2026, 10, 14) },
  { id: 3, title: 'Vecchia', content: 'Vecchia\nnota', modified: at(2026, 9, 28) },
  { id: 4, title: 'Oggi', content: 'Oggi\nappena scritta', modified: at(2026, 10, 15, 8) },
  { id: 5, title: 'Estate', content: 'Estate\nmare', modified: at(2026, 6, 1) },
];

test('sort: most recent first; modified is read as seconds', () => {
  assert.deepEqual(NM.sortNotes(N).map(n => n.id), [4, 2, 3, 1, 5]);
});

test('groups: this week, then one group per month, newest first', () => {
  const g = NM.groupNotes(N, NOW);
  assert.deepEqual(g.map(x => x.key), ['week', '2026-10', '2026-07']);   // JS months are 0-based: Oct = 9 → "2026-10"
  assert.deepEqual(g[0].notes.map(n => n.id), [4, 2]);
  assert.deepEqual(g[1].notes.map(n => n.id), [3, 1]);
  assert.equal(g[1].month, 9);
  assert.equal(g[2].year, 2026);
});

test('groups: the week starts 6 days before today at midnight', () => {
  const edge = [{ id: 1, modified: at(2026, 10, 9, 0) }, { id: 2, modified: at(2026, 10, 8, 23) }];
  const g = NM.groupNotes(edge, NOW);
  assert.deepEqual(g.map(x => [x.key, x.notes.map(n => n.id)]), [['week', [1]], ['2026-11', [2]]]);
});

test('filter: all words, case and accents ignored, title/folder/text', () => {
  assert.deepEqual(NM.filterNotes(N, 'PANE latte').map(n => n.id), [1]);
  assert.deepEqual(NM.filterNotes(N, 'idée').map(n => n.id), [2]);
  assert.equal(NM.filterNotes(N, '').length, N.length);
  assert.equal(NM.filterNotes(N, 'inesistente').length, 0);
  assert.deepEqual(NM.filterNotes([{ id: 9, title: 'x', category: 'Casa/Lavori', content: '' }], 'lavori').length, 1);
});

test('title and snippet', () => {
  assert.equal(NM.noteTitle({ title: '', content: '\n## Ciao mondo\nx' }), 'Ciao mondo');
  assert.equal(NM.noteTitle({ title: '', content: '' }, 'Senza titolo'), 'Senza titolo');
  assert.equal(NM.snippet(N[1]), 'una cosa carina');
  assert.equal(NM.snippet({ title: 'T', content: 'T\n![d](.attachments.1/a.png) **testo**' }), 'testo');
  assert.ok(NM.snippet({ title: '', content: 'x '.repeat(200) }, 20).endsWith('…'));
});

test('images: only the note\'s own attachments become placeholders', () => {
  const md = 'Titolo\n\n![foto](.attachments.42/ab.png)\n\n![x](https://example.com/a.png)\n\n![evil](../../etc/passwd)';
  const r = NM.extractImages(md);
  assert.deepEqual(r.images, [{ alt: 'foto', path: '.attachments.42/ab.png' }]);
  assert.match(r.md, /\{\{NOTE-IMG-0\}\}/);
  assert.match(r.md, /https:\/\/example\.com/);
  assert.match(r.md, /\.\.\/\.\.\/etc\/passwd/);
  assert.equal(NM.attachmentUrl(42, '.attachments.42/a b.png'), '/assist/v1/notes/42/attachment?path=.attachments.42%2Fa%20b.png');
});

test('title: the app\'s rule (NoteTitles.kt)', () => {
  assert.equal(NM.titleFromContent('\n## **Spesa** di/oggi\nlatte'), 'Spesa di-oggi');
  assert.equal(NM.titleFromContent('- [ ] chiamare'), 'chiamare');
  assert.equal(NM.titleFromContent('   \n'), '');
  assert.equal(NM.titleFromContent('x'.repeat(150)), 'x'.repeat(100) + '…');
});

test('write bodies: text + title like the app, never `modified`; update carries the etag', () => {
  assert.deepEqual(NM.createBody('# Ciao\ncorpo'), { content: '# Ciao\ncorpo', title: 'Ciao' });
  assert.deepEqual(NM.updateBody('Ciao', 'abc'), { content: 'Ciao', title: 'Ciao', etag: 'abc' });
  assert.ok(!('modified' in NM.updateBody('x', 'e')));
});

test('412: adopt when the server has my text, retry when only metadata changed, else keep both', () => {
  assert.equal(NM.resolveConflict('uguale\n', 'vecchio', { content: 'uguale' }).action, 'adopt');
  assert.equal(NM.resolveConflict('nuovo', 'base', { content: 'base ' }).action, 'retry');
  const copy = NM.resolveConflict('mio', 'base', { content: 'suo' });
  assert.equal(copy.action, 'copy');
  assert.equal(copy.note.content, 'suo');
  assert.equal(NM.conflictCopy('# Spesa\nlatte', '(conflitto 15 nov)'), '# Spesa (conflitto 15 nov)\nlatte');
  assert.equal(NM.conflictCopy('\n\nCiao', '(c)'), '\n\nCiao (c)');
});

test('edit rights and status', () => {
  assert.equal(NM.canEdit({ readonly: true }), false);
  assert.equal(NM.canEdit({ readonly: false }), true);
  assert.equal(NM.statusReason({ configured: true }), '');
  assert.equal(NM.statusReason({ configured: false, reason: 'shared_account' }), 'shared_account');
  assert.equal(NM.statusReason({ configured: false, reason: 'not_linked' }), 'not_linked');
});

test('wiring: the Oggi «nota» opens the Note tab, never the wiki', () => {
  const oggi = readFileSync(new URL('../js/tabs/oggi.js', import.meta.url), 'utf8');
  assert.doesNotMatch(oggi, /qa-note'\)\s*return showTab\('wiki'\)/);
  assert.match(oggi, /act === 'qa-note'[\s\S]{0,200}showTab\('note'\)/);
});
