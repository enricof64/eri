// SPDX-License-Identifier: MPL-2.0
// ERI Mail new web client: «file this attachment into ERI Files» (reading pane) and «search inside attachments» (settings).
// The builders on the real catalogs, the model, the controller with a fake source and a fake host. Invented names only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_mail-app-h.mjs';
import { filingHtml, filingSlotHtml, createFiling } from '../js/mail-app/filing-ui.js';
import { attachmentsPageHtml } from '../js/mail-app/settings.js';
import { readingHtml } from '../js/mail-app/reading.js';
import { actionsFor, attFacts, confLevel, normProposal, pickerFolders, reasonKind } from '../js/mail/filing-model.js';
import { createClient } from '../js/mail/client.js';
import { createSource } from '../js/mail-app/source.js';
import { SETTINGS, parseRoute } from '../js/mail-app/router.js';

const EVIL = '<img src=x onerror=alert(1)>"';
const raw = (over = {}) => ({ id: 'p1', state: 'proposed', nonce: 'n1', attachment: { id: 'p0', name: 'policy.pdf', size: 48211 }, sensitive: 'none', classifier: 'ok',
  suggestions: [{ uid: 'f1', space: 'Home', path: ['Housing', 'Home insurance'], confidence: 0.9, reason: 'rule' }, { uid: 'f2', space: 'Home', path: ['Housing'], confidence: 0.4, reason: 'insurance policy' }], saved: null, ...over });

test('the model keeps only what the panel draws, clamps numbers and never trusts a state', () => {
  const p = normProposal(raw({ state: 'hacked', sensitive: 'weird', suggestions: [...raw().suggestions, { uid: '', space: 'x' }, { uid: 'f3', confidence: 7 }, { uid: 'f4' }] }));
  assert.equal(p.state, 'proposed'); assert.equal(p.sensitive, 'none'); assert.equal(p.suggestions.length, 3);
  assert.deepEqual(p.suggestions.map(s => s.uid), ['f1', 'f2', 'f3']); assert.equal(p.suggestions[2].confidence, 1);
  assert.equal(normProposal(null).attachment.name, '');
  assert.deepEqual([0.9, 0.5, 0.1].map(confLevel), ['high', 'medium', 'low']);
  assert.equal(reasonKind('rule'), 'rule'); assert.equal(reasonKind('a model sentence'), 'text');
  assert.deepEqual(actionsFor(normProposal(raw())), ['approve', 'other', 'dismiss']);
  assert.deepEqual(actionsFor(normProposal(raw({ suggestions: [] }))), ['other', 'dismiss']);
  assert.deepEqual(actionsFor(normProposal(raw({ state: 'saved' }))), ['undo']);
});

test('a sensitive document is offered only the own space or folders marked fine, never a folder switched off', () => {
  const tree = [{ id: 'a', space: 'Mine', path: ['Health'], own: true }, { id: 'b', space: 'Family', path: ['Health'], own: false },
    { id: 'c', space: 'Family', path: ['Papers'], own: false, hint: { sensitive_ok: true } }, { id: 'd', space: 'Mine', path: ['Old'], own: true, hint: { off: true } }];
  assert.deepEqual(pickerFolders(tree, 'health').map(f => f.uid), ['c', 'a'].sort((x, y) => (x === 'c' ? 'Family / Papers' : 'Mine / Health').localeCompare(y === 'c' ? 'Family / Papers' : 'Mine / Health')));
  assert.deepEqual(pickerFolders(tree, 'none').map(f => f.uid).sort(), ['a', 'b', 'c']);
});

