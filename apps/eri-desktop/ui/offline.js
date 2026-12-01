// SPDX-License-Identifier: AGPL-3.0-only
// Offline, read-only copy (SPEC §765). The only things this page can do: read the stored copy and ask the app to try the server again.
// Everything from the copy is put on the page with textContent: no markup of the server's data is ever interpreted.
const invoke = (cmd, args) => window.__TAURI__.core.invoke(cmd, args);
const TEXT = {
  en: { banner: 'Offline, read only.', saved: 'Copy of', retry: 'Try again', local: 'Chat with a model on this computer', convs: 'Conversations', notes: 'Notes', pick: 'Pick an item on the left.',
        none: 'There is no saved copy yet. It is made while the app is online and signed in.', still: 'The server still does not answer.', you: 'You', eri: 'ERI', untitled: 'Untitled', msgs: 'messages' },
  it: { banner: 'Offline, sola lettura.', saved: 'Copia del', retry: 'Riprova', local: 'Chatta con un modello su questo computer', convs: 'Conversazioni', notes: 'Note', pick: 'Scegli una voce a sinistra.',
        none: 'Non c’è ancora una copia salvata. Si crea quando l’app è online e con l’accesso fatto.', still: 'Il server non risponde ancora.', you: 'Tu', eri: 'ERI', untitled: 'Senza titolo', msgs: 'messaggi' },
};
const L = TEXT[(navigator.language || 'en').slice(0, 2)] || TEXT.en;
const $ = (id) => document.getElementById(id);
$('t-banner').textContent = L.banner; $('retry').textContent = L.retry; $('local').textContent = L.local; $('local').addEventListener('click', () => invoke('local_open')); $('tab-convs').textContent = L.convs; $('tab-notes').textContent = L.notes; $('t-pick').textContent = L.pick;
let overview = null, tab = 'convs';
const when = (s) => (s ? new Date(s * 1000).toLocaleString() : '');

function el(tag, cls, txt) { const e = document.createElement(tag); if (cls) e.className = cls; if (txt != null) e.textContent = txt; return e; }

function renderList() {
  const ul = $('list'); ul.replaceChildren();
  const rows = tab === 'convs' ? overview.conversations : overview.notes;
  $('none').hidden = rows.length > 0 || !!overview.conversations.length || !!overview.notes.length; 
  for (const r of rows) {
    const li = el('li'); li.dataset.id = r.id; li.setAttribute('aria-selected', 'false');
    li.append(el('div', 't', r.title || L.untitled));
    li.append(el('div', 's', tab === 'convs' ? `${when(r.updated_at)} · ${r.count} ${L.msgs}` : `${when(r.modified)}${r.category ? ' · ' + r.category : ''}`));
    li.addEventListener('click', () => open(r.id, li));
    ul.append(li);
  }
}

async function open(id, li) {
  for (const x of $('list').children) x.setAttribute('aria-selected', String(x === li));
  const v = $('view'); v.replaceChildren();
  if (tab === 'convs') {
    const c = await invoke('offline_conversation', { id });
    if (!c) return;
    v.append(el('h2', null, c.title || L.untitled));
    for (const m of c.messages) {
      const d = el('div', 'msg ' + m.role); d.append(el('div', 'who', `${m.role === 'user' ? L.you : L.eri} · ${when(m.created_at)}`)); d.append(el('div', 'body', m.content)); v.append(d);
    }
  } else {
    const n = await invoke('offline_note', { id });
    if (!n) return;
    v.append(el('h2', null, n.title || L.untitled)); v.append(el('div', 'note-body', n.content));
  }
}

for (const b of document.querySelectorAll('#tabs button')) b.addEventListener('click', () => {
  tab = b.dataset.tab;
  for (const x of document.querySelectorAll('#tabs button')) x.setAttribute('aria-pressed', String(x === b));
  $('view').replaceChildren(el('p', 'empty', L.pick));
  if (overview) renderList();
});

$('retry').addEventListener('click', async () => {
  $('retry').disabled = true;
  const ok = await invoke('offline_retry');
  if (!ok) { $('saved').textContent = L.still; $('retry').disabled = false; }
});

(async () => {
  overview = await invoke('offline_overview');
  if (!overview) { $('none').textContent = L.none; $('none').hidden = false; $('layout').hidden = true; $('tabs').hidden = true; return; }
  $('saved').textContent = `${L.saved} ${when(overview.saved_at)}`;
  renderList();
})();
