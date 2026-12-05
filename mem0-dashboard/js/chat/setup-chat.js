// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The Settings chat (docs/design/2026-11-17-conversational-setup.md §9.4; SPEC §838): a conversation with the model
 * that configures ERI and is NOT saved. It is a temporary chat (SPEC §713) opened with `setup: true`: the server gives
 * it a closed toolset (the connector catalogue and the secure card), saves nothing, and keeps the card rows in memory.
 *
 * The transcript lives in this DOM only. Nothing here touches storage; "End and clear" closes the socket and empties the
 * log. A key is never typed in the composer: the model asks for a card (the person's masked form), and the card's
 * result reaches the model as a note the SERVER writes (`secret_card_id`), never as text from this page.
 */
import { ChatSocket, assist } from './client.js';
import { newTurnId } from './stream.js';
import { mountSecretCards } from './secret-card-ui.js';

// el(tag, attrs, ...kids): a kid is a string (text), a Node, or an array of them. Passing nodes as the third argument
// used to print "[object HTMLTextAreaElement]" in the composer (first-run smoke test, 2026-12-05).
function el(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k === 'class') n.className = v; else if (k.startsWith('on')) n.addEventListener(k.slice(2), v); else n.setAttribute(k, v === true ? '' : String(v));
  }
  const add = k => {
    if (Array.isArray(k)) { k.forEach(add); return; }
    if (k == null || k === false || k === '') return;
    if (typeof k === 'string' || typeof k === 'number') n.append(String(k)); else n.append(k);
  };
  kids.forEach(add);
  return n;
}

/** The hello of the Settings chat: temporary, closed toolset, the secure card only. */
export const SETUP_HELLO = Object.freeze({ ephemeral: true, setup: true, cards: ['secret'] });