test('the panel: nothing is saved by drawing it; the first suggestion is the primary tap, the rest are alternatives', () => {
  for (const lang of ['en', 'it']) {
    const h = makeH(lang);
    const idle = filingHtml(h, { phase: 'idle' });
    assert.ok(idle.includes('data-filing="propose"') && !idle.includes('data-filing="approve"'));
    const done = filingHtml(h, { phase: 'done', items: [normProposal(raw())], busy: new Set(), pick: new Set(), tree: null });
    assert.equal((done.match(/data-filing="approve"/g) || []).length, 2);
    assert.ok(done.includes('ma-btn-primary') && done.includes('Home / Housing / Home insurance') && done.includes('data-folder="f1"'));
    assert.ok(done.includes('data-filing="other"') && done.includes('data-filing="dismiss"'));
    for (const st of ['saved', 'dismissed', 'undone']) filingHtml(h, { phase: 'done', items: [normProposal(raw({ state: st, saved: { space: 'Home', name: 'policy.pdf', folder: 'f1' } }))], busy: new Set() });
    assert.ok(filingHtml(h, { phase: 'done', items: [normProposal(raw({ state: 'saved', saved: { space: 'Home', name: 'policy.pdf', folder: 'f1' } }))], busy: new Set() }).includes('data-filing="undo"'));
    filingHtml(h, { phase: 'loading' }); filingHtml(h, { phase: 'error', error: 'offline' }); filingHtml(h, { phase: 'done', items: [] });
  }
});

test('folder names, file names and reasons are data: escaped, masked when the person hides mail', () => {
  const h = makeH('en');
  const p = normProposal(raw({ attachment: { id: 'p0', name: EVIL, size: 1 }, suggestions: [{ uid: 'f"1', space: EVIL, path: [EVIL], confidence: 0.9, reason: EVIL }] }));
  const html = filingHtml(h, { phase: 'done', items: [p], busy: new Set(), pick: new Set() });
  assert.ok(!html.includes('<img') && !html.includes('onerror=alert') || html.includes('&lt;img'), 'escaped');
  assert.ok(!/<img/.test(html));
  const masked = filingHtml(h, { phase: 'done', items: [normProposal(raw())], busy: new Set() }, { hidden: true });
  assert.ok(!masked.includes('policy.pdf') && masked.includes('••••••'));
});

test('a sensitive proposal says why only some folders are offered, a weak one says the model is missing', () => {
  const h = makeH('en');
  const html = filingHtml(h, { phase: 'done', items: [normProposal(raw({ sensitive: 'health', classifier: 'unavailable' }))], busy: new Set() });
  assert.ok(html.includes('health document') && html.includes('guesses from the folder names'));
});

test('the reading pane leaves a slot only when the server offers filing, the message has files, and mail is not hidden', () => {
  const h = makeH('en');
  const thread = (atts) => ({ id: 't', mailbox: 'box', subject: 's', messages: [{ id: 'm1', mailbox: 'box', date: '2026-12-23T10:00:00Z', text: 'hi', from: { name: 'A', addr: 'a@example.com' }, to: [], attachments: atts }] });
  const ctx = (caps, hidden = false) => ({ explain: null, open: new Set(['m1']), hidden, lang: 'en', now: new Date('2026-12-23T12:00:00Z'), viewMode: {}, remote: { once: new Set(), always: new Set() }, caps, htmlUrl: () => '' });
  const att = [{ id: 'p0', name: 'a.pdf', size: 10 }];
  assert.ok(readingHtml(h, thread(att), ctx({ filing: true })).includes('data-filing-slot="m1"'));
  assert.ok(!readingHtml(h, thread(att), ctx({ filing: false })).includes('data-filing-slot'));
  assert.ok(!readingHtml(h, thread([]), ctx({ filing: true })).includes('data-filing-slot'));
  assert.ok(!readingHtml(h, thread(att), ctx({ filing: true }, true)).includes('data-filing-slot'));
  assert.ok(filingSlotHtml({ id: 'm"1', mailbox: 'b' }).includes('m&quot;1'));
});

// ── the controller, with a fake source and a fake host ──────────────────────────────────────────────────────
function fakeHost() {
  const slot = { dataset: { filingSlot: 'm1', mailbox: 'box' }, innerHTML: '', querySelector: sel => (sel.startsWith('[data-filing-pick') ? { value: 'f2' } : null) };
  let listener;
  const host = { addEventListener: (_t, fn) => { listener = fn; }, querySelector: () => slot, querySelectorAll: () => [slot] };
  const click = (attrs) => listener({ target: { closest: s => (s === '[data-filing-slot]' ? slot : s === '[data-filing]' ? { dataset: attrs } : null) } });
  return { host, slot, click };
}

