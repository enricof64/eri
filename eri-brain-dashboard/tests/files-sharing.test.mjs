// SPDX-License-Identifier: MPL-2.0
// Sharing with people in ERI Files: the pure model, and the "Shared" section mounted on a stub page.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as L from '../js/files/sharing-model.js';
import * as M from '../js/files/model.js';
import { installDomStub } from './_instance-dom.mjs';
installDomStub();
const toastEl = { classList: { add() {}, remove() {} }, textContent: '' };
globalThis.document.getElementById = id => (id === 'toast' ? toastEl : null);
test.after(() => clearTimeout(toastEl._t));

const NOW = 1_800_000_000;

test('the section exists and the routes go through the authenticated prefix', () => {
  assert.ok(M.SECTIONS.includes('shared'));
  assert.deepEqual(M.sectionsFor(false), M.SECTIONS);
  for (const u of [L.SHARED_URL, L.OFFERS_URL, L.DEVICES_URL]) assert.ok(u.startsWith('/files-api/v1/files/'), u);
  assert.equal(L.membersUrl('nova', ''), '/files-api/v1/files/nova/members');
  assert.equal(L.membersUrl('nova', 'u 1'), '/files-api/v1/files/nova/items/u%201/members');
  assert.equal(L.memberUrl('nova', 'u1', 'luna'), '/files-api/v1/files/nova/items/u1/members/luna');
  assert.equal(L.offerCreateUrl('nova'), '/files-api/v1/files/nova/invitations');
  assert.equal(L.offerUrl(7, 'accept'), '/files-api/v1/files/invitations/7/accept');
  assert.equal(L.offerUrl(7), '/files-api/v1/files/invitations/7');
  assert.equal(L.deviceUrl(3), '/files-api/v1/files/devices/3');
});

test('roles: a folder can have an admin, a space or a single file cannot', () => {
  assert.deepEqual(L.rolesFor('folder'), ['read', 'write', 'admin']);
  assert.deepEqual(L.rolesFor('space'), ['read', 'write']);
  assert.deepEqual(L.rolesFor('file'), ['read', 'write']);
});

test('a person name is what the server accepts; yourself and `all` are refused before sending', () => {
  assert.equal(L.cleanMember(' Luna '), 'luna');
  assert.equal(L.cleanMember('family'), 'family');
  assert.equal(L.cleanMember('personal:luna'), 'personal:luna');
  for (const bad of ['', '   ', 'all', 'a b', 'luna/../x', 'x'.repeat(129), null]) assert.equal(L.cleanMember(bad), null, String(bad));
  assert.deepEqual(L.checkShare('Luna', 'write', 'folder', 'nova'), { member: 'luna', role: 'write' });
  assert.equal(L.checkShare('nova', 'read', 'folder', 'nova').error, 'self');
  assert.equal(L.checkShare('', 'read', 'folder').error, 'person');
  assert.equal(L.checkShare('luna', 'admin', 'space').error, 'role');
  assert.equal(L.checkShare('luna', 'admin', 'file').error, 'role');
  assert.deepEqual(L.offerBody('luna', 'read', ''), { member: 'luna', role: 'read' });
  assert.deepEqual(L.offerBody('luna', 'read', 'u1'), { member: 'luna', role: 'read', item: 'u1' });
});

test('the shared answer is read defensively', () => {
  const r = L.readShared({ with_me: [{ kind: 'folder', space: 'nova', item: 'u1', name: 'Taxes', role: 'write', owner: 'nova' }, { space: '' }, null],
    by_me: [{ kind: 'space', space: 'luna', item: null, name: 'luna', members: [{ member: 'nova', role: 'read' }, {}] }] });
  assert.equal(r.withMe.length, 1);
  assert.equal(r.withMe[0].name, 'Taxes');
  assert.deepEqual(r.byMe[0].members, [{ member: 'nova', role: 'read' }]);
  assert.equal(r.byMe[0].item, '');
  assert.deepEqual(L.readShared(null), { withMe: [], byMe: [] });
  assert.deepEqual(L.openTarget(r.withMe[0]), { space: 'nova', start: { id: 'u1', name: 'Taxes' } });
  assert.equal(L.openTarget({ space: 'nova', item: '', name: 'nova' }).start, null);
});

test('offers: only pending, unexpired ones are in the inbox; only a pending one can be withdrawn', () => {
  const o = (id, status, expires) => ({ id, kind: 'folder', space: 'nova', item: 'u1', name: 'Taxes', role: 'read', status, from: 'nova', expires, created: NOW - 10 });
  const r = L.readOffers({ received: [o(1, 'pending', NOW + 5), o(2, 'pending', NOW - 5), o(3, 'expired', NOW - 5), { id: 'x' }], sent: [o(4, 'accepted', NOW + 5), o(5, 'pending', NOW + 5)] }, NOW);
  assert.deepEqual(r.received.map(x => x.id), [1]);
  assert.deepEqual(r.sent.map(x => x.id), [4, 5]);
  assert.equal(L.canWithdraw(r.sent[0]), false);
  assert.equal(L.canWithdraw(r.sent[1]), true);
});