/** Mount into `box`. `deps`: `{t}`. Returns `{close}`. */
export function mountSetupChat(box, deps) {
  const t = deps.t;
  box.replaceChildren();
  const notice = el('p', { class: 'setup-chat-notice', role: 'note' }, t('tab.chat.setup.not_saved'));
  const log = el('div', { class: 'setup-chat-log', role: 'log', 'aria-live': 'polite' });
  const input = el('textarea', { class: 'setup-chat-input', rows: '2', 'aria-label': t('tab.chat.setup.placeholder'), placeholder: t('tab.chat.setup.placeholder'), autocomplete: 'off' });
  const send = el('button', { type: 'button', class: 'btn btn--primary' }, t('tab.chat.setup.send'));
  const end = el('button', { type: 'button', class: 'btn' }, t('tab.chat.setup.end'));
  // Level 2 (design §19.1): the person loads the file their own helper wrote; the model never reads the host
  const pick = el('input', { type: 'file', accept: '.json,application/json', hidden: true });
  const load = el('button', { type: 'button', class: 'btn' }, t('tab.chat.setup.discovery'));
  const warn = el('p', { class: 'setup-chat-warn' }, t('tab.chat.setup.no_keys'));
  const hostBox = el('div', { class: 'setup-host', role: 'region', 'aria-label': t('tab.chat.setup.host_title') });
  box.append(notice, log, hostBox, warn, el('div', { class: 'setup-chat-composer' }, input, send, load, pick, end));

  let socket = null, ready = false, ephemeral = false, bubble = null, busy = false, turnId = '';
  const say = (who, text) => { const b = el('div', { class: `setup-chat-msg setup-chat-msg--${who}` }, text); log.append(b); log.scrollTop = log.scrollHeight; return b; };
  const setBusy = v => { busy = v; send.disabled = v; };

  function onMessage(msg) {
    if (!msg || typeof msg !== 'object') return;
    if (msg.type === 'text_delta') { if (!bubble) bubble = say('assistant', ''); bubble.textContent += String(msg.delta ?? ''); log.scrollTop = log.scrollHeight; }
    else if (msg.type === 'text_done' && typeof msg.text === 'string' && msg.text) { if (!bubble) bubble = say('assistant', ''); bubble.textContent = msg.text; }
    else if (msg.type === 'done') {
      bubble = null; setBusy(false);
      refreshHost();
      const c = msg.secret_card;
      if (c && c.id && c.nonce) {
        const slot = el('div', { class: 'secret-card-slot', 'data-secret-card': c.id, 'data-nonce': c.nonce });
        log.append(slot);
        mountSecretCards(log, { assist, t, report: id => followUp(id) });
      }
    } else if (msg.type === 'error') { bubble = null; setBusy(false); say('error', t('tab.chat.setup.error')); }
  }

  // Level 3 (design §19.2): typed proposals of the model, shown with the EXACT change; the administrator approves, then applies
  // the change set on the host with a command they type. Nothing here executes anything.
  async function refreshHost() {
    let v;
    try { v = await assist('/v1/setup/host-changes', { space: false }); } catch { hostBox.replaceChildren(); return; }
    hostBox.replaceChildren();
    const open = (v.proposals || []).filter(p => p.state === 'proposed' || p.state === 'approved' || p.state === 'exported');
    if (!v.enabled || !open.length) return;
    hostBox.append(el('p', { class: 'setup-host-banner', role: 'alert' }, t('tab.chat.setup.host_banner')));
    for (const p of open) {
      const card = el('div', { class: 'secret-card setup-host-card' });
      card.append(el('strong', {}, t('tab.chat.setup.host_kind', { kind: p.kind })));
      card.append(el('pre', { class: 'setup-host-diff' }, [...(p.preview.added || []), ...(p.preview.commands || []).map(c => `$ ${c}`)].join('\n') || '—'));
      card.append(el('small', {}, `${p.preview.file || ''} · ${p.preview.risk || ''} · ${t('tab.chat.setup.host_rollback')} ${p.preview.rollback || ''}`));
      const row = el('div', { class: 'secret-card-actions' });
      if (p.state === 'proposed') {
        const yes = el('button', { type: 'button', class: 'btn btn--primary' }, t('tab.chat.setup.host_approve'));
        const no = el('button', { type: 'button', class: 'btn' }, t('tab.chat.setup.host_reject'));
        yes.addEventListener('click', async () => { try { await assist(`/v1/setup/host-changes/${p.id}/approve`, { body: {}, space: false }); } catch { /* shown again */ } refreshHost(); });
        no.addEventListener('click', async () => { try { await assist(`/v1/setup/host-changes/${p.id}/reject`, { body: {}, space: false }); } catch { /* shown again */ } refreshHost(); });
        row.append(yes, no);
      } else row.append(el('span', {}, t(p.state === 'approved' ? 'tab.chat.setup.host_approved' : 'tab.chat.setup.host_exported')));
      card.append(row);
      hostBox.append(card);
    }
    if (open.some(p => p.state === 'approved')) {
      const dl = el('button', { type: 'button', class: 'btn btn--primary' }, t('tab.chat.setup.host_download'));
      dl.addEventListener('click', async () => {
        try {
          const cs = await assist('/v1/setup/host-changes/changeset', { space: false });
          const a = el('a', { href: URL.createObjectURL(new Blob([JSON.stringify(cs, null, 1)], { type: 'application/json' })), download: 'eri-changes.json' });
          a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 4000);
          say('system', t('tab.chat.setup.host_apply_hint'));
        } catch { say('error', t('tab.chat.setup.error')); }
        refreshHost();
      });
      hostBox.append(dl);
    }
  }

  async function open() {
    if (socket && ready) return;
    socket = new ChatSocket({ onMessage, onState: () => {}, lang: document.documentElement.lang || 'en', hello: SETUP_HELLO });
    const r = await socket.connect();
    // SPEC §713.1: a client sends NOTHING before it has read `ephemeral: true`: a server that does not know the flag would save the chat
    ephemeral = r && r.ephemeral === true;
    ready = true;
    if (!ephemeral) { socket.close(); socket = null; ready = false; throw new Error('not_ephemeral'); }
    if (!(r.features || []).includes('secret_card')) say('system', t('tab.chat.setup.cards_off'));
  }

  async function turn(text, extra = {}) {
    try { await open(); } catch { say('error', t('tab.chat.setup.unavailable')); return; }
    turnId = newTurnId(); setBusy(true);
    if (!socket.send({ type: 'text', turn_id: turnId, text, ...extra })) { setBusy(false); say('error', t('tab.chat.setup.error')); }
  }

  function followUp(id) {
    const go = n => (busy && n < 20 ? setTimeout(() => go(n + 1), 500) : turn('', { secret_card_id: id }));
    go(0);
  }

  function submit() {
    const text = input.value.trim();
    if (!text || busy) return;
    input.value = '';
    say('user', text);
    turn(text);
  }

  async function sendDiscovery(file, confirmCloud) {
    let doc;
    try { doc = JSON.parse(await file.text()); } catch { say('error', t('tab.chat.setup.discovery_bad')); return; }
    try {
      const m = await assist('/v1/setup/discovery', { body: { file: doc, confirm_cloud: confirmCloud }, space: false });
      say('system', t('tab.chat.setup.discovery_ok', { containers: m.containers, folders: m.folders, found: m.candidates }));
    } catch (e) {
      // 409: the chat model is not on this network; loading would send the NAMES to it: the person decides (text from the server, plain)
      if (e && e.status === 409 && !confirmCloud && globalThis.confirm(`${t('tab.chat.setup.discovery_cloud')}\n\n${e.message || ''}`)) return sendDiscovery(file, true);
      say('error', t('tab.chat.setup.discovery_bad'));
    }
  }
  load.addEventListener('click', () => pick.click());
  pick.addEventListener('change', () => { const f = pick.files && pick.files[0]; pick.value = ''; if (f) sendDiscovery(f, false); });

  send.addEventListener('click', submit);
  input.addEventListener('keydown', ev => { if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); submit(); } });
  function close() { try { socket?.close(); } catch { /* closed */ } socket = null; ready = false; log.replaceChildren(); input.value = ''; setBusy(false); }
  end.addEventListener('click', close);
  return { close };
}