test('nothing is asked on mount; the tap proposes; ONLY a tap on a folder approves, with the card nonce; undo and dismiss follow', async () => {
  const h = makeH('en');
  const calls = [];
  let state = 'proposed';
  const source = { filing: {
    propose: async (...a) => { calls.push(['propose', ...a]); return { items: [raw({ state })] }; },
    act: async (mb, pid, action, body) => { calls.push(['act', mb, pid, action, body]); state = action === 'approve' ? 'saved' : action === 'undo' ? 'undone' : 'dismissed'; return raw({ state, saved: state === 'saved' ? { space: 'Home', name: 'policy.pdf', folder: body.folder } : null, suggestions: [] }); },
    tree: async () => ({ folders: [{ id: 'f9', space: 'Home', path: ['Other'], own: true }] }),
  } };
  const toasts = [];
  const { host, slot, click } = fakeHost();
  const ctl = createFiling(host, { source, h, toast: t => toasts.push(t), hidden: () => false });
  ctl.mount();
  assert.equal(calls.length, 0, 'drawing never calls the server');
  assert.ok(slot.innerHTML.includes('data-filing="propose"'));
  click({ filing: 'propose' });
  await new Promise(r => setTimeout(r, 5));
  assert.deepEqual(calls[0], ['propose', 'box', 'm1']);
  assert.ok(slot.innerHTML.includes('data-filing="approve"'));
  assert.equal(calls.filter(c => c[0] === 'act').length, 0, 'proposing saved nothing');
  click({ filing: 'approve', pid: 'p1', folder: 'f1' });
  await new Promise(r => setTimeout(r, 5));
  assert.deepEqual(calls[1], ['act', 'box', 'p1', 'approve', { nonce: 'n1', folder: 'f1' }]);
  assert.ok(slot.innerHTML.includes('data-filing="undo"') && toasts.length === 1);
  click({ filing: 'undo', pid: 'p1' });
  await new Promise(r => setTimeout(r, 5));
  assert.equal(calls[2][3], 'undo');
  assert.ok(slot.innerHTML.includes('Removed from the folder'));
  click({ filing: 'other', pid: 'p1' });
  click({ filing: 'approve-picked', pid: 'p1' });
  assert.equal(calls.length, 3, 'a picker for an undone card does not save');
});

test('a failing server shows the error and a second tap retries; a refusal is a toast, not a half state', async () => {
  const h = makeH('en');
  let fail = true;
  const source = { filing: { propose: async () => { if (fail) { const e = new Error('x'); e.status = 502; throw e; } return { items: [raw()] }; },
    act: async () => { const e = new Error('no'); e.status = 403; throw e; } } };
  const toasts = [];
  const { host, slot, click } = fakeHost();
  createFiling(host, { source, h, toast: t => toasts.push(t), hidden: () => false }).mount();
  click({ filing: 'propose' });
  await new Promise(r => setTimeout(r, 5));
  assert.ok(slot.innerHTML.includes('role="alert"'));
  fail = false;
  click({ filing: 'propose' });
  await new Promise(r => setTimeout(r, 5));
  click({ filing: 'approve', pid: 'p1', folder: 'f1' });
  await new Promise(r => setTimeout(r, 5));
  assert.deepEqual(toasts, ['You cannot write to that folder.']);
  assert.ok(slot.innerHTML.includes('data-filing="approve"'), 'still a proposal');
});

