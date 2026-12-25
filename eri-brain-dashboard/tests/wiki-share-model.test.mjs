// SPDX-License-Identifier: MPL-2.0
// The wiki Share sheet, pure part (SPEC 1001.8): sentences, rows, modes, undo. Invented names only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as S from '../js/wiki/share-model.js';

test('sentences map to catalogue keys and join the names', () => {
  assert.deepEqual(S.sentenceOf({ key: 'wiki.share.people', params: { names: ['bob', 'carol'], count: 2 } }),
    { key: 'nwiki.share_people', params: { names: 'bob, carol', count: 2 } });
  assert.equal(S.sentenceOf({ key: 'wiki.share.only_you', params: {} }).key, 'nwiki.share_only_you');
  assert.equal(S.sentenceOf({ key: 'wiki.share.preview_add', params: { member: 'bob', role: 'write', pages: 3 } }).key, 'nwiki.share_preview_add_write');
  assert.equal(S.sentenceOf({ key: 'wiki.share.preview_add', params: { member: 'bob', role: 'read', pages: 3 } }).key, 'nwiki.share_preview_add_read');
  assert.equal(S.sentenceOf({ key: 'nope', params: {} }).key, '');
});

test('a row says the role in words and where it comes from; only direct ones can be removed', () => {
  assert.deepEqual(S.rowOf({ member: 'bob', role: 'write', via: 'direct' }),
    { member: 'bob', roleKey: 'nwiki.share_role_write', viaKey: '', viaName: '', removable: true });
  const p = S.rowOf({ member: 'carol', role: 'read', via: 'project' });
  assert.equal(p.viaKey, 'nwiki.share_via_project'); assert.equal(p.removable, false);
  assert.equal(S.rowOf({ member: 'dave', role: 'read', via: 'folder', from: 'Home' }).viaName, 'Home');
});

test('mode: nothing outside Files, read-only for a project wiki or a non-owner', () => {
  assert.equal(S.mode(null), 'unavailable');
  assert.equal(S.mode({ store: 'vault' }), 'unavailable');
  assert.equal(S.mode({ store: 'files', managed_by_project: true, can_manage: true }), 'project');
  assert.equal(S.mode({ store: 'files', can_manage: false }), 'readonly');
  assert.equal(S.mode({ store: 'files', can_manage: true }), 'manage');
});

test('member names and the undo steps', () => {
  assert.ok(S.validMember('bob') && S.validMember(' Carol-2 ') && !S.validMember('B ob') && !S.validMember('') && !S.validMember('a'));
  assert.deepEqual(S.inverse('add', 'bob', 'read', undefined), { action: 'remove', member: 'bob' });
  assert.deepEqual(S.inverse('add', 'bob', 'write', 'read'), { action: 'add', member: 'bob', role: 'read' });
  assert.deepEqual(S.inverse('remove', 'bob', 'read', 'write'), { action: 'add', member: 'bob', role: 'write' });
  assert.equal(S.UNDO_MS, 30000);
});

test('every key the sheet uses exists in both languages', () => {
  const keys = new Set(['nwiki.share', 'nwiki.share_title', 'nwiki.share_only_you', 'nwiki.share_people', 'nwiki.share_project', 'nwiki.share_vault',
    'nwiki.share_managed', 'nwiki.share_role_read', 'nwiki.share_role_write', 'nwiki.share_via_project', 'nwiki.share_via_folder', 'nwiki.share_via_space',
    'nwiki.share_member_label', 'nwiki.share_role_label', 'nwiki.share_next', 'nwiki.share_apply', 'nwiki.share_stop', 'nwiki.share_close',
    'nwiki.share_preview_add_read', 'nwiki.share_preview_add_write', 'nwiki.share_preview_remove', 'nwiki.share_done_read', 'nwiki.share_done_write',
    'nwiki.share_done_remove', 'nwiki.share_undo', 'nwiki.share_undone']);
  for (const c of ['not_owner', 'bad_member', 'not_in_files', 'generic']) keys.add(`nwiki.share_err_${c}`);
  for (const lang of ['en', 'it']) {
    const d = JSON.parse(readFileSync(new URL(`../locales/${lang}.json`, import.meta.url), 'utf8'));
    const get = (k) => k.split('.').reduce((o, p) => (o == null ? o : o[p]), d);
    for (const k of keys) assert.ok(typeof get(k) === 'string' && get(k).length, `${lang}: ${k}`);
  }
  for (const code of ['wiki.share_not_owner', 'wiki.bad_member', 'wiki.not_in_files', 'wiki.share_managed', 'wiki.nope']) assert.ok(keys.has(S.errorKey(code)) || S.errorKey(code) === 'nwiki.err_not_found');
});