test('members: direct rows and inherited ones, from a folder or from the space', () => {
  const m = L.readMembers({ owner: 'nova', members: [{ member: 'luna', role: 'read', granted_by: 'nova' }], inherited: [{ member: 'kai', role: 'write', from: { id: 'u0', name: 'Home' } }, { member: 'ada', role: 'read', from: 'space' }] });
  assert.deepEqual(m.direct, [{ member: 'luna', role: 'read', by: 'nova' }]);
  assert.equal(m.inherited[0].from, 'Home');
  assert.equal(m.inherited[0].fromSpace, false);
  assert.equal(m.inherited[1].fromSpace, true);
  assert.deepEqual(L.readMembers(undefined), { owner: '', direct: [], inherited: [] });
});

test('devices: state, scopes for a new one, the body, the name rules', () => {
  const d = L.readDevices({ devices: [
    { id: 1, name: 'Laptop', scope: 'nova', owner: 'nova', readonly: false, created: NOW - 9, last_used: NOW - 3, expires: NOW + 9, revoked: false },
    { id: 2, name: 'Old', scope: 'nova', expires: NOW - 1, revoked: false },
    { id: 3, name: 'Gone', scope: 'nova', expires: NOW + 9, revoked: true }, { id: 'x' }] }, NOW);
  assert.deepEqual(d.map(x => x.state), ['active', 'expired', 'revoked']);
  assert.deepEqual(L.deviceScopes([{ name: 'a', scope: 'nova', manage: true }, { name: 'b', scope: 'nova', manage: true }, { name: 'c', scope: 'luna', manage: false }, { name: 'd', manage: true }]), ['nova']);
  assert.deepEqual(L.deviceBody(' Phone ', 'nova', true), { name: 'Phone', scope: 'nova', readonly: true });
  assert.equal(L.deviceNameOk('Phone'), true);
  for (const bad of ['', '  ', 'x'.repeat(81), 'a\u0000b']) assert.equal(L.deviceNameOk(bad), false);
});

test('errors map to a message key, never to the server text', () => {
  assert.equal(L.errorKey(0, ''), 'tab.files.sh_err_network');
  assert.equal(L.errorKey(409, 'already_offered'), 'tab.files.sh_err_already');
  assert.equal(L.errorKey(403, ''), 'tab.files.sh_err_forbidden');
  assert.equal(L.errorKey(404, ''), 'tab.files.sh_err_not_found');
  assert.equal(L.errorKey(400, ''), 'tab.files.sh_err_bad');
  assert.equal(L.errorKey(401, ''), 'tab.files.denied');
  assert.equal(L.errorKey(500, ''), 'tab.files.sh_err_unknown');
});

// ---- the section on a stub page ------------------------------------------------------------------------------------------

function stubHost() {
  const els = {};
  const el = () => ({ html: '', hidden: false, textContent: '', set innerHTML(v) { this.html = v; }, get innerHTML() { return this.html; } });
  const h = { handlers: {}, set innerHTML(_v) {}, querySelector(sel) { const k = sel.replace(/^#/, ''); return (els[k] ||= el()); }, addEventListener(type, fn) { this.handlers[type] = fn; }, els };
  return h;
}
const tick = () => new Promise(r => setTimeout(r, 5));
const click = (h, dataset) => h.handlers.click({ target: { closest: sel => (sel === 'button[data-act]' ? { dataset, disabled: false } : null) } });

test('the section draws escaped names, answers an offer, and treats "folders off" as a state, not an error', async () => {
  const { mountSharing } = await import('../js/files/sharing.js');
  const calls = [];
  globalThis.fetch = async (url, opts = {}) => {
    calls.push([url, opts.method || 'GET']);
    if (url === L.SHARED_URL) return { ok: false, status: 404, json: async () => null };
    if (url === L.OFFERS_URL) return { ok: true, status: 200, json: async () => ({ received: [{ id: 7, kind: 'folder', space: 'nova', item: 'u1', name: 'Taxes <b>2026</b>', role: 'read', status: 'pending', from: 'nova', expires: Math.floor(Date.now() / 1000) + 3600 }], sent: [] }) };
    if (url === L.DEVICES_URL) return { ok: true, status: 200, json: async () => ({ devices: [{ id: 1, name: 'Laptop', scope: 'nova', owner: 'nova', readonly: true, created: 1, last_used: 0, expires: 0, revoked: false }] }) };
    if (url.endsWith('/accept')) return { ok: true, status: 200, json: async () => ({ id: 7, status: 'accepted' }) };
    return { ok: false, status: 404, json: async () => null };
  };
  const h = stubHost();
  const m = mountSharing(h, { spaces: [{ name: 'nova', scope: 'nova', manage: true }] });
  await tick(); await tick();
  assert.ok(h.els['ef-sh-in'].html.includes('Taxes &lt;b&gt;2026&lt;/b&gt;'), 'a name is content: escaped');
  assert.ok(!h.els['ef-sh-in'].html.includes('<b>2026'));
  assert.ok(h.els['ef-sh-in'].html.includes('data-act="accept"') && h.els['ef-sh-in'].html.includes('data-act="decline"'));
  assert.equal(h.els['ef-sh-err'].hidden, true, 'a 404 on /shared is "folder sharing off", not an error');
  assert.ok(h.els['ef-sh-dev'].html.includes('Laptop'));
  click(h, { act: 'accept', id: '7' });
  await tick();
  assert.ok(calls.some(c => c[0] === '/files-api/v1/files/invitations/7/accept' && c[1] === 'POST'));
  m.destroy();
});