// ── settings: attachment text and filing ────────────────────────────────────────────────────────────────────────
test('settings: a new Attachments section routes, renders in en and it, states are codes with counts and the switch follows the operator', () => {
  assert.ok(SETTINGS.includes('attachments') && parseRoute('#/settings/attachments').id === 'attachments');
  const accounts = [{ id: 'box1', label: 'Work', owner_kind: 'person', mode: 'index' }, { id: 'box2', label: 'Live', owner_kind: 'person', mode: 'live' }, { id: 'box3', label: 'Bot', owner_kind: 'agent', mode: 'index' }];
  for (const lang of ['en', 'it']) {
    const h = makeH(lang);
    const off = attachmentsPageHtml(h, { boxes: { box1: { state: 'off', operator: true } }, filing: { supported: false } }, { accounts, hidden: false });
    assert.ok(off.includes('data-att-switch="box1"') && !off.includes('data-att-switch="box2"') && !off.includes('data-att-switch="box3"'));
    const on = attachmentsPageHtml(h, { boxes: { box1: { state: 'waiting', enabled: true, operator: true, gate: true, pending: 3, indexed: 2, skipped: 1, failed: 1, reasons: { too_large: 1, weird: 2 } } },
      filing: { supported: true, rules: [{ id: 'r1', domain: 'insurer.example', ext: 'pdf', count: 2, path: ['Housing'] }], tree: [{ id: 'f1', space: 'Home', path: ['Housing'], own: true, hint: { text: EVIL } }] } }, { accounts, hidden: false });
    assert.ok(on.includes('data-att="run"') && on.includes('data-att="retry"') && on.includes('data-filing-rule-del="r1"') && on.includes('data-hint="f1"'));
    assert.ok(!on.includes('<img') && on.includes('&lt;img'), 'a hint is escaped');
    const blocked = attachmentsPageHtml(h, { boxes: { box1: { state: 'off', operator: false } }, filing: { supported: false } }, { accounts, hidden: false });
    assert.ok(/data-att-switch="box1"[^>]*disabled/.test(blocked));
  }
  const f = attFacts({ state: 'weird', enabled: true, operator: true, gate: true, pending: 1, reasons: { 'a b': 1 } });
  assert.equal(f.state, 'off'); assert.equal(f.reasons[0].code, 'other'); assert.equal(f.canRun, true);
});

test('the transport: the right routes, the nonce in the body, nothing else in the URL', async () => {
  const seen = [];
  const c = createClient({ transport: async (path, opts) => { seen.push([path, opts && opts.method, opts && opts.body]); return {}; } });
  await c.filingPropose('box 1', 'm:1'); await c.filingAct('box 1', 'p1', 'approve', { nonce: 'n', folder: 'f' }); await c.filingAct('box 1', 'p1', 'bogus', { nonce: 'n' });
  await c.attTextSet('box 1', { enabled: true, existing: false }); await c.filingTree(true); await c.filingHint('f/1', { text: 't' });
  assert.deepEqual(seen.map(s => s[0]), ['/v1/mail/mailboxes/box%201/messages/m%3A1/filing', '/v1/mail/mailboxes/box%201/filing/p1/approve', '/v1/mail/mailboxes/box%201/filing/p1/dismiss',
    '/v1/mail/mailboxes/box%201/attachment-text', '/v1/mail/filing/tree?refresh=true', '/v1/mail/filing/hints/f%2F1']);
  assert.deepEqual(seen[1][2], { nonce: 'n', folder: 'f' });
});

test('the demo source answers the whole flow without a server', async () => {
  const s = createSource({ demo: true });
  assert.equal((await s.features()).filing, true);
  const r = await s.filing.propose('demo-gmail', 'm1');
  assert.equal(r.items[0].state, 'proposed');
  assert.equal((await s.filing.act('demo-gmail', 'pdemo1', 'approve', { nonce: 'n1', folder: 'f1' })).state, 'saved');
  assert.equal((await s.attText.set('demo-gmail', true)).enabled, true);
  assert.equal((await s.attText.get('demo-gmail')).state, 'waiting');
});

test('opening a message asks once when the panel is automatic; a message with nothing relevant draws nothing, a failure leaves the manual button', async () => {
  const h = makeH('en');
  for (const [reply, expect] of [[{ items: [raw()] }, 'data-filing="approve"'], [{ items: [], skipped: [{ id: 'p0', reason: 'junk_mail' }] }, ''], [null, 'data-filing="propose"']]) {
    let n = 0;
    const source = { filing: { propose: async () => { n++; if (!reply) throw new Error('down'); return reply; } } };
    const { host, slot } = fakeHost();
    const ctl = createFiling(host, { source, h, toast: () => {}, hidden: () => false, auto: true });
    ctl.mount(); ctl.mount();
    await new Promise(r => setTimeout(r, 5));
    assert.equal(n, 1, 'asked once, not on every redraw');
    if (expect) assert.ok(slot.innerHTML.includes(expect)); else assert.equal(slot.innerHTML, '');
  }
});
